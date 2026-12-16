"""OPA decision logs as ``rai.policy.decided`` (events.md part 6, governance).

Point OPA's decision log plugin at this receiver and every policy decision becomes an event:

    # opa config.yaml
    services:
      rai:
        url: https://rai-events.internal
        credentials: {bearer: {token: "${RAI_OPA_TOKEN}"}}
    decision_logs:
      service: rai
      resource: /opa/logs

    # the receiver (FastAPI)
    from rai_events.integrations.opa import add_routes
    add_routes(app, rai, token=os.environ["RAI_OPA_TOKEN"])

Or call :func:`decision_event` yourself for entries you already have. The decision's input is never sent, only its
sha256, because it can hold personal data. A deny is governance evidence; an allow is operational. The package is
the decision path without its last part (``rai/tools/allow`` gives ``rai.tools``), so control rules and section
links can pick one policy's decisions out.
"""

import gzip
import hmac
import json
from typing import Any, Iterable, Mapping

from ..ids import sha256_hex

__all__ = ["decision_data", "decision_event_attrs", "emit_decisions", "add_routes", "read_log_body"]


def _result(result: Any) -> tuple[str, list]:
    if isinstance(result, bool):
        return ("allow" if result else "deny"), []
    if isinstance(result, Mapping):
        allow = result.get("allow", result.get("allowed"))
        reasons = result.get("reasons") or result.get("deny") or []
        if isinstance(reasons, (str, bytes)):
            reasons = [reasons]
        if allow is None:
            allow = not reasons
        return ("allow" if allow else "deny"), sorted(str(r) for r in reasons)
    return "deny", [f"unexpected result: {type(result).__name__}"]


def decision_data(entry: Mapping[str, Any]) -> dict:
    """The ``rai.policy.decided`` data of one OPA decision log entry."""
    path = str(entry.get("path") or "").strip("/")
    package = ".".join(path.split("/")[:-1]) if "/" in path else path
    bundles = entry.get("bundles") or {}
    revision = next((str(b.get("revision", "")) for b in bundles.values() if isinstance(b, Mapping)), "")
    result, reasons = _result(entry.get("result"))
    return {"decision_id": str(entry.get("decision_id") or sha256_hex(entry)[:32]), "package": package or "unknown",
            "bundle_revision": revision, "result": result, "input_sha256": sha256_hex(entry.get("input")),
            "reasons": reasons}


def decision_event_attrs(entry: Mapping[str, Any], data: Mapping[str, Any]) -> dict:
    inp = entry.get("input") if isinstance(entry.get("input"), Mapping) else {}
    labels = entry.get("labels") or {}
    attrs = {"evidenceclass": "governance" if data["result"] == "deny" else "operational",
             "systemid": inp.get("system_id") or labels.get("system_id"),
             "time": entry.get("timestamp")}
    if entry.get("trace_id") or labels.get("correlationid"):
        attrs["correlationid"] = entry.get("trace_id") or labels.get("correlationid")
    return {k: v for k, v in attrs.items() if v}


def emit_decisions(rai: Any, entries: Iterable[Mapping[str, Any]]) -> list[str]:
    """Emit one ``rai.policy.decided`` per entry; returns the event ids."""
    out = []
    for entry in entries:
        data = decision_data(entry)
        attrs = decision_event_attrs(entry, data)
        if "time" in attrs:
            attrs["time"] = _rfc3339(attrs["time"])
        out.append(rai.emit("rai.policy.decided", data, **attrs))
    return out


def _rfc3339(value: str) -> str:
    # OPA writes up to nanoseconds ("2026-12-16T10:00:00.123456789Z", or ".5Z"); the envelope takes microseconds
    if "." in value and value.endswith("Z"):
        head, frac = value[:-1].split(".", 1)
        return f"{head}.{frac[:6].ljust(6, '0')}Z"
    return value


def read_log_body(body: bytes) -> list[dict]:
    """The entries of one decision log upload: a JSON array, gzip compressed as OPA sends it, or plain."""
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    entries = json.loads(body or b"[]")
    if isinstance(entries, Mapping):
        entries = [entries]
    if not isinstance(entries, list) or not all(isinstance(e, Mapping) for e in entries):
        raise ValueError("a decision log upload is a JSON array of objects")
    return entries


def add_routes(app: Any, rai: Any, *, path: str = "/opa/logs", token: str | None = None) -> None:
    """``POST <path>`` for OPA's decision log plugin on a FastAPI app. With a token, OPA must send it as a bearer
    token; without one, put the route behind your own authentication."""
    from fastapi import Request
    from fastapi.responses import JSONResponse

    @app.post(path, include_in_schema=False)
    async def opa_logs(request: Request) -> JSONResponse:
        if token is not None:
            given = request.headers.get("authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return JSONResponse({"detail": "a bearer token is needed"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        try:
            entries = read_log_body(await request.body())
        except (ValueError, OSError) as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        ids = emit_decisions(rai, entries)
        return JSONResponse({"accepted": len(ids)}, status_code=200)
