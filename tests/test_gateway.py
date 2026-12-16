"""Phase 8: the gateway. Done when a token cannot emit for another system (build order)."""
import json

import pytest

pytest.importorskip("sqlalchemy")

from rai_events.backends.memory import MemoryBackend  # noqa: E402
from rai_events.gateway import BATCH, STRUCTURED, Gateway, GatewayError, LocalSource, RemoteSource, Spool  # noqa: E402
from rai_events.gateway.core import read_events  # noqa: E402
from rai_events.registry import Person, Registry  # noqa: E402

ANA = Person("ana", {"schema_admin", "schema_approver"})
SYS_A, SYS_B = "3d4505eb-4bd6-44d3-9163-a729ff37f597", "9e0c1f40-7b1d-4f43-9a51-0d2b7c6f1a11"


def published(backend):
    return [e for events in backend.log.values() for e in events]


@pytest.fixture
def setup(tmp_path):
    reg = Registry(f"sqlite:///{tmp_path}/r.db")
    _, token = reg.create_producer(ANA, "credit-api", sources=["/apps/credit/*"], types=["rai.inference.*"],
                                   systems=[SYS_A])
    backend = MemoryBackend()
    return reg, Gateway(backend, LocalSource(reg)), backend, "Bearer " + token


def event(**over):
    ev = {"specversion": "1.0", "source": "/apps/credit/api", "type": "rai.inference.served", "systemid": SYS_A,
          "env": "prod", "sensitivity": "internal",
          "data": {"request_id": "q-1", "latency_ms": 42, "outcome": "approve", "explanation_given": True,
                   "ai_disclosed": True, "human_review": False,
                   "model": {"name": "credit-gbm", "version": "3.5.0"}}}
    ev.update(over)
    return ev


def post(gw, auth, *events, mode=BATCH):
    body = json.dumps(list(events) if mode == BATCH else events[0]).encode()
    return gw.ingest(auth, body, mode)


def test_a_token_cannot_emit_for_another_system(setup):
    """Build order, phase 8: 'a token cannot emit for another system'."""
    _, gw, backend, auth = setup
    r = post(gw, auth, event(systemid=SYS_B))
    assert r.status() == 403 and not r.accepted and not published(backend)
    assert "may not emit for system" in r.rejected[0]["problems"][0]


def test_a_token_cannot_emit_other_types_or_sources_or_leave_out_the_system(setup):
    _, gw, _, auth = setup
    assert post(gw, auth, event(type="rai.release.approved")).status() == 403
    assert post(gw, auth, event(source="/apps/other")).status() == 403
    ev = event()
    ev.pop("systemid")
    assert post(gw, auth, ev).status() == 403


def test_good_events_are_completed_stamped_and_published(setup):
    reg, gw, backend, auth = setup
    sample = event(authid="someone-else", authtype="user")
    data_ok = reg.bundle()["types"].get("rai.inference.served")
    assert data_ok, "the starter catalog has rai.inference.served"
    r = post(gw, auth, sample, mode=STRUCTURED)
    assert r.status() == 202, r.rejected
    ev = published(backend)[0]
    assert ev["authid"] == "producer:credit-api" and ev["authtype"] == "api_key"
    assert ev["dataschema"].startswith("rai:schema:rai.inference.served:") and ev["id"]


def test_a_batch_is_judged_event_by_event(setup):
    _, gw, backend, auth = setup
    r = post(gw, auth, event(), event(systemid=SYS_B), event(data={"nope": 1}))
    assert r.status() == 202 and len(r.accepted) == 1
    assert sorted(x["status"] for x in r.rejected) == [400, 403]
    assert len(published(backend)) == 1


def test_unknown_or_retired_types_are_refused(setup):
    reg, gw, _, auth = setup
    reg.create_producer(ANA, "acme", sources=["*"], types=["*"], systems=["*"])
    assert post(gw, auth, event(type="rai.inference.nothing")).status() in (400, 403)
    reg.create_type(ANA, "acme.loan.decided", stage="inference", evidenceclass="inference_sample")
    reg.decide(ANA, "acme.loan.decided", "1.0.0")
    reg.set_status(ANA, "acme.loan.decided", "deprecated")
    reg.set_status(ANA, "acme.loan.decided", "retired")
    _, tok = reg.create_producer(ANA, "any", sources=["*"], types=["*"], systems=["*"])
    r = post(gw, "Bearer " + tok, event(type="acme.loan.decided", data={}))
    assert r.status() == 400 and "unknown or retired" in r.rejected[0]["problems"][0]


def test_bad_tokens_and_revoked_tokens(setup):
    reg, gw, _, auth = setup
    for bad in (None, "", "Basic abc", "Bearer nope"):
        with pytest.raises(GatewayError) as e:
            post(gw, bad, event())
        assert e.value.status == 401
    reg.revoke_producer(ANA, "credit-api")
    with pytest.raises(GatewayError):
        post(gw, auth, event())


def test_binary_mode():
    body = json.dumps({"x": 1}).encode()
    evs = read_events(body, "application/json", {"ce-specversion": "1.0", "ce-type": "t.x", "ce-source": "/s",
                                                 "ce-id": "1", "ce-systemid": SYS_A})
    assert evs == [{"specversion": "1.0", "type": "t.x", "source": "/s", "id": "1", "systemid": SYS_A,
                    "datacontenttype": "application/json", "data": {"x": 1}}]


def test_bus_down_spools_and_later_flushes(setup, tmp_path):
    reg, _, backend, auth = setup
    spool = Spool(tmp_path / "spool")
    gw = Gateway(backend, LocalSource(reg), spool=spool)
    backend.fail = True
    r = post(gw, auth, event())
    assert r.status() == 202 and r.spooled == 1 and spool.files()
    backend.fail = False
    post(gw, auth, event())
    assert len(published(backend)) == 2 and not spool.files()


def test_bus_down_without_a_spool_is_503(setup):
    _, gw, backend, auth = setup
    backend.fail = True
    with pytest.raises(GatewayError) as e:
        post(gw, auth, event())
    assert e.value.status == 503


def test_counts_reach_the_catalog(setup):
    reg, gw, _, auth = setup
    post(gw, auth, event(), event(systemid=SYS_B))
    t = reg.get_type("rai.inference.served")
    assert t["last_7_days"] == {"accepted": 1, "rejected": 1}


def test_remote_source_uses_etags_and_keeps_the_last_copy(setup):
    import io
    import urllib.error

    reg, _, _, auth = setup
    calls = []

    class Resp(io.BytesIO):
        def __init__(self, body, etag):
            super().__init__(json.dumps(body).encode())
            self.headers = {"ETag": etag}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    state = {"down": False}

    def opener(req, timeout=None):
        calls.append(dict(req.header_items()))
        if state["down"]:
            raise urllib.error.URLError("down")
        path = req.full_url.split("example", 1)[1]
        body = reg.bundle() if path.endswith("event-schemas/bundle") else reg.producers_bundle()
        if req.get_header("If-none-match") == f'"{body["version"]}"':
            raise urllib.error.HTTPError(req.full_url, 304, "not modified", {}, None)
        return Resp(body, f'"{body["version"]}"')

    src = RemoteSource("https://registry.example", "svc", ttl=0, opener=opener)
    gw = Gateway(MemoryBackend(), src)
    assert post(gw, auth, event()).status() == 202
    assert post(gw, auth, event()).status() == 202
    assert any("If-none-match" in c for c in calls)
    state["down"] = True
    assert post(gw, auth, event()).status() == 202            # the last copy still works
