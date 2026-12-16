"""The integrations: MLflow, Airflow, OPA, LangGraph, FastAPI and the section-to-evidence links (build phase 9).

The adapters take the tools' own objects duck-typed, so these tests use small stand-ins and need none of the tools;
the OPA route and the middleware need FastAPI and httpx, and skip without them."""
import gzip
import json

import pytest

from conftest import SYS
from rai_events import RaiEvents, check
from rai_events.backends.memory import MemoryBackend
from rai_events.blocks import DatasetRef, GroupMetric
from rai_events.controls import starter_rules
from rai_events.handover import Handover
from rai_events.integrations.airflow import AirflowEvents
from rai_events.integrations.langgraph import RaiCallbackHandler
from rai_events.integrations.mlflow import MlflowEvents, metrics_of
from rai_events.integrations.opa import decision_data, decision_event_attrs, emit_decisions, read_log_body
from rai_events.journey import _request
from rai_events.links import SECTION_EVIDENCE, linked_evidence, missing_links, rule_sections, sections_for_type
from rai_events.envelope import store


class Obj(dict):
    __getattr__ = dict.get


@pytest.fixture
def rai(tmp_path):
    r = RaiEvents(MemoryBackend(), source="/tests/integrations", env="test", systemid=SYS, strict=True,
                  flush_interval=0.01, spool_dir=tmp_path / "spool")
    yield r
    r.close()


def sent(rai):
    assert rai.flush(5)
    events = sorted(rai.backend.events, key=lambda e: e["id"])
    for e in events:
        assert check(e) == [], (e["type"], check(e))
    return events


RUN = Obj(info=Obj(run_id="r-1", start_time=1_765_000_000_000, end_time=1_765_000_060_000),
          data=Obj(params={"depth": "6"}, metrics={"auc": 0.83, "loss": 0.2},
                   tags={"mlflow.source.git.repoURL": "https://git.example.org/x", "mlflow.source.git.commit": "abc1234",
                         "mlflow.source.name": "train.py"}))


def test_mlflow_runs_become_training_registry_and_evaluation_events(rai):
    ml = MlflowEvents(rai)
    ml.training_started(RUN, datasets=[DatasetRef("train")])
    model = ml.training_completed(RUN, model_name="credit-gbm")
    assert model.registry_uri == "mlflow://runs/r-1/model"
    registered = ml.model_registered(RUN, Obj(name="credit-gbm", version="3"))
    assert registered.registry_uri == "mlflow://models/credit-gbm/3"
    passed = ml.evaluation_completed(RUN, registered, datasets=[DatasetRef("holdout")],
                                     thresholds={"auc": (0.8, "higher"), "loss": (0.1, "lower")},
                                     fairness=[GroupMetric("DPD", "age", 0.03, threshold=0.05, passed=True)],
                                     names={"auc": "AUC"})
    assert passed is False                       # the loss misses its threshold
    evaluation = [e for e in sent(rai) if e["type"] == "rai.evaluation.completed"][0]["data"]
    assert [(m["name"], m["passed"]) for m in evaluation["metrics"]] == [("AUC", True), ("loss", False)]
    assert [m.name for m in metrics_of(RUN)] == ["auc", "loss"]


def test_airflow_tasks_are_steps_of_one_dag_run(rai):
    af = AirflowEvents(rai)
    ti = Obj(dag_id="features", task_id="validate", run_id="manual__1", try_number=1, duration=3.5)
    af.on_start({"ti": ti})
    af.on_success({"ti": ti})
    af.on_failure({"task_instance": Obj(ti, task_id="publish"), "exception": TimeoutError("late")})
    started, completed, failed = sorted(sent(rai), key=lambda e: ["rai.step.started", "rai.step.completed",
                                                                  "rai.step.failed"].index(e["type"]))
    assert started["data"]["step_id"] == completed["data"]["step_id"] != failed["data"]["step_id"]
    assert started["correlationid"] == failed["correlationid"]
    assert failed["data"]["reason"] == "TimeoutError"


def test_opa_decision_log_entries_become_policy_events(rai):
    entry = {"decision_id": "d-1", "path": "rai/tools/allow", "bundles": {"rai": {"revision": "r9"}},
             "input": {"system_id": SYS, "secret": "never on the bus"}, "timestamp": "2026-12-16T09:00:00.123456789Z",
             "result": {"allow": False, "reasons": ["needs approval"]}}
    data = decision_data(entry)
    assert (data["package"], data["result"], data["bundle_revision"]) == ("rai.tools", "deny", "r9")
    assert "never on the bus" not in json.dumps(data)
    assert decision_event_attrs(entry, data)["evidenceclass"] == "governance"
    assert decision_data({"path": "x/allow", "result": True})["result"] == "allow"
    emit_decisions(rai, [entry])
    (event,) = sent(rai)
    assert event["time"] == "2026-12-16T09:00:00.123456Z" and event["evidenceclass"] == "governance"
    emit_decisions(rai, [dict(entry, decision_id="d-2", timestamp="2026-12-16T09:00:01.5Z")])
    (later,) = [e for e in sent(rai) if e["data"]["decision_id"] == "d-2"]
    assert later["time"] == "2026-12-16T09:00:01.500000Z"   # any RFC 3339 fraction, on every Python
    assert read_log_body(gzip.compress(b'[{"a": 1}]')) == [{"a": 1}]
    with pytest.raises(ValueError):
        read_log_body(b'"no"')


