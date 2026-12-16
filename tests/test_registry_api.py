"""Phase 8: the registry API, the admin page and the gateway route, through ASGI."""
import json
import re

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from rai_events.backends.memory import MemoryBackend  # noqa: E402
from rai_events.gateway import Gateway, LocalSource  # noqa: E402
from rai_events.registry import People, Registry, create_app  # noqa: E402
from rai_events.registry.store import sha256  # noqa: E402

SYS_A, SYS_B = "3d4505eb-4bd6-44d3-9163-a729ff37f597", "9e0c1f40-7b1d-4f43-9a51-0d2b7c6f1a11"
ANA = {"Authorization": "Bearer tok-ana"}       # schema admin (platform)
BO = {"Authorization": "Bearer tok-bo"}         # approver (governance)
GW = {"Authorization": "Bearer tok-gw"}         # a gateway (service)
T = "acme.loan.decided"


@pytest.fixture
def env(tmp_path):
    reg = Registry(f"sqlite:///{tmp_path}/r.db")
    people = People({"people": [{"name": "ana", "token_sha256": sha256("tok-ana"), "roles": ["platform"]},
                                {"name": "bo", "token_sha256": sha256("tok-bo"), "roles": ["governance"]},
                                {"name": "gw", "token_sha256": sha256("tok-gw"), "roles": ["service"]}]})
    backend = MemoryBackend()
    app = create_app(reg, people, gateway=Gateway(backend, LocalSource(reg)), secret=b"x" * 32, secure_cookie=False)
    return TestClient(app), reg, backend


def make_type(c):
    r = c.post("/api/v1/event-schemas", headers=ANA,
               json={"type": T, "stage": "inference", "evidenceclass": "inference_sample"})
    assert r.status_code == 201, r.text
    assert c.post(f"/api/v1/event-schemas/{T}/versions/1.0.0/decision", headers=ANA,
                  json={"decision": "activate"}).status_code == 200
    return c.get(f"/api/v1/event-schemas/{T}/versions/1.0.0", headers=ANA).json()["schema"]


