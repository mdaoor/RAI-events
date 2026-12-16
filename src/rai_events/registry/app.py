"""The registry service: JSON API, the admin page and (optionally) the gateway, in one FastAPI app.

    from rai_events.registry import Registry, People, create_app
    app = create_app(Registry("postgresql+psycopg://..."), People.from_file("people.yaml"), gateway=...)

API callers send `Authorization: Bearer <token>`; the admin page signs people in with the same token and keeps a
signed cookie, and every form and API call from the page carries a CSRF token.
"""
from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import os
import secrets
import time
from typing import Any, Callable
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..validate import SchemaError, Validator
from . import admin
from .store import People, Person, Registry, RegistryError, sha256
from .xregistry import export_xregistry, import_xregistry

COOKIE = "rai_registry"
SESSION_SECONDS = 8 * 3600
MAX_FORM = 2 * 1024 * 1024


class Sessions:
    """Signed cookie `<token sha256>.<expiry>.<hmac>`: roles are looked up again on every request."""

    def __init__(self, secret: bytes) -> None:
        self.secret = secret

    def _sig(self, text: str) -> str:
        return hmac.new(self.secret, text.encode(), hashlib.sha256).hexdigest()

    def make(self, token_hash: str) -> str:
        body = f"{token_hash}.{int(time.time()) + SESSION_SECONDS}"
        return f"{body}.{self._sig(body)}"

    def read(self, cookie: str | None) -> str | None:
        try:
            token_hash, exp, sig = (cookie or "").split(".")
        except ValueError:
            return None
        if not hmac.compare_digest(sig, self._sig(f"{token_hash}.{exp}")) or int(exp) < time.time():
            return None
        return token_hash

    def csrf(self, cookie: str) -> str:
        return self._sig("csrf:" + cookie)[:32]