def test_opa_route_needs_its_token(rai):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from rai_events.integrations.opa import add_routes
    app = FastAPI()
    add_routes(app, rai, token="t0k")
    client = TestClient(app)
    body = gzip.compress(json.dumps([{"path": "credit/allow", "input": {"system_id": SYS}, "result": True}]).encode())
    assert client.post("/opa/logs", content=body).status_code == 401
    assert client.post("/opa/logs", content=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    r = client.post("/opa/logs", content=body, headers={"Authorization": "Bearer t0k"})
    assert r.status_code == 200 and r.json() == {"accepted": 1}
    assert client.post("/opa/logs", content=b"{", headers={"Authorization": "Bearer t0k"}).status_code == 400
    assert [e["data"]["package"] for e in sent(rai)] == ["credit"]


def test_langgraph_tool_calls_record_approval_and_the_request(rai):
    agent = RaiCallbackHandler(rai, agent="support", writes=["refund"], irreversible=["refund"],
                               approvals={"r-ok": "billing-lead"})
    token = _request.set("conv-1")
    try:
        for run_id, tool in (("r-read", "lookup"), ("r-ok", "refund"), ("r-no", "refund")):
            agent.on_tool_start({"name": tool}, "{}", run_id=run_id)
            agent.on_tool_end("ok", run_id=run_id)
        agent.on_tool_start({"name": "lookup"}, "{}", run_id="r-err")
        agent.on_tool_error(RuntimeError("down"), run_id="r-err")
    finally:
        _request.reset(token)
    agent.guardrail(guard="input", rule="pii", category="personal data", action="redacted", request_id="conv-1")
    agent.human_review(request_id="conv-1", reviewer="billing-lead", decision="changed", seconds_spent=30)
    events = sent(rai)
    tools = {(e["data"]["tool"], e["data"]["outcome"]): e for e in events if e["type"] == "rai.tool.invoked"}
    assert set(tools) == {("lookup", "ok"), ("refund", "ok"), ("refund", "blocked"), ("lookup", "error")}
    assert tools[("refund", "ok")]["data"]["approved_by"] == "billing-lead"
    assert tools[("refund", "blocked")]["evidenceclass"] == "governance"
    assert tools[("lookup", "ok")]["evidenceclass"] == "operational"
    assert {e["data"]["request_id"] for e in tools.values()} == {"conv-1"}
    assert {"rai.guardrail.triggered", "rai.human.reviewed"} <= {e["type"] for e in events}


def test_fastapi_middleware_sets_the_request_id_and_counts_errors(rai):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from rai_events.integrations.fastapi import RaiEventsMiddleware
    app = FastAPI()
    seen = []

    @app.get("/ok")
    async def ok():
        seen.append(_request.get())
        return {"ok": True}

    @app.get("/boom")
    async def boom():
        raise KeyError("x")

    mw: list = []

    class Kept(RaiEventsMiddleware):
        def __init__(self, app, **kw):
            super().__init__(app, **kw)
            mw.append(self)

    app.add_middleware(Kept, rai=rai, errors={"KeyError": "11111111-2222-4333-8444-555555555555"})
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/ok", headers={"X-Request-ID": "req-7"}).headers["x-request-id"] == "req-7"
    assert seen == ["req-7"]
    fresh = client.get("/ok").headers["x-request-id"]
    assert fresh and fresh != "req-7"
    for _ in range(3):
        assert client.get("/boom").status_code == 500
    assert mw[0].flush() == 1
    assert mw[0].flush() == 0                    # counted once
    (error,) = [e for e in sent(rai) if e["type"] == "rai.error.occurred"]
    assert error["data"]["count"] == 3 and error["data"]["error"] == "KeyError"
    assert error["data"]["error_id"] == "11111111-2222-4333-8444-555555555555"
    assert error["data"]["code"] == {"path": "/boom"}


def test_every_section_of_the_design_has_evidence_types_that_exist():
    sections = [s.id for s in Handover.SECTIONS]
    assert list(SECTION_EVIDENCE) == sections
    known = set(store().types())
    for section, entries in SECTION_EVIDENCE.items():
        assert entries, section
        for e in entries:
            t = e if isinstance(e, str) else e[0]
            assert t in known, (section, t)
    assert "data_governance" not in sections_for_type("rai.data_quality.checked")
    assert "data" in sections_for_type("rai.data_quality.checked")


def test_linked_evidence_files_events_under_the_sections_they_back():
    pytest.importorskip("yaml")              # the starter rules are YAML
    events = [
        {"id": "e1", "type": "rai.killswitch.tested", "systemid": SYS, "data": {"result": "passed"}},
        {"id": "e2", "type": "rai.handover.signed_off", "systemid": SYS, "data": {"gate": "G1"}},
        {"id": "e3", "type": "rai.handover.release_declared", "systemid": SYS, "data": {}},
        {"id": "e4", "type": "rai.control.evaluated", "systemid": SYS, "data": {"control_id": "CTRL-FAIR-001"}},
        {"id": "e5", "type": "rai.killswitch.tested", "systemid": "other", "data": {}},
    ]
    links = linked_evidence(events, SYS, starter_rules())
    assert links["release"] == ["e1"] and links["decommission"] == ["e1"]
    assert links["g1_signoff"] == ["e2"] and "g2_signoff" not in links
    assert "e3" not in sum(links.values(), [])          # a declaration is not evidence
    assert links["controls"] == ["e4"] and links["evaluation"] == ["e4"]
    rule = next(r for r in starter_rules() if r.id == "CTRL-FAIR-001")
    assert rule_sections(rule) == {"evaluation"}
    missing = missing_links(links, form="genai")
    assert "release" not in missing and "tools" in missing and "data" not in missing
