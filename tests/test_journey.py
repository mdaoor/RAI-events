"""Decorators, steps, observe and guard (architecture.md 6.3, 6.4)."""
import asyncio
import warnings

import pytest

from conftest import SYS
from rai_events import EventError, RaiEvents, RaiEventsClient, RaiEventsWarning
from rai_events.backends.memory import MemoryBackend
from rai_events.blocks import DatasetRef, EvidenceRef, GroupMetric, Metric, ModelRef
from rai_events.journey import code_ref, from_return, sha256_of


@pytest.fixture
def rai(tmp_path):
    r = RaiEvents(MemoryBackend(), source="/tests/journey", env="test", systemid=SYS, flush_interval=0.01,
                  spool_dir=tmp_path / "spool", owner="ds-team")
    yield r
    r.close()


def sent(rai):
    assert rai.flush(5)
    return rai.backend.events


def types(rai):
    return [e["type"] for e in sorted(sent(rai), key=lambda e: e["id"])]


def test_experiment_emits_its_pair_with_one_id_and_one_trace(rai):
    @rai.experiment("thresholds", objective="find a rule", datasets=[DatasetRef("customers")])
    def explore():
        rai.current().result(outcome="promoted", candidate=ModelRef("rule", "1.0"), metrics={"acc": 0.8})
        return 42

    assert explore() == 42
    started, completed = sorted(sent(rai), key=lambda e: e["id"])
    assert (started["type"], completed["type"]) == ("rai.experiment.started", "rai.experiment.completed")
    assert started["data"]["experiment_id"] == completed["data"]["experiment_id"]
    assert started["data"]["owner"] == "ds-team" and started["data"]["objective"] == "find a rule"
    assert completed["data"]["metrics"] == [{"name": "acc", "value": 0.8}]
    assert completed["data"]["candidate"] == {"name": "rule", "version": "1.0"}
    assert completed["data"]["duration_s"] >= 0
    assert started["traceparent"].split("-")[1] == completed["traceparent"].split("-")[1]
    assert started["correlationid"] == completed["correlationid"]


def test_an_experiment_that_says_nothing_is_dropped_not_promoted(rai):
    @rai.experiment("quiet")
    def explore():
        return ModelRef("rule", "0.1")

    explore()
    completed = [e for e in sent(rai) if e["type"] == "rai.experiment.completed"][0]
    assert completed["data"]["outcome"] == "dropped"
    assert completed["data"]["candidate"] == {"name": "rule", "version": "0.1"}


def test_a_failure_is_recorded_and_raised_unchanged(rai):
    class Boom(Exception):
        pass

    @rai.training("model-a")
    def train(rows, lr=0.1):
        raise Boom("out of memory")

    with pytest.raises(Boom, match="out of memory"):
        train([1, 2, 3], lr=0.3)
    failed = [e for e in sent(rai) if e["type"] == "rai.training.failed"][0]
    assert failed["data"]["reason"] == "Boom: out of memory"
    assert "rows" not in str(failed["data"])


def test_training_hashes_plain_arguments_and_never_sends_data(rai):
    @rai.training("model-a")
    def train(rows, lr=0.1, depth=3):
        return ModelRef("model-a", "2"), {"auc": 0.9}

    train([{"secret": "row"}], lr=0.2)
    train([{"other": "row"}], lr=0.2)
    train([{"secret": "row"}], lr=0.3)
    started = [e for e in sorted(sent(rai), key=lambda e: e["id"]) if e["type"] == "rai.training.started"]
    hashes = [e["data"]["params_sha256"] for e in started]
    assert hashes[0] == hashes[1] != hashes[2]
    assert all("secret" not in str(e) for e in sent(rai))
    assert started[0]["data"]["code"]["path"].endswith("test_journey.py")
    completed = [e for e in sent(rai) if e["type"] == "rai.training.completed"][0]
    assert completed["data"]["model"] == {"name": "model-a", "version": "2"}
    assert completed["data"]["metrics"] == [{"name": "auc", "value": 0.9}]


def test_evaluation_passed_follows_the_metrics_verdicts(rai, tmp_path):
    report = tmp_path / "report.json"
    report.write_text("{}")

    @rai.evaluation("model-a:2", slices=["region"], report=rai.evidence(report))
    def evaluate(ok):
        return [Metric("auc", 0.81, threshold=0.8, passed=True), GroupMetric("gap", "region", 0.2, passed=ok)]

    evaluate(True)
    evaluate(False)
    done = [e["data"] for e in sorted(sent(rai), key=lambda e: e["id"]) if e["type"] == "rai.evaluation.completed"]
    assert [d["passed"] for d in done] == [True, False]
    assert done[0]["target"] == {"name": "model-a", "version": "2"}
    assert done[0]["independence"] == "self"
    assert done[0]["report"]["sha256"] == sha256_of(report)


