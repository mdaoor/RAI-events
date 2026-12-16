"""Request ids and error counts for a FastAPI (or any ASGI) service.

    from rai_events.integrations.fastapi import RaiEventsMiddleware

    app.add_middleware(RaiEventsMiddleware, rai=rai, errors={"ScoreTimeout": "6f1c...-catalogue-uuid"})

What it does for every HTTP request:

- takes the caller's ``X-Request-ID`` (or makes one) and makes it the request id that ``@rai.inference`` and
  ``@rai.tool`` put in their events, so a served prediction, the tools it called and the error it hit share one id;
  the response carries the same header back;
- counts unhandled exceptions and 5xx answers per error and route, and sends ``rai.error.occurred`` once a window
  (a minute by default) with the count, so an outage is one event a minute and not one per request. The error id
  is the error catalogue's UUID for that exception or status (``errors``), as the handover's error catalogue names
  it; the ones it does not name get an id derived from their name.

Call ``middleware.flush()`` (or let the app's shutdown do it) to send the last window. Use the SDK's own decorators
for the inference and tool events.
"""
from __future__ import annotations

import datetime as _dt
import threading
import time
from typing import Any, Mapping

from ..blocks import CodeRef
from ..ids import derived_id, uuid7
from ..journey import _request

__all__ = ["RaiEventsMiddleware"]



def _iso(t: float) -> str:
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class RaiEventsMiddleware:
    def __init__(self, app: Any, rai: Any, *, errors: Mapping[str, str] | None = None, window_s: float = 60.0,
                 severity: str = "high", header: str = "x-request-id") -> None:
        self.app = app
        self.rai = rai
        self.errors = dict(errors or {})
        self.window_s = window_s
        self.severity = severity
        self.header = header.lower().encode()
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str], int] = {}
        self._start = time.time()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        given = dict(scope.get("headers") or []).get(self.header)
        rid = given.decode("latin-1")[:128] if given else uuid7()
        token = _request.set(rid)
        status = {"code": 500}

        async def send_with_id(message: dict) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status", 500))
                message = dict(message, headers=list(message.get("headers") or []) + [(self.header, rid.encode())])
            await send(message)

        route = scope.get("path", "")
        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            self._count(type(exc).__name__, route)
            raise
        else:
            if status["code"] >= 500:
                self._count(f"HTTP {status['code']}", route)
        finally:
            _request.reset(token)
            if time.time() - self._start >= self.window_s:
                self.flush()

    def _count(self, error: str, route: str) -> None:
        with self._lock:
            self._counts[(error, route)] = self._counts.get((error, route), 0) + 1

    def flush(self) -> int:
        """Send one ``rai.error.occurred`` per error and route of the window that ends now; returns how many."""
        with self._lock:
            counts, start = self._counts, self._start
            self._counts, self._start = {}, time.time()
        end = time.time()
        for (error, route), n in sorted(counts.items()):
            error_id = self.errors.get(error) or derived_id("error", error)
            self.rai.emit("rai.error.occurred", {"error_id": error_id, "code": CodeRef(path=route), "error": error,
                                                 "severity": self.severity, "count": n,
                                                 "window_start": _iso(start), "window_end": _iso(end)})
        return len(counts)
