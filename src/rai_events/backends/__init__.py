"""Pluggable transports (the strategy pattern from architecture.md).

A backend is any object with the `Backend` methods. Built-ins: memory, file and http, plus kafka and valkey when their
extras are installed (`pip install "rai-events[kafka]"` or `"rai-events[valkey]"`). A new backend is a package that declares an entry point in the `rai_events.backends` group:

    [project.entry-points."rai_events.backends"]
    nats = "acme_rai_nats:NatsBackend"

and is then chosen with RAI_EVENTS_BACKEND=nats, or `get_backend("nats", **options)`. Every backend, plug-ins
included, should pass the shared contract in `rai_events.testing.BackendContract`.

Common rules for every backend:

- At least once. A retry or a restart can repeat an event; consumers drop repeats with `Dedupe` (source + id).
- Order is kept per partition key (the system id) within a stage.
- `ack` only after the work is durable. Acks may come out of order; a backend never treats an event as done while an
  earlier one in the same partition is still open.
- `reject(delivery, reason)` moves an event to the dead-letter queue (stage "dlq") with the reason, and acks it.
  Dead letters are read with `subscribe(group, ["dlq"])`; they are never part of a subscription with no stages.
- `publish` never waits forever: when the sink is down or full it raises a retryable BackendError.
"""
from __future__ import annotations

import os
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from importlib import import_module
from importlib.metadata import entry_points
from typing import Any, Iterable, Iterator, Protocol, Sequence, runtime_checkable

__all__ = ["Backend", "Delivery", "Health", "BackendError", "Dedupe", "DLQ", "get_backend", "available", "from_env",
           "partition_key", "dead_letter"]

GROUP = "rai_events.backends"
BUILTIN = {
    "memory": "rai_events.backends.memory:MemoryBackend",
    "file": "rai_events.backends.file:FileBackend",
    "http": "rai_events.backends.http:HttpBackend",
    "kafka": "rai_events.backends.kafka:KafkaBackend",
    "valkey": "rai_events.backends.valkey:ValkeyBackend",
}
DLQ = "dlq"


class BackendError(RuntimeError):
    """The sink refused or could not be reached. `retryable` says whether trying again can help."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Delivery:
    """One event handed to a consumer. Call `backend.ack(delivery)` once it is safely recorded."""
    event: dict
    stage: str
    offset: Any
    group: str
    attempt: int = 1
    info: dict = field(default_factory=dict)   # for dead letters: reason, from_stage, group, time


@dataclass
class Health:
    ok: bool
    backend: str
    detail: dict = field(default_factory=dict)


@runtime_checkable
class Backend(Protocol):
    name: str

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        """Store or send every event, or raise BackendError. At-least-once: a retry may repeat events."""

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        """Yield events this group has not acknowledged, in order within each stage."""

    def ack(self, delivery: Delivery) -> None: ...

    def reject(self, delivery: Delivery, reason: str) -> None:
        """Send the event to the dead-letter queue with the reason, then ack it."""

    def health(self) -> Health: ...

    def close(self) -> None: ...


def partition_key(event: dict, key: str | None = None) -> str:
    """The key that keeps one system's events in order: the partitionkey attribute, else the given key, else source."""
    return str(event.get("partitionkey") or key or event.get("systemid") or event.get("source") or "")


def dead_letter(delivery: Delivery, reason: str) -> dict:
    """The record a backend stores in its dead-letter queue."""
    from ..envelope import now
    return {"event": delivery.event, "reason": str(reason)[:2000], "from_stage": delivery.stage,
            "group": delivery.group, "time": now()}


class Dedupe:
    """Remembers the last `size` (source, id) pairs. `seen(event)` is True for a repeat, so a consumer can skip it."""

    def __init__(self, size: int = 100_000) -> None:
        self.size = size
        self._keys: OrderedDict[tuple[str, str], None] = OrderedDict()

    def seen(self, event: dict) -> bool:
        key = (str(event.get("source")), str(event.get("id")))
        if key in self._keys:
            self._keys.move_to_end(key)
            return True
        self._keys[key] = None
        if len(self._keys) > self.size:
            self._keys.popitem(last=False)
        return False


class _Acks:
    """Turns out-of-order acks into a safe commit point per partition: only the run of acked offsets from the oldest
    open one counts. Offsets must be added in the order they were delivered."""

    def __init__(self) -> None:
        self.open: dict[Any, deque] = {}
        self.done: dict[Any, set] = {}

    def delivered(self, part: Any, offset: Any) -> None:
        self.open.setdefault(part, deque()).append(offset)

    def acked(self, part: Any, offset: Any) -> Any:
        """Mark one offset done; return the last offset of the finished run, or None when nothing new is safe."""
        queue = self.open.get(part)
        if not queue or offset not in queue:
            return None
        done = self.done.setdefault(part, set())
        done.add(offset)
        last = None
        while queue and queue[0] in done:
            last = queue.popleft()
            done.discard(last)
        return last

    def forget(self, part: Any) -> None:
        self.open.pop(part, None)
        self.done.pop(part, None)


def _flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _load(target: str) -> type:
    module, _, attr = target.partition(":")
    return getattr(import_module(module), attr)


def available() -> dict[str, str]:
    """Backend name -> 'module:Class', built-ins first, then installed plug-ins."""
    found = dict(BUILTIN)
    for ep in entry_points(group=GROUP):
        found.setdefault(ep.name, ep.value)
    return found


def get_backend(name: str, **options: Any) -> Backend:
    table = available()
    if name not in table:
        raise BackendError(f"no backend named {name!r}; installed: {', '.join(sorted(table))}", retryable=False)
    try:
        cls = _load(table[name])
    except ImportError as exc:
        raise BackendError(f"the {name} backend needs an extra: pip install \"rai-events[{name}]\" ({exc})",
                           retryable=False) from exc
    return cls(**options)


def from_env(environ: dict[str, str] | None = None) -> Backend:
    """RAI_EVENTS_BACKEND picks the backend (default file). Options come from RAI_EVENTS_<BACKEND>_<OPTION>,
    for example RAI_EVENTS_HTTP_URL, RAI_EVENTS_FILE_PATH, RAI_EVENTS_KAFKA_BOOTSTRAP_SERVERS or RAI_EVENTS_VALKEY_URL."""
    env = os.environ if environ is None else environ
    name = env.get("RAI_EVENTS_BACKEND", "file").strip().lower()
    prefix = f"RAI_EVENTS_{name.upper()}_"
    options = {k[len(prefix):].lower(): v for k, v in env.items() if k.startswith(prefix)}
    return get_backend(name, **options)
