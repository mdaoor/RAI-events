"""HTTP for the gateway: POST /v1/events (structured, batch or binary CloudEvents) and GET /healthz."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .core import MAX_BODY, Gateway, GatewayError


def add_routes(app: FastAPI, gateway: Gateway) -> None:
    @app.post("/v1/events", tags=["gateway"])
    async def events(request: Request) -> JSONResponse:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY:
            return _problem(GatewayError(413, f"the body is larger than {MAX_BODY} bytes"))
        body = await request.body()
        try:
            result = gateway.ingest(request.headers.get("authorization"), body,
                                    request.headers.get("content-type", ""), dict(request.headers))
        except GatewayError as exc:
            return _problem(exc)
        return JSONResponse(result.body(), status_code=result.status())


def _problem(exc: GatewayError) -> JSONResponse:
    body: dict[str, Any] = {"title": exc.detail, "status": exc.status, "detail": exc.detail}
    if exc.problems:
        body["problems"] = list(exc.problems)
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
    return JSONResponse(body, status_code=exc.status, media_type="application/problem+json", headers=headers)


def create_app(gateway: Gateway) -> FastAPI:
    """A gateway on its own (sidecar or edge), reading schemas and producers from a registry over HTTP."""
    app = FastAPI(title="RAI event gateway", version="1", docs_url=None, redoc_url=None)

    @app.get("/healthz")
    def healthz() -> dict:
        out: dict[str, Any] = {"status": "ok", **dict(gateway.stats)}
        try:
            out["schemas"] = gateway.source.schemas().version
        except GatewayError as exc:
            out["status"], out["registry"] = "degraded", exc.detail
        if gateway.spool is not None:
            out["spooled_bytes"] = gateway.spool.size()
        return out

    add_routes(app, gateway)
    return app


__all__ = ["create_app", "add_routes"]