def test_a_typed_event_that_lacks_fields_warns_and_keeps_the_step(rai):
    with pytest.warns(RaiEventsWarning, match="rai.redteam.completed not sent; it needs findings_by_severity"):
        with rai.step("redteam", suite="owasp") as s:
            s.result(open_high=0)
    assert types(rai) == ["rai.step.started", "rai.step.completed"]
    assert s.held == ["rai.redteam.completed"]
    completed = [e for e in sent(rai) if e["type"] == "rai.step.completed"][0]
    assert completed["data"]["name"] == "redteam" and completed["data"]["result"] == {"open_high": 0}


def test_strict_mode_raises_instead(tmp_path):
    rai = RaiEvents(MemoryBackend(), source="/tests/journey", env="test", systemid=SYS, strict=True,
                    spool_dir=tmp_path / "s")
    try:
        with pytest.raises(EventError):
            with rai.step("redteam", suite="owasp"):
                pass
    finally:
        rai.close()


def test_a_full_typed_step_and_nesting(rai, tmp_path):
    with rai.step("pipeline") as outer:
        with rai.step("redteam", suite="owasp", target="assistant:2") as inner:
            inner.result(findings_by_severity={"high": 0}, open_high=0,
                         report=EvidenceRef(uri="s3://r/redteam.html", sha256="a" * 64))
    events = {e["type"]: e for e in sent(rai)}
    red = events["rai.redteam.completed"]
    assert red["data"]["target"] == {"name": "assistant", "version": "2"}
    assert red["correlationid"] == outer.id
    assert red["causationid"] == outer.events[0]
    assert red["traceparent"].split("-")[1] == outer.trace_id
    assert inner.sent == ["rai.step.started", "rai.redteam.completed"]


def test_dataset_registration_is_one_fact_per_content(rai):
    @rai.dataset("customers", role="training", licence="internal", contract="customers:1.0")
    def load(seed):
        return [{"a": seed}, {"a": seed + 1}]

    load(1)
    load(1)
    load(2)
    events = [e for e in sent(rai) if e["type"] == "rai.dataset.registered"]
    assert len({e["id"] for e in events}) == 2
    data = events[0]["data"]
    assert data["dataset"]["rows"] == 2 and data["dataset"]["contract"] == {"name": "customers", "version": "1.0"}
    assert len(data["sha256"]) == 64 and "'a'" not in str(events)


def test_inference_samples_summarises_and_links_tools(rai):
    @rai.tool("refund", writes=True)
    def refund(order_id, amount):
        return True

    @rai.inference("model-a:2", sample_rate=1.0, ai_disclosed=True, summary_every="1h")
    def predict(x, request_id=None):
        if x < 0:
            raise ValueError("bad input")
        refund(order_id="o-1", amount=99)
        return 0.73

    assert predict(1, request_id="req-9") == 0.73
    with pytest.raises(ValueError):
        predict(-1)
    rai.summarize()
    events = sent(rai)
    served = [e for e in events if e["type"] == "rai.inference.served"]
    assert [s["data"]["outcome"] for s in served] == ["0.7-0.8", "error"]
    assert served[0]["evidenceclass"] == "inference_sample" and served[0]["data"]["ai_disclosed"] is True
    tool = [e for e in events if e["type"] == "rai.tool.invoked"][0]
    assert tool["data"]["request_id"] == "req-9" and tool["evidenceclass"] == "governance"
    assert "o-1" not in str(tool) and "99" not in str(tool["data"])
    summary = [e for e in events if e["type"] == "rai.inference.window_summary"][0]["data"]
    assert summary["requests"] == 2 and summary["errors"] == 1
    assert summary["outcome_distribution"] == {"0.7-0.8": 1, "error": 1}


def test_inference_sample_rate_follows_the_risk_tier(tmp_path):
    low = RaiEvents(MemoryBackend(), source="/t/a", systemid=SYS, spool_dir=tmp_path / "a")
    high = RaiEvents.from_env({"RAI_EVENTS_RISK_TIER": "high", "RAI_EVENTS_BACKEND": "memory",
                               "RAI_EVENTS_SPOOL_DIR": str(tmp_path / "b")}, source="/t/b")
    try:
        assert not low._high_risk() and high._high_risk()

        @high.inference("model-a:2", sample_rate=0.0)
        def never(x):
            return "yes"

        for _ in range(50):
            never(1)
        high.summarize()
        assert high.flush(5)
        assert [e["type"] for e in high.backend.events] == ["rai.inference.window_summary"]
    finally:
        low.close()
        high.close()


