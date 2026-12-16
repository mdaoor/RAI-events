"""The ingest gateway (architecture.md 7), without a web framework: the HTTP app in `app.py` only wraps this.

For each event it:
1. reads CloudEvents in structured (`application/cloudevents+json`), batch (`application/cloudevents-batch+json`)
   or binary mode (`ce-*` headers, body is `data`);
2. checks the producer token's grants: the event's `source`, `type` and `systemid` must each match one of the
   token's patterns, so a token for one system cannot emit for another;
3. validates the envelope and `data` against the schema bundle from the registry (retired types are unknown);
4. sets `authtype` and `authid` itself, whatever the caller sent;
5. publishes the accepted events through the configured backend, or spools them to disk when the bus is down.
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from ..backends import Backend, BackendError
from ..envelope import SchemaStore, check, complete

log = logging.getLogger("rai_events.gateway")

STRUCTURED = "application/cloudevents+json"
BATCH = "application/cloudevents-batch+json"
MAX_BODY = 5 * 1024 * 1024
MAX_BATCH = 1000


class GatewayError(Exception):
    def __init__(self, status: int, detail: str, problems: Iterable[str] = ()) -> None:
        super().__init__(detail)
        self.status, self.detail, self.problems = status, detail, list(problems)


# --------------------------------------------------------------------------- schemas from a registry bundle
class BundleStore(SchemaStore):
    """A SchemaStore whose catalog is the registry bundle instead of the package."""

    def __init__(self, bundle: Mapping[str, Any]) -> None:
        super().__init__()
        self.version = str(bundle.get("version", ""))
        self.catalog = {}
        if bundle.get("blocks"):
            self.blocks = dict(bundle["blocks"])
            self._by_id[self.blocks["$id"]] = self.blocks
        for t, info in (bundle.get("types") or {}).items():
            schema = dict(info["schema"])
            sid = f"rai:schema:{t}:{info['version']}"
            schema["$id"] = sid
            self.catalog[t] = {"version": info["version"], "stage": info.get("stage"),
                               "evidenceclass": info.get("evidenceclass"), "status": info.get("status", "active"),
                               "routing": info.get("routing") or {}}
            self._by_id[sid] = schema

    def schema(self, event_type: str) -> dict:
        if event_type not in self.catalog:
            raise KeyError(f"unknown event type {event_type!r}")
        return self._by_id[f"rai:schema:{event_type}:{self.catalog[event_type]['version']}"]


class Source(Protocol):
    def schemas(self) -> BundleStore: ...
    def producer(self, token: str) -> dict | None: ...


class LocalSource:
    """The registry in the same process."""

    def __init__(self, registry: Any) -> None:
        self.registry = registry
        self._store: BundleStore | None = None

    def schemas(self) -> BundleStore:
        b = self.registry.bundle()
        if self._store is None or self._store.version != b["version"]:
            self._store = BundleStore(b)
        return self._store

    def producer(self, token: str) -> dict | None:
        return _find(self.registry.producers_bundle()["producers"], token)

    def count(self, accepted: Mapping[str, int], rejected: Mapping[str, int]) -> None:
        self.registry.count(accepted, rejected)


def _find(producers: Iterable[Mapping[str, Any]], token: str) -> dict | None:
    h = hashlib.sha256(token.encode("utf-8")).hexdigest()
    for p in producers:
        if hmac.compare_digest(str(p["token_sha256"]), h):
            return dict(p)
    return None


class RemoteSource:
    """The registry over HTTP: GET the schema and producer bundles with ETags, re-checked every `ttl` seconds."""

    def __init__(self, url: str, token: str, *, ttl: float = 30.0, timeout: float = 10.0, opener: Callable | None = None):
        self.url, self.token, self.ttl, self.timeout = url.rstrip("/"), token, ttl, timeout
        self._open = opener or urllib.request.urlopen
        self._cache: dict[str, tuple[float, str | None, Any]] = {}
        self._store: BundleStore | None = None
        self._lock = threading.Lock()

    def _get(self, path: str) -> Any:
        hit = self._cache.get(path)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[2]
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if hit and hit[1]:
            headers["If-None-Match"] = hit[1]
        req = urllib.request.Request(self.url + path, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read())
                etag = dict(resp.headers).get("ETag") or dict(resp.headers).get("etag")
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and hit:
                self._cache[path] = (time.monotonic(), hit[1], hit[2])
                return hit[2]
            if hit:
                log.warning("registry answered %s for %s; using the last copy", exc.code, path)
                return hit[2]
            raise GatewayError(503, f"the schema registry answered {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            if hit:
                log.warning("registry unreachable (%s); using the last copy", exc)
                return hit[2]
            raise GatewayError(503, f"the schema registry is unreachable: {exc}") from exc
        self._cache[path] = (time.monotonic(), etag, body)
        return body

    def schemas(self) -> BundleStore:
        b = self._get("/api/v1/event-schemas/bundle")
        with self._lock:
            if self._store is None or self._store.version != b.get("version"):
                self._store = BundleStore(b)
            return self._store

    def producer(self, token: str) -> dict | None:
        return _find(self._get("/api/v1/producers/bundle").get("producers") or [], token)


# --------------------------------------------------------------------------- disk spool for sidecar mode
class Spool:
    """Accepted events that the bus could not take yet, as NDJSON files, sent again oldest first."""

    def __init__(self, path: str | Path, max_bytes: int = 512 * 1024 * 1024) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.path.glob("*.ndjson"))

    def files(self) -> list[Path]:
        return sorted(self.path.glob("*.ndjson"))

    def put(self, events: list[dict]) -> None:
        data = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in events).encode()
        with self._lock:
            if self.size() + len(data) > self.max_bytes:
                raise GatewayError(503, "the bus is down and the spool is full")
            name = self.path / f"{time.time_ns():020d}-{os.getpid()}.ndjson"
            tmp = name.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, name)

    def flush(self, backend: Backend) -> int:
        sent = 0
        with self._lock:
            for f in self.files():
                events = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
                try:
                    backend.publish(events)
                except BackendError as exc:
                    log.info("spool flush stopped: %s", exc)
                    break
                f.unlink()
                sent += len(events)
        return sent


# --------------------------------------------------------------------------- reading the three modes
def read_events(body: bytes, content_type: str, headers: Mapping[str, str]) -> list[dict]:
    if len(body) > MAX_BODY:
        raise GatewayError(413, f"the body is over {MAX_BODY} bytes")
    ct = (content_type or "").split(";")[0].strip().lower()
    lower = {k.lower(): v for k, v in headers.items()}
    if "ce-specversion" in lower:                                  # binary mode
        ev: dict[str, Any] = {k[3:]: v for k, v in lower.items() if k.startswith("ce-")}
        if body:
            if ct in ("application/json", "") or ct.endswith("+json"):
                try:
                    ev["data"] = json.loads(body)
                except ValueError as exc:
                    raise GatewayError(400, f"the body is not JSON: {exc}") from exc
            else:
                ev["data_base64"] = base64.b64encode(body).decode()
            ev["datacontenttype"] = ct or "application/json"
        return [ev]
    try:
        parsed = json.loads(body or b"null")
    except ValueError as exc:
        raise GatewayError(400, f"the body is not JSON: {exc}") from exc
    if ct == BATCH or isinstance(parsed, list):
        if not isinstance(parsed, list):
            raise GatewayError(400, "a batch is a JSON array of events")
        if len(parsed) > MAX_BATCH:
            raise GatewayError(413, f"a batch holds at most {MAX_BATCH} events")
        if not all(isinstance(e, dict) for e in parsed):
            raise GatewayError(400, "every item of a batch is an event object")
        return parsed
    if isinstance(parsed, dict):
        return [parsed]
    raise GatewayError(400, "send a CloudEvent, a batch or a binary-mode event")


# --------------------------------------------------------------------------- the gateway
@dataclass
class Result:
    accepted: list[str] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    spooled: int = 0

    def status(self) -> int:
        if self.accepted:
            return 202
        if self.rejected and all(r.get("status") == 403 for r in self.rejected):
            return 403
        return 400

    def body(self) -> dict:
        return {"accepted": len(self.accepted), "ids": self.accepted, "rejected": self.rejected,
                "spooled": self.spooled}


class Gateway:
    def __init__(self, backend: Backend, source: Any, *, spool: Spool | None = None, authtype: str = "api_key") -> None:
        self.backend, self.source, self.spool, self.authtype = backend, source, spool, authtype
        self.stats: Counter = Counter()

    def authenticate(self, authorization: str | None) -> dict:
        token = (authorization or "")
        if not token.lower().startswith("bearer ") or not token[7:].strip():
            raise GatewayError(401, "send the producer token as a bearer token")
        producer = self.source.producer(token[7:].strip())
        if producer is None:
            raise GatewayError(401, "unknown or revoked producer token")
        return producer

    @staticmethod
    def refused(producer: Mapping[str, Any], event: Mapping[str, Any]) -> list[str]:
        out = []
        if not grants(producer.get("sources") or [], _s(event.get("source"))):
            out.append(f"this token may not emit from source {event.get('source')!r}")
        if not grants(producer.get("types") or [], _s(event.get("type"))):
            out.append(f"this token may not emit {event.get('type')!r}")
        sid = event.get("systemid")
        if sid is None and "*" not in (producer.get("systems") or []):
            out.append("this token emits only for named systems; set systemid")
        elif sid is not None and not grants(producer.get("systems") or [], str(sid).lower()):
            out.append(f"this token may not emit for system {sid}")
        return out

    def ingest(self, authorization: str | None, body: bytes, content_type: str,
               headers: Mapping[str, str] | None = None) -> Result:
        producer = self.authenticate(authorization)
        events = read_events(body, content_type, headers or {})
        schemas = self.source.schemas()
        result, good = Result(), []
        accepted_by_type: Counter = Counter()
        rejected_by_type: Counter = Counter()
        for raw in events:
            ev = {k: v for k, v in raw.items() if k not in ("authtype", "authid")}
            eid, etype = ev.get("id"), _s(ev.get("type")) or "?"
            denied = self.refused(producer, ev)
            if denied:
                result.rejected.append({"id": eid, "type": etype, "status": 403, "problems": denied})
                rejected_by_type[etype] += 1
                continue
            if schemas.info(etype) is None:
                result.rejected.append({"id": eid, "type": etype, "status": 400,
                                        "problems": [f"unknown or retired event type {etype!r}"]})
                rejected_by_type[etype] += 1
                continue
            ev = complete(ev, schemas)
            ev["authtype"], ev["authid"] = self.authtype, f"producer:{producer['id']}"
            problems = check(ev, schemas)
            if problems:
                result.rejected.append({"id": eid, "type": etype, "status": 400,
                                        "problems": [str(p) for p in problems[:20]]})
                rejected_by_type[etype] += 1
                continue
            good.append(ev)
            accepted_by_type[etype] += 1
        if good:
            self._publish(good, result)
            result.accepted = [str(e["id"]) for e in good]
        self.stats.update({"accepted": len(good), "rejected": len(result.rejected)})
        if hasattr(self.source, "count"):
            try:
                self.source.count(dict(accepted_by_type), dict(rejected_by_type))
            except Exception as exc:  # noqa: BLE001 - counts must never stop ingest
                log.warning("could not count events: %s", exc)
        return result

    def _publish(self, events: list[dict], result: Result) -> None:
        if self.spool is not None and self.spool.files():
            self.spool.flush(self.backend)
        try:
            if self.spool is not None and self.spool.files():
                raise BackendError("older spooled events are still waiting")
            self.backend.publish(events)
        except BackendError as exc:
            if self.spool is None or not exc.retryable:
                raise GatewayError(503, f"the event bus refused the events: {exc}") from exc
            self.spool.put(events)
            result.spooled = len(events)


def grants(patterns: Iterable[str], value: str | None) -> bool:
    """True when `value` matches one of the glob patterns (`*` matches anything, including no value)."""
    for p in patterns:
        if p == "*" or (value is not None and fnmatch.fnmatchcase(value, p)):
            return True
    return False


def _s(v: Any) -> str | None:
    return v if isinstance(v, str) else None


__all__ = ["Gateway", "GatewayError", "BundleStore", "LocalSource", "RemoteSource", "Spool", "Result", "read_events",
           "STRUCTURED", "BATCH", "grants"]
