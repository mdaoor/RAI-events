"""Pluggable transports (the strategy pattern from architecture.md).

A backend is any object with the `Backend` methods. Built-ins: memory, file, http (phase 1); kafka and valkey arrive
in phase 3. A new backend is a package that declares an entry point in the `rai_events.backends` group:

    [project.entry-points."rai_events.backends"]
    nats = "acme_rai_nats:NatsBackend"

and is then chosen with RAI_EVENTS_BACKEND=nats, or `get_backend("nats", **options)`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from importlib import import_module
from importlib.metadata import entry_points
from typing import Any, Iterable, Iterator, Protocol, Sequence, runtime_checkable

__all__ = ["Backend", "Delivery", "Health", "BackendError", "get_backend", "available", "from_env"]

GROUP = "rai_events.backends"
BUILTIN = {
    "memory": "rai_events.backends.memory:MemoryBackend",
    "file": "rai_events.backends.file:FileBackend",
    "http": "rai_events.backends.http:HttpBackend",
}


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

    def health(self) -> Health: ...

    def close(self) -> None: ...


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
    return _load(table[name])(**options)


def from_env(environ: dict[str, str] | None = None) -> Backend:
    """RAI_EVENTS_BACKEND picks the backend (default file). Options come from RAI_EVENTS_<BACKEND>_<OPTION>,
    for example RAI_EVENTS_HTTP_URL or RAI_EVENTS_FILE_PATH."""
    env = os.environ if environ is None else environ
    name = env.get("RAI_EVENTS_BACKEND", "file").strip().lower()
    prefix = f"RAI_EVENTS_{name.upper()}_"
    options = {k[len(prefix):].lower(): v for k, v in env.items() if k.startswith(prefix)}
    return get_backend(name, **options)