def test_read_tools_are_operational(rai):
    @rai.tool()
    def lookup(customer_id):
        return {"plan": "gold"}

    lookup("c-1")
    tool = [e for e in sent(rai) if e["type"] == "rai.tool.invoked"][0]
    assert tool["evidenceclass"] == "operational" and tool["data"]["mode"] == "read"
    assert tool["data"]["tool"] == "lookup" and "gold" not in str(tool)


def test_observe_points_at_the_step_that_just_finished(rai):
    @rai.guard("CTL-AUC-MIN", metric="auc")
    @rai.evaluation("model-a:2", report=EvidenceRef(uri="s3://r/e.json", sha256="b" * 64))
    def evaluate():
        return [Metric("auc", 0.82, passed=True)]

    evaluate()
    events = sent(rai)
    completed = [e for e in events if e["type"] == "rai.evaluation.completed"][0]
    observed = [e for e in events if e["type"] == "rai.control.observed"][0]
    assert observed["data"]["value"] == 0.82 and observed["data"]["system_id"] == SYS
    assert observed["data"]["evidence"] == [{"evidence_id": completed["id"]}]
    assert observed["data"]["metric"] == "auc"
    assert rai.observed[0]["control_id"] == "CTL-AUC-MIN"


def test_guard_without_the_metric_warns_and_returns_unchanged(rai):
    @rai.guard("CTL-AUC-MIN", metric="auc")
    def evaluate():
        return {"accuracy": 0.9}

    with pytest.warns(RaiEventsWarning, match="no metric 'auc'"):
        assert evaluate() == {"accuracy": 0.9}
    assert [e for e in sent(rai) if e["type"] == "rai.control.observed"] == []


def test_async_functions_keep_their_nature(rai):
    @rai.evaluation("model-a:2", report=EvidenceRef(evidence_id="ev-1"))
    async def evaluate():
        await asyncio.sleep(0)
        return {"auc": 0.8, "passed": True}

    @rai.inference("model-a:2", sample_rate=1.0)
    async def predict(x):
        return "yes"

    assert asyncio.iscoroutinefunction(evaluate) and asyncio.iscoroutinefunction(predict)
    assert asyncio.run(evaluate()) == {"auc": 0.8, "passed": True}
    assert asyncio.run(predict(1)) == "yes"
    assert {"rai.evaluation.completed", "rai.inference.served"} <= set(types(rai))


def test_inference_without_a_model_warns_once_and_still_summarises(rai):
    with pytest.warns(RaiEventsWarning, match="names no model or config"):
        @rai.inference(sample_rate=1.0)
        def predict(x):
            return "yes"
    predict(1)
    rai.summarize()
    assert types(rai) == ["rai.inference.window_summary"]


def test_warnings_are_given_once(rai):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for _ in range(3):
            with rai.step("redteam"):
                pass
    assert len([w for w in caught if issubclass(w.category, RaiEventsWarning)]) == 1


def test_from_return_reads_common_shapes():
    m = ModelRef("m", "1")
    assert from_return((m, {"auc": 0.8}), "training") == {"model": m, "metrics": [Metric("auc", 0.8)]}
    assert from_return({"passed": True, "rows": 3}, "evaluation", {"rows"}) == {"passed": True, "rows": 3}
    assert from_return(object(), "training") == {}
    assert from_return(m, "experiment") == {"candidate": m}


def test_sha256_of_never_keeps_the_value(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"abc")
    assert sha256_of(b"abc") == sha256_of(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_of({"b": 1, "a": 2}) == sha256_of({"a": 2, "b": 1})
    assert sha256_of(object()) is None


def test_code_ref_strips_credentials_and_reads_ci(monkeypatch, tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", "https://user:tok@git.example/x.git"],
                   check=True)
    for k in ("GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_RUN_ID", "JPY_SESSION_NAME", "RAI_EVENTS_NOTEBOOK"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "train.py").write_text("")
    ref = code_ref(tmp_path / "train.py")
    assert ref.repo == "https://git.example/x.git" and ref.path == "train.py"
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/models")
    monkeypatch.setenv("GITHUB_SHA", "c" * 40)
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    ref = code_ref(tmp_path / "train.py")
    assert ref.repo == "https://github.com/acme/models" and ref.commit == "c" * 40
    assert ref.ci_run_url == "https://github.com/acme/models/actions/runs/7"


def test_http_client_takes_system_id(tmp_path):
    rai = RaiEventsClient("http://127.0.0.1:9/v1/events", "tok", source="/t/http", system_id="SYS-H",
                          spool_dir=tmp_path / "s")
    try:
        assert rai.defaults["systemid"] == "SYS-H" and rai.backend.name == "http"
    finally:
        rai.close(0.1)