def _problem(status: int, detail: str, problems: Any = (), kind: str = "") -> JSONResponse:
    body = {"title": detail, "status": status, "detail": detail}
    if problems:
        body["problems"] = list(problems)
    if kind:
        body["kind"] = kind
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def create_app(registry: Registry, people: People, *, gateway: Any = None, secret: bytes | None = None,
               secure_cookie: bool | None = None) -> FastAPI:
    """The registry app. `gateway` (a rai_events.gateway.Gateway) adds POST /v1/events to the same service."""
    app = FastAPI(title="RAI event registry", version="1", docs_url="/api/docs", redoc_url=None)
    sessions = Sessions(secret or os.environ.get("RAI_REGISTRY_SECRET", "").encode() or secrets.token_bytes(32))
    secure = secure_cookie if secure_cookie is not None else os.environ.get("RAI_REGISTRY_INSECURE_COOKIE") != "1"
    app.state.registry, app.state.people = registry, people

    by_hash = {h: p for h, p in getattr(people, "_by_hash", {}).items()}

    def person_from(request: Request, *, need_csrf: bool) -> Person | None:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return people.authenticate(auth[7:].strip())
        cookie = request.cookies.get(COOKIE)
        token_hash = sessions.read(cookie)
        if token_hash is None:
            return None
        if need_csrf and request.method not in ("GET", "HEAD"):
            sent = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(sent, sessions.csrf(cookie or "")):
                return None
        return by_hash.get(token_hash)

    @app.exception_handler(RegistryError)
    async def _registry_error(_: Request, exc: RegistryError) -> JSONResponse:
        return _problem(exc.status, exc.detail, exc.problems, exc.kind)

    def who(request: Request) -> Person:
        p = person_from(request, need_csrf=True)
        if p is None:
            raise RegistryError(401, "send a registry token as a bearer token, or sign in on the admin page",
                                kind="unauthenticated")
        return p

    async def body_json(request: Request) -> Any:
        raw = await request.body()
        if len(raw) > MAX_FORM:
            raise RegistryError(413, "the request is too large", kind="too-large")
        try:
            return json.loads(raw or b"{}")
        except ValueError as exc:
            raise RegistryError(400, f"the body is not JSON: {exc}", kind="invalid") from exc

    # ------------------------------------------------------------------ health
    @app.get("/healthz")
    def healthz() -> dict:
        out = {"status": "ok", "types": len(registry.bundle()["types"])}
        if gateway is not None:
            out["gateway"] = dict(gateway.stats)
        return out

    # ------------------------------------------------------------------ event schemas
    @app.get("/api/v1/event-schemas")
    def list_types(request: Request, stage: str | None = None, status: str | None = None) -> list[dict]:
        who(request)
        return registry.list_types(stage, status)

    @app.post("/api/v1/event-schemas", status_code=201)
    async def create_type(request: Request) -> dict:
        p, b = who(request), await body_json(request)
        return registry.create_type(p, str(b.get("type", "")), stage=str(b.get("stage", "")),
                                    evidenceclass=str(b.get("evidenceclass", "")), owner=str(b.get("owner", "")),
                                    description=str(b.get("description", "")), schema=b.get("schema"))

    @app.get("/api/v1/event-schemas/bundle")
    def bundle(request: Request) -> Response:
        who(request)
        b = registry.bundle()
        etag = f'"{b["version"]}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(b, headers={"ETag": etag, "Cache-Control": "no-cache"})

    @app.get("/api/v1/event-schemas/export")
    def export(request: Request, format: str = "xregistry", include_inactive: bool = False) -> Response:
        who(request)
        if format != "xregistry":
            raise RegistryError(400, "format is xregistry (use the CLI for a folder export)", kind="invalid")
        return JSONResponse(export_xregistry(registry, include_inactive=include_inactive),
                            headers={"Content-Disposition": 'attachment; filename="rai-events.xregistry.json"'})

    @app.post("/api/v1/event-schemas/import")
    async def import_doc(request: Request) -> dict:
        p, doc = who(request), await body_json(request)
        return import_xregistry(registry, p, doc)

    @app.get("/api/v1/event-schemas/{event_type}")
    def get_type(request: Request, event_type: str) -> dict:
        who(request)
        return registry.get_type(event_type)

    @app.patch("/api/v1/event-schemas/{event_type}")
    async def settings(request: Request, event_type: str) -> dict:
        p, b = who(request), await body_json(request)
        return registry.set_settings(p, event_type, owner=b.get("owner"), description=b.get("description"),
                                     compat_mode=b.get("compat"), routing=b.get("routing"))

    @app.delete("/api/v1/event-schemas/{event_type}", status_code=204)
    def delete_type(request: Request, event_type: str) -> Response:
        registry.delete_type(who(request), event_type)
        return Response(status_code=204)

    @app.post("/api/v1/event-schemas/{event_type}/check")
    async def check_draft(request: Request, event_type: str) -> dict:
        who(request)
        b = await body_json(request)
        return registry.check_draft(event_type, b.get("schema"), bool(b.get("major")))

    @app.post("/api/v1/event-schemas/{event_type}/test")
    async def test_sample(request: Request, event_type: str) -> dict:
        who(request)
        b = await body_json(request)
        return sample_problems(event_type, b.get("data"), b.get("version"))

    def sample_problems(event_type: str, data: Any, version: str | None = None) -> dict:
        t = registry.get_type(event_type)
        schema = registry.get_version(event_type, version)["schema"] if version else t["schema"]
        if schema is None:
            versions = [v["version"] for v in t["versions"]]
            schema = registry.get_version(event_type, versions[0])["schema"] if versions else None
        if schema is None:
            raise RegistryError(422, f"{event_type} has no schema yet", kind="no-schema")
        try:
            problems = [str(p) for p in Validator(schema, {registry.blocks["$id"]: registry.blocks}).errors(data)]
        except SchemaError as exc:
            problems = [f"schema does not compile: {exc}"]
        return {"type": event_type, "version": schema.get("$id", "").rsplit(":", 1)[-1], "valid": not problems,
                "problems": problems, "data": data}

    @app.get("/api/v1/event-schemas/{event_type}/versions/{version}")
    def get_version(request: Request, event_type: str, version: str) -> dict:
        who(request)
        return registry.get_version(event_type, version)

    @app.post("/api/v1/event-schemas/{event_type}/versions", status_code=201)
    async def propose(request: Request, event_type: str) -> dict:
        p, b = who(request), await body_json(request)
        return registry.propose(p, event_type, b.get("schema"), comment=str(b.get("comment", "")),
                                major=bool(b.get("major")))

    @app.post("/api/v1/event-schemas/{event_type}/versions/{version}/decision")
    async def decide(request: Request, event_type: str, version: str) -> dict:
        p, b = who(request), await body_json(request)
        return registry.decide(p, event_type, version, str(b.get("decision", "")), str(b.get("comment", "")))

    @app.post("/api/v1/event-schemas/{event_type}/status")
    async def set_status(request: Request, event_type: str) -> dict:
        p, b = who(request), await body_json(request)
        return registry.set_status(p, event_type, str(b.get("status", "")), str(b.get("reason", "")))

    @app.post("/api/v1/event-schemas/{event_type}/mappings", status_code=201)
    async def add_mapping(request: Request, event_type: str) -> dict:
        p, b = who(request), await body_json(request)
        return registry.add_mapping(p, event_type, str(b.get("field", "")), str(b.get("handover", "")),
                                    str(b.get("control", "")), str(b.get("note", "")))

    @app.delete("/api/v1/event-schemas/{event_type}/mappings/{mapping_id}", status_code=204)
    def remove_mapping(request: Request, event_type: str, mapping_id: int) -> Response:
        registry.remove_mapping(who(request), event_type, mapping_id)
        return Response(status_code=204)

    # ------------------------------------------------------------------ producers
    @app.get("/api/v1/producers")
    def list_producers(request: Request) -> list[dict]:
        who(request)
        return registry.list_producers()

    @app.get("/api/v1/producers/bundle")
    def producers_bundle(request: Request) -> Response:
        p = who(request)
        if not (p.has("reader") or p.has("schema_admin")):
            raise RegistryError(403, "the producer bundle is for gateways (reader) and schema admins", kind="forbidden")
        b = registry.producers_bundle()
        etag = f'"{b["version"]}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(b, headers={"ETag": etag, "Cache-Control": "no-cache"})

    @app.post("/api/v1/producers", status_code=201)
    async def create_producer(request: Request) -> dict:
        p, b = who(request), await body_json(request)
        view, token = registry.create_producer(p, str(b.get("id", "")), name=str(b.get("name", "")),
                                               sources=list(b.get("sources") or []), types=list(b.get("types") or []),
                                               systems=list(b.get("systems") or []))
        return {"producer": view, "token": token, "note": "the token is shown once; only its SHA-256 is kept"}

    @app.post("/api/v1/producers/{pid}/revoke")
    def revoke_producer(request: Request, pid: str) -> dict:
        return registry.revoke_producer(who(request), pid)

    @app.get("/api/v1/registry/history")
    def history(request: Request, limit: int = 50) -> list[dict]:
        who(request)
        return registry.recent(min(max(limit, 1), 500))

    # ------------------------------------------------------------------ the gateway, when it runs in this service
    if gateway is not None:
        from ..gateway.app import add_routes
        add_routes(app, gateway)

    # ------------------------------------------------------------------ admin pages
    def html(text: str, status: int = 200) -> HTMLResponse:
        return HTMLResponse(text, status_code=status, headers={
            "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                       "frame-ancestors 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store"})

    def signed_in(request: Request) -> tuple[Person, str] | None:
        cookie = request.cookies.get(COOKIE)
        h = sessions.read(cookie)
        if h is None or h not in by_hash:
            return None
        return by_hash[h], sessions.csrf(cookie or "")

    async def form(request: Request, csrf: str) -> dict[str, str]:
        raw = await request.body()
        if len(raw) > MAX_FORM:
            raise RegistryError(413, "the form is too large", kind="too-large")
        data = {k: v[0] for k, v in parse_qs(raw.decode("utf-8"), keep_blank_values=True).items()}
        if not hmac.compare_digest(data.get("csrf", ""), csrf):
            raise RegistryError(403, "the form expired; reload the page and try again", kind="csrf")
        return data

    def page_route(fn: Callable) -> Callable:
        """Admin page handler: signs in, turns RegistryError into a page with the message."""
        async def wrapper(request: Request, **kw: Any) -> Response:
            s = signed_in(request)
            if s is None:
                return RedirectResponse("/admin/login", status_code=303)
            try:
                return await fn(request, s[0], s[1], **kw)
            except RegistryError as exc:
                text = exc.detail + (": " + "; ".join(exc.problems) if exc.problems else "")
                back = kw.get("event_type")
                if back:
                    try:
                        return html(admin.type_page(registry.get_type(back), s[0], s[1], msg=text, bad=True),
                                    exc.status)
                    except RegistryError:
                        pass
                return html(admin.catalog(registry.list_types(), None, s[0], msg=text, bad=True), exc.status)
        wrapper.__name__ = fn.__name__
        sig = inspect.signature(fn)
        wrapper.__signature__ = sig.replace(  # type: ignore[attr-defined]
            parameters=[v for k, v in sig.parameters.items() if k not in ("p", "csrf")])
        return wrapper

    @app.get("/admin/login", include_in_schema=False)
    def login_page() -> HTMLResponse:
        return html(admin.login())

    @app.post("/admin/login", include_in_schema=False)
    async def login(request: Request) -> Response:
        raw = await request.body()
        token = (parse_qs(raw.decode("utf-8")).get("token") or [""])[0]
        if people.authenticate(token) is None:
            return html(admin.page("Sign in", admin.login().split("<main>")[1].split("</main>")[0],
                                   msg="That token is not in the registry's people file.", bad=True), 401)
        resp = RedirectResponse("/admin", status_code=303)
        resp.set_cookie(COOKIE, sessions.make(sha256(token)), max_age=SESSION_SECONDS, httponly=True,
                        samesite="strict", secure=secure, path="/")
        return resp

    @app.post("/admin/logout", include_in_schema=False)
    def logout() -> Response:
        resp = RedirectResponse("/admin/login", status_code=303)
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/admin", include_in_schema=False)
    @page_route
    async def admin_home(request: Request, p: Person, csrf: str) -> Response:
        stage = request.query_params.get("stage") or None
        return html(admin.catalog(registry.list_types(stage), stage, p, msg=request.query_params.get("msg", "")))

    @app.get("/admin/new", include_in_schema=False)
    @page_route
    async def new_page(request: Request, p: Person, csrf: str) -> Response:
        return html(admin.new_type(p, csrf))

    @app.post("/admin/new", include_in_schema=False)
    @page_route
    async def new_post(request: Request, p: Person, csrf: str) -> Response:
        f = await form(request, csrf)
        try:
            t = registry.create_type(p, f.get("type", "").strip(), stage=f.get("stage", ""),
                                     evidenceclass=f.get("evidenceclass", ""), owner=f.get("owner", ""),
                                     description=f.get("description", ""))
        except RegistryError as exc:
            text = exc.detail + (": " + "; ".join(exc.problems) if exc.problems else "")
            return html(admin.new_type(p, csrf, text, f), exc.status)
        return RedirectResponse(f"/admin/types/{quote(t['type'])}?msg=" + quote("Added as a draft."), status_code=303)

    @app.get("/admin/types/{event_type}", include_in_schema=False)
    @page_route
    async def type_get(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        t = registry.get_type(event_type)
        diff = None
        other = request.query_params.get("diff")
        if other:
            v = registry.get_version(event_type, other)
            base = t["version"] or other
            a = registry.get_version(event_type, base)["schema"] if t["version"] else {}
            diff = (a, v["schema"], f"active {base}", f"version {other}")
        return html(admin.type_page(t, p, csrf, diff=diff, msg=request.query_params.get("msg", "")))

    @app.post("/admin/types/{event_type}/draft", include_in_schema=False)
    @page_route
    async def type_draft(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        f = await form(request, csrf)
        try:
            schema = json.loads(f.get("schema", ""))
        except ValueError as exc:
            return html(admin.type_page(registry.get_type(event_type), p, csrf, draft_text=f.get("schema", ""),
                                        msg=f"The schema is not JSON: {exc}", bad=True), 422)
        try:
            v = registry.propose(p, event_type, schema, comment=f.get("comment", ""), major=bool(f.get("major")))
        except RegistryError as exc:
            text = exc.detail + (": " + "; ".join(exc.problems) if exc.problems else "")
            return html(admin.type_page(registry.get_type(event_type), p, csrf, draft_text=f.get("schema", ""),
                                        msg=text, bad=True), exc.status)
        return RedirectResponse(f"/admin/types/{quote(event_type)}?diff={v['version']}&msg="
                                + quote(f"Saved draft {v['version']}."), status_code=303)

    @app.post("/admin/types/{event_type}/versions/{version}/decide", include_in_schema=False)
    @page_route
    async def type_decide(request: Request, p: Person, csrf: str, event_type: str, version: str) -> Response:
        f = await form(request, csrf)
        v = registry.decide(p, event_type, version, f.get("decision", ""), f.get("comment", ""))
        return RedirectResponse(f"/admin/types/{quote(event_type)}?msg=" + quote(f"Version {version} is {v['status']}."),
                                status_code=303)

    @app.post("/admin/types/{event_type}/test", include_in_schema=False)
    @page_route
    async def type_test(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        f = await form(request, csrf)
        try:
            data = json.loads(f.get("data", "") or "null")
        except ValueError as exc:
            data, result = f.get("data", ""), {"problems": [f"not JSON: {exc}"]}
        else:
            result = sample_problems(event_type, data)
        return html(admin.type_page(registry.get_type(event_type), p, csrf,
                                    test={"data": data, "problems": result["problems"]}))

    @app.post("/admin/types/{event_type}/settings", include_in_schema=False)
    @page_route
    async def type_settings(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        f = await form(request, csrf)
        current = registry.get_type(event_type)
        routing = {k: f.get(k, "") for k in ("topic", "evidenceclass", "sampling")}
        registry.set_settings(p, event_type, owner=f.get("owner"), description=f.get("description"),
                              compat_mode=f.get("compat") if f.get("compat") != current["compat"] else None,
                              routing=routing)
        return RedirectResponse(f"/admin/types/{quote(event_type)}?msg=" + quote("Settings saved."), status_code=303)

    @app.post("/admin/types/{event_type}/status", include_in_schema=False)
    @page_route
    async def type_status(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        f = await form(request, csrf)
        t = registry.set_status(p, event_type, f.get("status", ""), f.get("reason", ""))
        return RedirectResponse(f"/admin/types/{quote(event_type)}?msg=" + quote(f"{event_type} is {t['status']}."),
                                status_code=303)

    @app.post("/admin/types/{event_type}/mappings", include_in_schema=False)
    @page_route
    async def type_mapping(request: Request, p: Person, csrf: str, event_type: str) -> Response:
        f = await form(request, csrf)
        registry.add_mapping(p, event_type, f.get("field", ""), f.get("handover", ""), f.get("control", ""),
                             f.get("note", ""))
        return RedirectResponse(f"/admin/types/{quote(event_type)}?msg=" + quote("Mapping added."), status_code=303)

    @app.post("/admin/types/{event_type}/mappings/{mapping_id}/delete", include_in_schema=False)
    @page_route
    async def type_mapping_delete(request: Request, p: Person, csrf: str, event_type: str, mapping_id: int) -> Response:
        await form(request, csrf)
        registry.remove_mapping(p, event_type, int(mapping_id))
        return RedirectResponse(f"/admin/types/{quote(event_type)}?msg=" + quote("Mapping removed."), status_code=303)

    @app.get("/admin/producers", include_in_schema=False)
    @page_route
    async def producers_page(request: Request, p: Person, csrf: str) -> Response:
        return html(admin.producers(registry.list_producers(), p, csrf, msg=request.query_params.get("msg", "")))

    @app.post("/admin/producers", include_in_schema=False)
    @page_route
    async def producers_post(request: Request, p: Person, csrf: str) -> Response:
        f = await form(request, csrf)
        split = lambda k: [x.strip() for x in f.get(k, "").split(",") if x.strip()]  # noqa: E731
        try:
            view, token = registry.create_producer(p, f.get("id", "").strip(), name=f.get("name", ""),
                                                   sources=split("sources"), types=split("types"),
                                                   systems=split("systems"))
        except RegistryError as exc:
            text = exc.detail + (": " + "; ".join(exc.problems) if exc.problems else "")
            return html(admin.producers(registry.list_producers(), p, csrf, msg=text, bad=True), exc.status)
        return html(admin.producers(registry.list_producers(), p, csrf, new_token=(view["id"], token)))

    @app.post("/admin/producers/{pid}/revoke", include_in_schema=False)
    @page_route
    async def producers_revoke(request: Request, p: Person, csrf: str, pid: str) -> Response:
        await form(request, csrf)
        registry.revoke_producer(p, pid)
        return RedirectResponse("/admin/producers?msg=" + quote(f"Revoked {pid}."), status_code=303)

    @app.get("/admin/import", include_in_schema=False)
    @page_route
    async def import_get(request: Request, p: Person, csrf: str) -> Response:
        return html(admin.import_page(p, csrf))

    @app.post("/admin/import", include_in_schema=False)
    @page_route
    async def import_post(request: Request, p: Person, csrf: str) -> Response:
        f = await form(request, csrf)
        try:
            doc = json.loads(f.get("doc", ""))
        except ValueError as exc:
            return html(admin.import_page(p, csrf, msg=f"Not JSON: {exc}", bad=True), 422)
        return html(admin.import_page(p, csrf, import_xregistry(registry, p, doc), msg="Imported as drafts."))

    @app.get("/admin/history", include_in_schema=False)
    @page_route
    async def history_page(request: Request, p: Person, csrf: str) -> Response:
        return html(admin.history_page(registry.recent(200), p))

    @app.get("/", include_in_schema=False)
    def root() -> Response:
        return RedirectResponse("/admin", status_code=303)

    return app


__all__ = ["create_app", "Sessions"]
