"""Tells the RAI server about each recorded segment and each daily anchor (step 7 of the recorder).

The bucket is the record; registration makes it findable in the server (one evidence row per segment, linked to the
systems, controls and handover sections inside it) and puts the daily anchor into the server's hash-chained audit
log. The server side of these two calls is built in phase 6. A failed registration never loses evidence: the
recorder keeps it and tries again, and `rai-events anchor` can register a day again.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Protocol

__all__ = ["Registrar", "NullRegistrar", "MemoryRegistrar", "HttpRegistrar", "RegistrarError", "registrar_from_env"]


class RegistrarError(RuntimeError):
    pass


class Registrar(Protocol):
    def segment(self, record: dict) -> None: ...

    def anchor(self, record: dict) -> None: ...


class NullRegistrar:
    """No RAI server yet: the bucket alone holds the evidence."""

    def segment(self, record: dict) -> None:
        return None

    def anchor(self, record: dict) -> None:
        return None


class MemoryRegistrar:
    def __init__(self, fail: bool = False) -> None:
        self.segments: list[dict] = []
        self.anchors: list[dict] = []
        self.fail = fail

    def segment(self, record: dict) -> None:
        if self.fail:
            raise RegistrarError("memory registrar set to fail")
        self.segments.append(record)

    def anchor(self, record: dict) -> None:
        if self.fail:
            raise RegistrarError("memory registrar set to fail")
        self.anchors.append(record)


class HttpRegistrar:
    """POST {url}/api/v1/evidence/segments and {url}/api/v1/evidence/anchors with a bearer token. The calls are
    idempotent on the server (keyed by manifest or anchor sha256), so a retry is safe."""

    def __init__(self, url: str, token: str | None = None, timeout: float | str = 10.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = float(timeout)

    def _post(self, path: str, record: dict) -> None:
        req = urllib.request.Request(self.url + path, data=json.dumps(record).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status >= 300:
                    raise RegistrarError(f"{path}: HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            if exc.code == 409:      # already registered with the same sha256
                return
            raise RegistrarError(f"{path}: HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RegistrarError(f"{path}: {exc}") from exc

    def segment(self, record: dict) -> None:
        self._post("/api/v1/evidence/segments", record)

    def anchor(self, record: dict) -> None:
        self._post("/api/v1/evidence/anchors", record)


def registrar_from_env(environ: dict[str, str] | None = None) -> Registrar:
    """RAI_EVENTS_REGISTRAR_URL (the RAI server) and RAI_EVENTS_REGISTRAR_TOKEN; with no URL, no registration."""
    env = os.environ if environ is None else environ
    url = env.get("RAI_EVENTS_REGISTRAR_URL")
    if not url:
        return NullRegistrar()
    return HttpRegistrar(url, env.get("RAI_EVENTS_REGISTRAR_TOKEN"), env.get("RAI_EVENTS_REGISTRAR_TIMEOUT", 10.0))
