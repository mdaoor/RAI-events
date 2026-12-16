"""The control evaluator as a consumer of the bus (architecture.md 6.4), run as `rai-events evaluator`.

1. Read through the backend (consumer group `control-evaluator`).
2. Keep each event a rule can read as a fact (per system and type); drop repeats by source + id.
3. Re-evaluate the rules that event can change, for that system, against the active rule version and the system's
   context (form, tier, handover inputs, exceptions).
4. When a verdict changed (or its evidence did), publish `rai.control.evaluated` and hand it to the RAI server.
5. Ack only after the fact and the verdict are stored, so a crash repeats the work instead of losing it.

Every hour (`tick`) it re-evaluates every known system, so a pass turns stale when its evidence gets too old.
Events that change a system's context (a new handover, an approval, a changed exception) or the rules themselves
(`rai.control.rule_changed`) refresh them first.
"""
from __future__ import annotations

import datetime as _dt
import logging
import threading
import time
from typing import Any, Iterable

from ..backends import Backend, Delivery
from ..envelope import check, make_event
from .context import ContextError, ContextProvider, StaticContext
from .evaluator import Evaluator, Verdict, verdict_id
from .facts import Facts, MemoryFacts
from .rules import RuleSet

__all__ = ["ControlEvaluator", "CONTEXT_EVENTS"]

log = logging.getLogger("rai_events.evaluator")

CONTEXT_EVENTS = {"rai.handover.ingested", "rai.sections.changed", "rai.approval.recorded", "rai.risk.changed",
                  "rai.risk.created", "rai.policy.approved", "rai.system.registered", "rai.exception.granted",
                  "rai.exception.expired", "rai.exception.revoked"}
RULE_EVENTS = {"rai.control.rule_changed"}


