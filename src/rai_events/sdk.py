"""The in-process SDK: build, check and send events without ever making the caller wait for the sink.

    rai = RaiEvents.from_env()                        # RAI_EVENTS_BACKEND, RAI_EVENTS_SOURCE, RAI_EVENTS_SYSTEM_ID ...
    rai.emit("rai.training.completed", {"run_id": "r-812", "model": ModelRef("credit-gbm", "3.5.0"),
                                        "metrics": [Metric("auc", 0.823)], "duration_s": 1260})
    rai.flush()

How it behaves when things go wrong (architecture.md 6.4, decisions.md):

- `emit` checks the event against its schema at once and raises EventError for a bad event: that is a bug in the
  caller's code, and it is cheapest to find where it happens.
- Sending happens on one background thread. `emit` only puts the event on a bounded queue.
- When the queue is full, an inference sample is dropped and counted. Any other event follows `governance_policy`:
  `spool` (default) writes it to the local spool, `block` waits for room, `raise` raises QueueFull.
- When the sink is down, the worker retries with back-off, then writes the batch to the spool and stops trying for a
  cool-down period. Inference samples are dropped and counted instead of spooled. The spool is replayed, oldest
  first, once the sink answers again.
- Delivery is at least once: a replay can repeat an event, and consumers drop duplicates by source and id.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from .backends import Backend, BackendError, from_env as backend_from_env, get_backend
from .blocks import to_jsonable
from .envelope import EventError, SchemaStore, check, complete, make_event, store
from .ids import uuid7
from .journey import JourneyMixin

__all__ = ["RaiEvents", "RaiEventsClient", "QueueFull"]

POLICIES = ("spool", "block", "raise")


class QueueFull(RuntimeError):
    """The local queue is full and governance_policy is `raise`."""


class RaiEvents(JourneyMixin):
    def __init__(self, backend: Backend | str = "memory", *, source: str, env: str = "dev",
                 systemid: str | None = None, release: str | None = None, sensitivity: str = "internal",
                 queue_size: int = 10_000, batch_size: int = 100, flush_interval: float = 0.5,
                 spool_dir: str | os.PathLike = ".rai-events/spool", governance_policy: str = "spool",
                 retries: int = 3, backoff: float = 0.2, cooldown: float = 5.0, max_cooldown: float = 60.0,
                 schemas: SchemaStore | None = None, backend_options: Mapping[str, Any] | None = None,
                 owner: str | None = None, risk_tier: str | None = None, strict: bool = False,
                 system_id: str | None = None) -> None:
        if governance_policy not in POLICIES:
            raise ValueError(f"governance_policy must be one of {POLICIES}")
        self.backend: Backend = get_backend(backend, **dict(backend_options or {})) if isinstance(backend, str) \
            else backend
        self.owner = owner
        self.risk_tier = risk_tier
        self.strict = strict
        self._journey_init()
        self.defaults = {"source": source, "env": env, "systemid": systemid or system_id, "release": release,
                         "sensitivity": sensitivity}
        self.schemas = schemas or store()
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.policy = governance_policy
        self.retries = retries
        self.backoff = backoff
        self.cooldown = cooldown
        self.max_cooldown = max_cooldown
        self.spool = Path(spool_dir)
        self._q: queue.Queue[dict] = queue.Queue(maxsize=queue_size)
        self._lock = threading.Lock()
        self._spool_lock = threading.Lock()
        self._stop = threading.Event()
        self._down_until = 0.0
        self._down_for = cooldown
        self._stats = {"emitted": 0, "sent": 0, "spooled": 0, "replayed": 0, "dropped_queue_full": 0,
                       "dropped_sink_down": 0, "publish_failures": 0, "rejected": 0}
        self.last_error: str | None = None
        self._thread = threading.Thread(target=self._run, name="rai-events-sender", daemon=True)
        self._thread.start()
        atexit.register(self.close, 2.0)

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, **overrides: Any) -> "RaiEvents":
        """Settings from RAI_EVENTS_* variables; keyword arguments win."""
        env = dict(os.environ if environ is None else environ)
        kwargs: dict[str, Any] = {
            "source": env.get("RAI_EVENTS_SOURCE", "/local/" + (Path.cwd().name or "app")),
            "env": env.get("RAI_EVENTS_ENV", "dev"),
            "systemid": env.get("RAI_EVENTS_SYSTEM_ID"),
            "release": env.get("RAI_EVENTS_RELEASE"),
            "spool_dir": env.get("RAI_EVENTS_SPOOL_DIR", ".rai-events/spool"),
            "governance_policy": env.get("RAI_EVENTS_GOVERNANCE_POLICY", "spool"),
            "owner": env.get("RAI_EVENTS_OWNER"),
            "risk_tier": env.get("RAI_EVENTS_RISK_TIER"),
            "strict": env.get("RAI_EVENTS_STRICT", "").strip().lower() in ("1", "true", "yes"),
        }
        if "backend" not in overrides:
            kwargs["backend"] = backend_from_env(env)
        kwargs.update(overrides)
        return cls(**kwargs)

    def __enter__(self) -> "RaiEvents":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ emit
    def build(self, event_type: str, data: Mapping[str, Any] | None = None, **attributes: Any) -> dict:
        """Build and check an event without sending it. Raises EventError if it does not validate."""
        attrs = {k: v for k, v in self.defaults.items() if v is not None}
        attrs.update({k: v for k, v in attributes.items() if v is not None})
        event = make_event(event_type, to_jsonable(dict(data or {})), **attrs)
        problems = check(event, self.schemas)
        if problems:
            with self._lock:
                self._stats["rejected"] += 1
            raise EventError(problems, event_type)
        return event

    def emit(self, event: str | Mapping[str, Any], data: Mapping[str, Any] | None = None, **attributes: Any) -> str:
        """Queue one event and return its id. `event` is a type name, or a whole event dict (completed and checked)."""
        if isinstance(event, str):
            built = self.build(event, data, **attributes)
        else:
            built = complete(to_jsonable(dict(event)), self.schemas)
            problems = check(built, self.schemas)
            if problems:
                with self._lock:
                    self._stats["rejected"] += 1
                raise EventError(problems, str(built.get("type")))
        with self._lock:
            self._stats["emitted"] += 1
        recent = getattr(self, "recent", None)
        if recent is not None and built.get("evidenceclass") != "inference_sample":
            recent.append(built)
        self._enqueue(built)
        return built["id"]

    def _enqueue(self, event: dict) -> None:
        try:
            self._q.put_nowait(event)
            return
        except queue.Full:
            pass
        if event.get("evidenceclass") == "inference_sample":
            self._count("dropped_queue_full")
        elif self.policy == "block":
            self._q.put(event)
        elif self.policy == "raise":
            raise QueueFull("rai-events queue is full")
        else:
            self._to_spool([event])

    # ------------------------------------------------------------------ worker
    def _count(self, key: str, n: int = 1) -> None:
        with self._lock:
            self._stats[key] += n

    def _take_batch(self) -> list[dict]:
        try:
            first = self._q.get(timeout=self.flush_interval)
        except queue.Empty:
            return []
        batch = [first]
        while len(batch) < self.batch_size:
            try:
                batch.append(self._q.get_nowait())
            except queue.Empty:
                break
        return batch

    def _publish(self, events: list[dict]) -> bool:
        """Try to send; True on success. Never raises."""
        if time.monotonic() < self._down_until:
            return False
        delay = self.backoff
        for attempt in range(self.retries):
            try:
                self.backend.publish(events)
                self._down_for = self.cooldown
                self.last_error = None
                return True
            except BackendError as exc:
                self.last_error = str(exc)
                self._count("publish_failures")
                if not exc.retryable:
                    break
            except Exception as exc:   # a plug-in backend must not kill the sender thread
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._count("publish_failures")
            if attempt + 1 < self.retries and not self._stop.is_set():
                self._stop.wait(delay)
                delay *= 2
        self._down_until = time.monotonic() + self._down_for
        self._down_for = min(self._down_for * 2, self.max_cooldown)
        return False

    def _handle(self, batch: list[dict]) -> None:
        if self._publish(batch):
            self._count("sent", len(batch))
            return
        keep = [e for e in batch if e.get("evidenceclass") != "inference_sample"]
        self._count("dropped_sink_down", len(batch) - len(keep))
        if keep:
            self._to_spool(keep)

    def _run(self) -> None:
        while not self._stop.is_set():
            batch = self._take_batch()
            if batch:
                try:
                    self._handle(batch)
                finally:
                    for _ in batch:
                        self._q.task_done()
            else:
                self._replay_spool()
            if self._windows:
                try:
                    self._send_due_windows()
                except Exception as exc:   # a summary must never stop the sender
                    self.last_error = f"window summary: {exc}"

    # ------------------------------------------------------------------ spool
    def _to_spool(self, events: list[dict]) -> None:
        with self._spool_lock:
            try:
                self.spool.mkdir(parents=True, exist_ok=True)
                name = f"{uuid7()}.ndjson"
                tmp = self.spool / (name + ".tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    for e in events:
                        f.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.spool / name)
                self._count("spooled", len(events))
            except OSError as exc:   # the disk is the last resort: count the loss, never raise into the caller
                self.last_error = f"spool write failed: {exc}"
                self._count("dropped_sink_down", len(events))

    def spooled_files(self) -> list[Path]:
        return sorted(self.spool.glob("*.ndjson")) if self.spool.is_dir() else []

    def _replay_spool(self) -> None:
        if time.monotonic() < self._down_until:
            return
        for path in self.spooled_files()[:10]:
            if self._stop.is_set():
                return
            try:
                events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            except (OSError, ValueError) as exc:
                self.last_error = f"unreadable spool file {path.name}: {exc}"
                path.rename(path.with_suffix(".bad"))
                continue
            for i in range(0, len(events), self.batch_size):
                chunk = events[i:i + self.batch_size]
                if not self._publish(chunk):
                    rest = events[i:]
                    if i:   # keep only what is still unsent
                        tmp = path.with_suffix(".tmp")
                        tmp.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in rest))
                        os.replace(tmp, path)
                    return
                self._count("replayed", len(chunk))
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------------ lifecycle
    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until every queued event is sent or spooled. Returns False on timeout."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._q.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return self._q.unfinished_tasks == 0

    def close(self, timeout: float = 5.0) -> None:
        if self._stop.is_set():
            return
        try:
            self.summarize()
        except Exception as exc:
            self.last_error = f"window summary: {exc}"
        self.flush(timeout)
        self._stop.set()
        self._thread.join(timeout)
        leftover: list[dict] = []
        while True:
            try:
                leftover.append(self._q.get_nowait())
                self._q.task_done()
            except queue.Empty:
                break
        keep = [e for e in leftover if e.get("evidenceclass") != "inference_sample"]
        self._count("dropped_sink_down", len(leftover) - len(keep))
        if keep:
            self._to_spool(keep)
        try:
            self.backend.close()
        except Exception:
            pass
        atexit.unregister(self.close)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            out = dict(self._stats)
        out["queued"] = self._q.qsize()
        out["spool_files"] = len(self.spooled_files())
        out["sink_down"] = time.monotonic() < self._down_until
        out["last_error"] = self.last_error
        return out


def RaiEventsClient(url: str, token: str | None = None, **kwargs: Any) -> RaiEvents:   # noqa: N802
    """RaiEvents over HTTP to the ingest gateway (architecture.md 6.2)."""
    from .backends.http import HttpBackend
    return RaiEvents(HttpBackend(url, token), **kwargs)
