"""What the evaluator needs to know about a system besides events: its form, risk tier, handover inputs, risk
tolerances, policy parameters and active exceptions. In production the RAI server answers; in a notebook or a test
a dict does.

The context of one system:

    {"system_id": "...", "form": "ml", "risk_tier": "high", "lifecycle_stage": "build", "personal_data": true,
     "handover": {"evaluation": {"fairness": [{"metric": "...", "group": "...", "threshold": "0.1"}]}, ...},
     "tolerance": {"fairness": 6, ...}, "policies": {"POL-0007": {"max_latency_ms": 300}},
     "exceptions": {"CTRL-FAIR-001": {"id": "EXC-0003", "expires": "2027-01-31"}}}
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Mapping, Protocol

from .rules import RuleSet, load_rules

__all__ = ["ContextProvider", "StaticContext", "ServerContext", "ContextError"]


class ContextError(RuntimeError):
    pass


class ContextProvider(Protocol):
    def context(self, system_id: str) -> dict: ...

    def rules(self) -> RuleSet | None:
        """The active rule bundle, or None when the rules are given another way."""

    def invalidate(self, system_id: str | None = None) -> None: ...

    def report(self, event: dict) -> None:
        """Hand a verdict event to whoever keeps the verdicts (the RAI server); may do nothing."""


class StaticContext:
    """Contexts from a dict (system id -> context); a missing system gets an empty context."""

    def __init__(self, systems: Mapping[str, Mapping[str, Any]] | None = None, rules: RuleSet | None = None) -> None:
        self.systems = {k: dict(v) for k, v in (systems or {}).items()}
        self._rules = rules
        self.reported: list[dict] = []

    def context(self, system_id: str) -> dict:
        return {"system_id": system_id, **self.systems.get(system_id, {})}

    def rules(self) -> RuleSet | None:
        return self._rules

    def invalidate(self, system_id: str | None = None) -> None:
        return None

    def report(self, event: dict) -> None:
        self.reported.append(event)


class ServerContext:
    """The RAI server as the source of rules and contexts, and the keeper of verdicts.

    GET  {url}/api/v1/control-rules/bundle                the approved rule set (ETag)
    GET  {url}/api/v1/systems/{id}/control-context        one system's context
    POST {url}/api/v1/events                              rai.control.evaluated, as an inbound event
    """

    def __init__(self, url: str, token: str, *, ttl: float = 60.0, timeout: float = 10.0, opener=None) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.ttl, self.timeout = ttl, timeout
        self._open = opener or urllib.request.urlopen
        self._cache: dict[str, tuple[float, dict]] = {}
        self._bundle: tuple[str | None, RuleSet] | None = None

    def _call(self, method: str, path: str, body: Any = None, headers: Mapping[str, str] | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json",
                                              **({"Content-Type": "application/cloudevents+json"} if data else {}),
                                              **(headers or {})})
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return resp.status, dict(resp.headers), json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return 304, dict(exc.headers or {}), None
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise ContextError(f"{method} {path}: HTTP {exc.code} {detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise ContextError(f"{method} {path}: {exc}") from exc

    def context(self, system_id: str) -> dict:
        hit = self._cache.get(system_id)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        _, _, body = self._call("GET", f"/api/v1/systems/{system_id}/control-context")
        ctx = dict(body or {})
        self._cache[system_id] = (time.monotonic(), ctx)
        return ctx

    def rules(self) -> RuleSet:
        etag = self._bundle[0] if self._bundle else None
        status, headers, body = self._call("GET", "/api/v1/control-rules/bundle",
                                           headers={"If-None-Match": etag} if etag else None)
        if status == 304 and self._bundle:
            return self._bundle[1]
        rules = load_rules(body)
        self._bundle = (headers.get("ETag") or headers.get("etag"), rules)
        return rules

    def invalidate(self, system_id: str | None = None) -> None:
        if system_id is None:
            self._cache.clear()
        else:
            self._cache.pop(system_id, None)

    def report(self, event: dict) -> None:
        status, _, body = self._call("POST", "/api/v1/events", event)
        if status >= 400 and status != 409:
            raise ContextError(f"the server refused the verdict: {body}")