class ControlEvaluator:
    def __init__(self, backend: Backend | None, context: ContextProvider | None = None, *,
                 rules: RuleSet | None = None, facts: Facts | None = None, group: str = "control-evaluator",
                 source: str = "/rai-events/evaluator", env: str = "prod", publish: bool = True,
                 tick_every: float = 3600.0) -> None:
        self.backend = backend
        self.ctx = context or StaticContext()
        loaded = rules or self.ctx.rules()
        if loaded is None:
            raise ValueError("no control rules: pass rules or a context that serves them")
        self.evaluator = Evaluator(loaded, facts or MemoryFacts())
        self.group, self.source, self.env = group, source, env
        self.publish = publish and backend is not None
        self.tick_every = tick_every
        self._last_tick = time.monotonic()
        self._stop = threading.Event()
        self.stats = {"events": 0, "facts": 0, "repeats": 0, "verdicts": 0, "unchanged": 0, "errors": 0}
        self.sent: list[dict] = []

    @property
    def rules(self) -> RuleSet:
        return self.evaluator.rules

    @property
    def facts(self) -> Facts:
        return self.evaluator.facts

    # ------------------------------------------------------------------ one event
    def wanted(self, event: dict) -> bool:
        t = str(event.get("type"))
        return t in CONTEXT_EVENTS or t in RULE_EVENTS or bool(self.evaluator.affected(event))

    def handle_event(self, event: dict, now: _dt.datetime | None = None) -> list[dict]:
        """Take one event; return the verdict events it caused (already published and reported)."""
        self.stats["events"] += 1
        etype = str(event.get("type"))
        if etype == "rai.control.evaluated" or str(event.get("source")) == self.source:
            return []                                   # our own output
        sid = str(event.get("systemid") or (event.get("data") or {}).get("system_id") or "")
        if etype in RULE_EVENTS:
            fresh = self.ctx.rules()
            if fresh is not None:
                self.evaluator.rules = fresh
            return self.evaluate_all(now)
        if etype in CONTEXT_EVENTS:
            self.ctx.invalidate(sid or None)
            return self.evaluate_system(sid, now) if sid else []
        ids = self.evaluator.affected(event)
        if not ids or not sid:
            return []
        if not self.facts.add(event):
            self.stats["repeats"] += 1
            return []
        self.stats["facts"] += 1
        return self.evaluate_system(sid, now, only=ids)

    def evaluate_system(self, system_id: str, now: _dt.datetime | None = None,
                        only: Iterable[str] | None = None) -> list[dict]:
        ctx = self.ctx.context(system_id)
        out = []
        for v in self.evaluator.evaluate(system_id, ctx, now, only=only):
            ev = self._send(v)
            if ev:
                out.append(ev)
        return out

    def evaluate_all(self, now: _dt.datetime | None = None) -> list[dict]:
        out = []
        for sid in self.facts.systems():
            try:
                out.extend(self.evaluate_system(sid, now))
            except ContextError as exc:
                self.stats["errors"] += 1
                log.warning("cannot evaluate %s: %s", sid, exc)
        return out

    def _send(self, v: Verdict) -> dict | None:
        last = self.facts.last_verdict(v.system_id, v.control_id)
        if last and last.get("fingerprint") == v.fingerprint:
            self.stats["unchanged"] += 1
            return None
        event = make_event("rai.control.evaluated", v.data(), source=self.source, env=self.env, systemid=v.system_id,
                           subject=v.control_id, id=verdict_id(v))
        problems = check(event)
        if problems:
            raise ValueError(f"verdict for {v.control_id} does not match its schema: {problems[:3]}")
        if self.publish:
            self.backend.publish([event], key=v.system_id)       # type: ignore[union-attr]
        self.ctx.report(event)
        self.facts.set_verdict(v.system_id, v.control_id, {"fingerprint": v.fingerprint, "verdict": v.verdict,
                                                           "event_id": event["id"], "at": v.evaluated_at})
        self.stats["verdicts"] += 1
        self.sent.append(event)
        return event

    # ------------------------------------------------------------------ the loop
    def tick(self, now: _dt.datetime | None = None) -> list[dict]:
        """Hourly pass: pick up a rule set we missed (the server answers 304 when nothing changed), then re-evaluate."""
        self._last_tick = time.monotonic()
        try:
            fresh = self.ctx.rules()
        except ContextError as exc:
            log.warning("could not refresh control rules: %s", exc)
            fresh = None
        if fresh is not None and fresh.version != self.rules.version:
            self.evaluator.rules = fresh
        return self.evaluate_all(now)

    def handle(self, delivery: Delivery) -> None:
        assert self.backend is not None
        try:
            self.handle_event(delivery.event)
        except ContextError:
            raise                                    # the server is down: leave the event unacked, retry later
        except Exception as exc:  # noqa: BLE001 - one bad event must not stop the evaluator
            self.stats["errors"] += 1
            log.warning("event %s rejected: %s", delivery.event.get("id"), exc)
            self.backend.reject(delivery, f"control evaluator: {exc}")
            return
        self.backend.ack(delivery)

    def drain(self, idle: float = 1.0, max_events: int | None = None) -> dict:
        """Read until nothing new arrives for `idle` seconds (for tests, CI and `--once`)."""
        assert self.backend is not None
        n = 0
        for d in self.backend.subscribe(self.group, None, timeout=idle, max_events=max_events):
            self.handle(d)
            n += 1
            if max_events and n >= max_events:
                break
        return dict(self.stats)

    def stop(self) -> None:
        self._stop.set()

    def run(self, stop: threading.Event | None = None) -> dict:
        assert self.backend is not None
        stop = stop or self._stop
        while not stop.is_set():
            try:
                for d in self.backend.subscribe(self.group, None, timeout=1.0):
                    if stop.is_set():
                        break
                    self.handle(d)
                    if time.monotonic() - self._last_tick > self.tick_every:
                        self.tick()
                if time.monotonic() - self._last_tick > self.tick_every:
                    self.tick()
            except ContextError as exc:
                log.warning("RAI server unreachable, retrying: %s", exc)
                stop.wait(5.0)
            except Exception as exc:  # noqa: BLE001 - BackendError: reconnect
                log.warning("bus read failed, reconnecting: %s", exc)
                stop.wait(2.0)
        self.backend.close()
        return dict(self.stats)


def evaluate_events(rules: RuleSet, events: Iterable[dict], contexts: dict[str, Any] | None = None,
                    now: _dt.datetime | None = None) -> list[Verdict]:
    """Evaluate a batch of events without a bus: every system they name, every rule. For notebooks and CI."""
    ev = Evaluator(rules, MemoryFacts())
    systems: set[str] = set(contexts or {})
    for e in events:
        sid = str(e.get("systemid") or (e.get("data") or {}).get("system_id") or "")
        if sid:
            systems.add(sid)
            ev.facts.add(e)
    out: list[Verdict] = []
    for sid in sorted(systems):
        out.extend(ev.evaluate(sid, {"system_id": sid, **((contexts or {}).get(sid) or {})}, now))
    return out