def test_needs_a_token(env):
    c, _, _ = env
    assert c.get("/api/v1/event-schemas").status_code == 401
    assert c.get("/api/v1/event-schemas", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/healthz").status_code == 200


def test_a_breaking_edit_is_refused_over_http(env):
    c, _, _ = env
    s = make_type(c)
    s["required"] = ["request_id"]
    check = c.post(f"/api/v1/event-schemas/{T}/check", headers=ANA, json={"schema": s}).json()
    assert check["breaking"] and check["refused"] and check["version"] == "2.0.0"
    r = c.post(f"/api/v1/event-schemas/{T}/versions", headers=ANA, json={"schema": s})
    assert r.status_code == 422 and r.json()["kind"] == "breaking"
    assert r.headers["content-type"].startswith("application/problem+json")
    r = c.post(f"/api/v1/event-schemas/{T}/versions", headers=ANA, json={"schema": s, "major": True})
    assert r.status_code == 201
    assert c.post(f"/api/v1/event-schemas/{T}/versions/2.0.0/decision", headers=ANA,
                  json={"decision": "activate"}).status_code == 403
    assert c.post(f"/api/v1/event-schemas/{T}/versions/2.0.0/decision", headers=BO,
                  json={"decision": "activate"}).json()["status"] == "active"


def test_bundle_has_an_etag(env):
    c, _, _ = env
    r = c.get("/api/v1/event-schemas/bundle", headers=GW)
    assert r.status_code == 200 and r.headers["etag"]
    assert c.get("/api/v1/event-schemas/bundle", headers={**GW, "If-None-Match": r.headers["etag"]}).status_code == 304
    make_type(c)
    assert c.get("/api/v1/event-schemas/bundle", headers={**GW, "If-None-Match": r.headers["etag"]}).status_code == 200


def test_sample_tester(env):
    c, _, _ = env
    make_type(c)
    ok = c.post(f"/api/v1/event-schemas/{T}/test", headers=ANA, json={"data": {"request_id": "r1"}}).json()
    bad = c.post(f"/api/v1/event-schemas/{T}/test", headers=ANA, json={"data": {"request_id": 5}}).json()
    assert ok["valid"] and not bad["valid"] and "request_id" in bad["problems"][0]


def test_producers_and_the_gateway_route(env):
    c, _, backend = env
    make_type(c)
    r = c.post("/api/v1/producers", headers=ANA, json={"id": "loan-api", "sources": ["*"], "types": ["acme.*"],
                                                       "systems": [SYS_A]})
    token = r.json()["token"]
    assert r.status_code == 201 and token not in json.dumps(c.get("/api/v1/producers", headers=ANA).json())
    assert c.get("/api/v1/producers/bundle", headers=BO).status_code == 403
    assert c.get("/api/v1/producers/bundle", headers=GW).status_code == 200
    ev = {"specversion": "1.0", "source": "/apps/loan", "type": T, "systemid": SYS_B, "env": "prod",
          "sensitivity": "internal", "data": {"request_id": "r1"}}
    H = {"Authorization": f"Bearer {token}", "Content-Type": "application/cloudevents+json"}
    r = c.post("/v1/events", headers=H, content=json.dumps(ev))
    assert r.status_code == 403
    ev["systemid"] = SYS_A
    r = c.post("/v1/events", headers=H, content=json.dumps(ev))
    assert r.status_code == 202 and r.json()["accepted"] == 1
    r = c.post("/v1/events", headers={"Content-Type": "application/cloudevents+json"}, content=json.dumps(ev))
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    c.post(f"/api/v1/producers/loan-api/revoke", headers=ANA)
    assert c.post("/v1/events", headers=H, content=json.dumps(ev)).status_code == 401


def test_xregistry_export_and_import(env, tmp_path):
    c, _, _ = env
    make_type(c)
    doc = c.get("/api/v1/event-schemas/export", headers=ANA).json()
    assert T in doc["schemagroups"]["inference"]["schemas"]
    r = c.post("/api/v1/event-schemas/import", headers=ANA, json=doc)
    assert r.status_code == 200 and T in r.json()["unchanged"]


def signed_in(c, token="tok-ana"):
    r = c.post("/admin/login", data={"token": token}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get("/admin/producers")
    return re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)


def test_admin_sign_in_and_cookie(env):
    c, _, _ = env
    assert c.get("/admin", follow_redirects=False).status_code == 303
    assert c.post("/admin/login", data={"token": "nope"}).status_code == 401
    r = c.post("/admin/login", data={"token": "tok-ana"}, follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    page = c.get("/admin?stage=inference")
    assert page.status_code == 200 and "rai.inference.served" in page.text and "rai.training.completed" not in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]


def test_admin_forms_need_the_csrf_token(env):
    c, _, _ = env
    csrf = signed_in(c)
    form = {"type": T, "stage": "inference", "evidenceclass": "inference_sample"}
    assert c.post("/admin/new", data={**form, "csrf": "wrong"}).status_code == 403
    r = c.post("/admin/new", data={**form, "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/admin/types/{T}")
    # the page's own API calls carry the token in a header
    assert c.post(f"/api/v1/event-schemas/{T}/check", json={"schema": {"type": "object"}}).status_code == 401
    assert c.post(f"/api/v1/event-schemas/{T}/check", json={"schema": {"type": "object"}},
                  headers={"X-CSRF-Token": csrf}).status_code == 200


def test_admin_edit_flow(env):
    c, reg, _ = env
    csrf = signed_in(c)
    c.post("/admin/new", data={"csrf": csrf, "type": T, "stage": "inference", "evidenceclass": "inference_sample"})
    r = c.post(f"/admin/types/{T}/versions/1.0.0/decide", data={"csrf": csrf, "decision": "activate"})
    assert r.status_code == 200 and "is active" in r.text
    s = reg.get_version(T, "1.0.0")["schema"]
    s["required"] = ["request_id"]
    r = c.post(f"/admin/types/{T}/draft", data={"csrf": csrf, "schema": json.dumps(s)})
    assert r.status_code == 422 and "breaks backward compatibility" in r.text
    r = c.post(f"/admin/types/{T}/draft", data={"csrf": csrf, "schema": json.dumps(s), "major": "1"})
    assert r.status_code == 200 and "Saved draft 2.0.0" in r.text and "Compare" in r.text
    r = c.post(f"/admin/types/{T}/versions/2.0.0/decide", data={"csrf": csrf, "decision": "activate"})
    assert r.status_code == 403                                   # ana is not an approver
    r = c.post(f"/admin/types/{T}/test", data={"csrf": csrf, "data": '{"request_id": 5}'})
    assert "expected string" in r.text
    r = c.post(f"/admin/types/{T}/settings", data={"csrf": csrf, "topic": "rai.events.loans", "sampling": "0.5",
                                                     "evidenceclass": "", "compat": "backward", "owner": "risk",
                                                     "description": "d"})
    assert r.status_code == 200 and reg.get_type(T)["routing"]["topic"] == "rai.events.loans"
    r = c.post(f"/admin/types/{T}/mappings", data={"csrf": csrf, "field": "/outcome_band",
                                                   "handover": "monitoring.outcomes", "control": "", "note": ""})
    assert "monitoring.outcomes" in r.text
    r = c.post("/admin/producers", data={"csrf": csrf, "id": "loan-api", "sources": "*", "types": "acme.*",
                                         "systems": SYS_A})
    assert "rep_" in r.text and "shown once" in r.text
    assert "version.activated" in c.get("/admin/history").text


def test_admin_text_is_escaped(env):
    c, reg, _ = env
    csrf = signed_in(c)
    c.post("/admin/new", data={"csrf": csrf, "type": T, "stage": "inference", "evidenceclass": "inference_sample",
                               "description": "<script>alert(1)</script>"})
    page = c.get(f"/admin/types/{T}").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
