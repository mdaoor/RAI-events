"""The control evaluator: facts against rules, a verdict per control (governance-model.md 4.5).

    ev = Evaluator(load_rules("controls.yaml"), MemoryFacts())
    ev.facts.add(event)                                     # rai.evaluation.completed, rai.control.observed, ...
    verdicts = ev.evaluate(system_id, context)              # context: form, tier, handover inputs, exceptions...

Verdicts: pass, fail, missing (no observed or no expected value yet), stale (the newest evidence is older than the
rule's max_age), waived (an active exception covers the control) and not_applicable (the rule's `applies` excludes
the system). Each verdict names the rule version and the events it was decided on, with their sha256, so an auditor
can replay it against the recorded evidence.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping

from ..ids import derived_id, sha256_hex
from . import expr
from .facts import Facts, MemoryFacts, event_sha256, event_time
from .rules import ControlRule, RuleSet
from .sources import Source, norm, number, path_get

__all__ = ["Evaluator", "Verdict", "VERDICTS", "Context"]

VERDICTS = ("pass", "fail", "missing", "stale", "waived", "not_applicable")
MAX_EVIDENCE = 50

Context = Mapping[str, Any]


def _now(now: _dt.datetime | None) -> _dt.datetime:
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=_dt.timezone.utc)


def _iso(t: _dt.datetime) -> str:
    return t.astimezone(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class _Item:
    value: Any
    row: Mapping[str, Any] | None = None
    events: list = field(default_factory=list)


@dataclass
class Verdict:
    control_id: str
    rule_version: str
    system_id: str
    verdict: str
    expected: Any
    observed: Any
    evidence: list
    evaluated_at: str
    title: str = ""
    kind: str = "event"
    owner: str = ""
    severity: str = "medium"
    block_gate: str | None = None
    reason: str = ""
    rows: list = field(default_factory=list)
    refs: dict = field(default_factory=dict)
    mitigates: list = field(default_factory=list)
    waiver: dict | None = None
    underlying: str | None = None      # what the verdict would be without the waiver
    open_risk: bool = False

    @property
    def fingerprint(self) -> str:
        """Changes when anything a reader would care about changes; the evaluation time does not count."""
        return sha256_hex({"v": self.verdict, "r": self.rule_version, "e": self.expected, "o": self.observed,
                           "ev": [e["event_id"] for e in self.evidence], "why": self.reason, "u": self.underlying,
                           "w": self.waiver})

    def data(self) -> dict:
        """The data of rai.control.evaluated."""
        d = {k: v for k, v in asdict(self).items() if v not in (None, "", [], {})}
        for k in ("expected", "observed", "evidence"):
            d.setdefault(k, getattr(self, k))
        d["system_id"] = self.system_id
        return d


class Evaluator:
    def __init__(self, rules: RuleSet, facts: Facts | None = None) -> None:
        self.rules = rules
        self.facts = facts if facts is not None else MemoryFacts()

    # ------------------------------------------------------------------ public
    def evaluate(self, system_id: str, context: Context | None = None, now: _dt.datetime | None = None,
                 only: Iterable[str] | None = None) -> list[Verdict]:
        ctx = dict(context or {})
        ctx.setdefault("system_id", system_id)
        wanted = set(only) if only is not None else None
        return [self.evaluate_rule(r, system_id, ctx, now) for r in self.rules if wanted is None or r.id in wanted]

    def affected(self, event: Mapping[str, Any]) -> list[str]:
        """The rules an event can change."""
        etype = str(event.get("type"))
        if etype == "rai.control.observed":
            cid = str((event.get("data") or {}).get("control_id"))
            return [r.id for r in self.rules if r.observed.kind == "control" and r.observed.value == cid
                    or r.expected.kind == "control" and r.expected.value == cid or etype in r.evidence_events]
        return [r.id for r in self.rules.by_type(etype)]

    def evaluate_rule(self, rule: ControlRule, system_id: str, ctx: Context, now: _dt.datetime | None = None) -> Verdict:
        now = _now(now)
        base = dict(control_id=rule.id, rule_version=self.rules.version, system_id=system_id, evaluated_at=_iso(now),
                    title=rule.title, kind=rule.kind, owner=rule.owner, severity=rule.severity,
                    block_gate=rule.block_gate, refs=rule.refs, mitigates=rule.mitigates, open_risk=rule.open_risk)
        ok, why = rule.applies_to(ctx)
        if not ok:
            return Verdict(verdict="not_applicable", expected=None, observed=None, evidence=[], reason=why, **base)
        expected = self._resolve(rule.expected, system_id, ctx, now)
        observed = self._resolve(rule.observed, system_id, ctx, now)
        evidence = self._evidence(expected + observed)
        verdict, reason, rows, exp_out, obs_out = self._decide(rule, expected, observed)
        if verdict in ("pass", "missing") and rule.evidence_files:
            lacking = [f for f in rule.evidence_files for i in observed for e in i.events[:1]
                       if not self._has_file(self._event(system_id, e), f)]
            if lacking and observed:
                verdict, reason = "missing", f"the observed event has no {', '.join(sorted(set(lacking)))}"
        if rule.max_age and verdict in ("pass", "fail") and evidence:
            newest = max(_dt.datetime.fromisoformat(e["time"].replace("Z", "+00:00")) for e in evidence)
            if newest < now - rule.max_age and verdict == "pass":
                verdict, reason = "stale", f"the newest evidence is from {e_date(newest)}, older than {rule.raw.get('evidence', {}).get('max_age')}"
        if rule.sensitive:
            exp_out, obs_out = _hash(exp_out), _hash(obs_out)
            rows = [{**r, "expected": _hash(r.get("expected")), "observed": _hash(r.get("observed"))} for r in rows]
        waiver = _waiver(ctx, rule.id, now)
        underlying = None
        if waiver and verdict != "pass":
            underlying, verdict = verdict, "waived"
            reason = (reason + "; " if reason else "") + f"waived by {waiver.get('id', 'an exception')}"
        return Verdict(verdict=verdict, expected=exp_out, observed=obs_out, evidence=evidence, reason=reason,
                       rows=rows, waiver=waiver if underlying else None, underlying=underlying, **base)

    # ------------------------------------------------------------------ sources
    def _events(self, src: Source, system_id: str, now: _dt.datetime) -> list[dict]:
        since = now - src.window if src.window else None
        events = self.facts.events(system_id, src.ref, since=since)
        events = [e for e in events if event_time(e) <= now]
        if src.kind == "control":
            events = [e for e in events if str((e.get("data") or {}).get("control_id")) == str(src.value)]
        if src.where:
            events = [e for e in events if _where(src.where, e)]
        return events

    def _resolve(self, src: Source, system_id: str, ctx: Context, now: _dt.datetime) -> list[_Item]:
        if src.kind == "const":
            return [] if src.value in (None, "") else [_Item(src.value)]
        if src.kind == "handover":
            return [_Item(v, r) for r, v in path_get(ctx.get("handover") or {}, src.path) if v not in ("", [], {})]
        if src.kind == "tolerance":
            tol = (ctx.get("tolerance") or {})
            v = tol.get(src.ref) if src.ref else tol.get("default")
            return [] if v in (None, "") else [_Item(v)]
        if src.kind == "policy":
            pol = (ctx.get("policies") or {}).get(src.ref) or {}
            return [_Item(v, r) for r, v in path_get(pol, src.path) if v not in ("", None)]
        events = self._events(src, system_id, now)
        if src.aggregate == "exists":
            return [_Item(bool(events), None, [_ref(e) for e in events[:1]])]
        if src.aggregate == "count":
            return [_Item(len(events), None, [_ref(e) for e in events[:MAX_EVIDENCE]])]
        if src.aggregate == "latest":
            if not events:
                return []
            e = events[0]
            if not src.path:
                return [_Item(True, None, [_ref(e)])]
            return [_Item(v, r, [_ref(e)]) for r, v in path_get(e.get("data") or {}, src.path)]
        values, used = [], []
        for e in events:
            got = [number(v) for _, v in path_get(e.get("data") or {}, src.path)]
            nums = [v for v in got if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if nums:
                values.extend(nums)
                used.append(_ref(e))
        if not values:
            return []
        agg = {"max": max, "min": min, "sum": sum, "avg": lambda xs: sum(xs) / len(xs)}[src.aggregate](values)
        return [_Item(agg, None, used[:MAX_EVIDENCE])]

    def _event(self, system_id: str, ref: dict) -> dict | None:
        for e in self.facts.events(system_id, ref["type"], limit=200):
            if str(e.get("id")) == ref["event_id"]:
                return e
        return None

    @staticmethod
    def _has_file(event: dict | None, name: str) -> bool:
        if event is None:
            return False
        ref = (event.get("data") or {}).get(name)
        return isinstance(ref, Mapping) and bool(ref.get("evidence_id") or (ref.get("uri") and ref.get("sha256")))

    @staticmethod
    def _evidence(items: list[_Item]) -> list[dict]:
        out, seen = [], set()
        for i in items:
            for e in i.events:
                if e["event_id"] not in seen:
                    seen.add(e["event_id"])
                    out.append(e)
        return out[:MAX_EVIDENCE]

    # ------------------------------------------------------------------ deciding
    def _decide(self, rule: ControlRule, expected: list[_Item], observed: list[_Item]):
        if not expected:
            return "missing", f"no expected value yet ({rule.expected.describe()} is empty)", [], None, None
        if not observed:
            return "missing", f"no observed value yet ({rule.observed.describe()})", [], _plain(expected), None
        if rule.match_by and any(i.row is not None for i in expected):
            return self._decide_rows(rule, expected, observed)
        exp = number(expected[0].value)
        rows, results = [], []
        for o in observed:
            obs = number(o.value)
            res = _check(rule.rule, exp, obs, o.row)
            rows.append({"key": _key(o.row, rule.match_by or ["group", "metric"], "observed"), "expected": exp,
                         "observed": obs, "verdict": res[0], **({"reason": res[1]} if res[1] else {})})
            results.append(res)
        verdict, reason = _combine(results)
        obs_out = number(observed[0].value) if len(observed) == 1 else [r["observed"] for r in rows]
        return verdict, reason, rows if len(rows) > 1 else [], exp, obs_out

    def _decide_rows(self, rule: ControlRule, expected: list[_Item], observed: list[_Item]):
        keys = list(rule.match_by)
        if "group" in keys and "metric" not in keys:
            keys.append("metric")                  # pair a group's row with the same metric when both name one
        rows, results = [], []
        for e in expected:
            exp = number(e.value)
            ekey = _key(e.row, keys, "expected")
            matched = [o for o in observed if _matches(ekey, _key(o.row, keys, "observed"))]
            if not matched:
                rows.append({"key": ekey, "expected": exp, "observed": None, "verdict": "missing",
                             "reason": "no observed value for this row"})
                results.append(("missing", f"no observed value for {_label(ekey)}"))
                continue
            for o in matched:
                obs = number(o.value)
                res = _check(rule.rule, exp, obs, o.row)
                okey = _key(o.row, keys, "observed")
                rows.append({"key": {**ekey, **{k: v for k, v in okey.items() if v}}, "expected": exp, "observed": obs,
                             "verdict": res[0], **({"reason": res[1]} if res[1] else {})})
                results.append((res[0], f"{_label(okey or ekey)}: {res[1]}" if res[1] else ""))
        verdict, reason = _combine(results)
        return verdict, reason, rows, [r["expected"] for r in rows], [r["observed"] for r in rows]


# ---------------------------------------------------------------------- helpers
def e_date(t: _dt.datetime) -> str:
    return t.date().isoformat()


def _ref(e: Mapping[str, Any]) -> dict:
    return {"event_id": str(e.get("id")), "sha256": event_sha256(dict(e)), "type": str(e.get("type")),
            "source": str(e.get("source")), "time": _iso(event_time(dict(e)))}


def _where(text: str, event: Mapping[str, Any]) -> bool:
    try:
        return expr.evaluate(text, dict(event))
    except ValueError:
        return False


def _hash(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, list):
        return [_hash(x) for x in v]
    return "sha256:" + sha256_hex(v)


def _plain(items: list[_Item]) -> Any:
    vals = [number(i.value) for i in items]
    return vals[0] if len(vals) == 1 else vals


def _key(row: Mapping[str, Any] | None, keys: list[str], side: str) -> dict:
    if not isinstance(row, Mapping):
        return {}
    out = {}
    for k in keys:
        if k == "metric":
            v = row.get("metric") if side == "expected" else row.get("name", row.get("metric"))
        else:
            v = row.get(k)
        if v not in (None, ""):
            out[k] = str(v)
    return out


def _matches(expected_key: dict, observed_key: dict) -> bool:
    """A row matches when every label both sides name is the same; a label only one side names is a wildcard."""
    return all(norm(v) == norm(observed_key[k]) for k, v in expected_key.items() if k in observed_key)


def _label(key: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in key.items()) or "the value"


def _check(rule: str, expected: Any, observed: Any, row: Mapping[str, Any] | None) -> tuple[str, str]:
    if isinstance(observed, (int, float)) and not isinstance(observed, bool) and not (
            isinstance(expected, (int, float)) and not isinstance(expected, bool)) and not isinstance(expected, list):
        return "missing", f"the expected value is not a number: {expected!r}"
    ctx = {"expected": expected, "observed": observed, "row": dict(row or {})}
    try:
        ok = expr.evaluate(rule, ctx)
    except ValueError as exc:
        return "missing", f"the rule could not be evaluated: {exc}"
    if ok:
        return "pass", ""
    return "fail", f"observed {observed!r} against expected {expected!r} ({rule})"


def _combine(results: list[tuple[str, str]]) -> tuple[str, str]:
    for verdict in ("fail", "missing"):
        reasons = [r for v, r in results if v == verdict and r]
        if any(v == verdict for v, _ in results):
            return verdict, "; ".join(reasons[:5])
    return "pass", ""


def _waiver(ctx: Context, control_id: str, now: _dt.datetime) -> dict | None:
    ex = (ctx.get("exceptions") or {}).get(control_id)
    if not ex:
        return None
    exp = ex.get("expires")
    if exp:
        try:
            t = _dt.datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
            t = t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)
            if t < now:
                return None
        except ValueError:
            pass
    return {k: v for k, v in dict(ex).items() if k in ("id", "expires", "title")}


def verdict_id(v: Verdict) -> str:
    return derived_id("rai.control.evaluated", v.system_id, v.control_id, v.fingerprint)
