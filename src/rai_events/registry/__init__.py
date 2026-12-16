"""The schema registry: event types and their versions, compatibility checks, producers, xRegistry import and export.

The store needs SQLAlchemy and the API and admin page need FastAPI: `pip install rai-events[registry]`. The
compatibility check (`rai_events.registry.compat`) needs neither.
"""
from __future__ import annotations

from typing import Any

from .compat import MODES, bump, check as compat_check

_STORE = {"People", "Person", "Registry", "RegistryError", "template", "grants"}

__all__ = ["MODES", "compat_check", "bump", *sorted(_STORE), "create_app"]


def __getattr__(name: str) -> Any:   # imported on first use, so the compatibility check works without SQLAlchemy
    if name in _STORE:
        from . import store
        return getattr(store, name)
    if name == "create_app":
        from .app import create_app
        return create_app
    raise AttributeError(name)
