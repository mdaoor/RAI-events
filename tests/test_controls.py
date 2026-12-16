"""Control rules and the evaluator (phase 7). The done-when of the phase is test_fairness_gap_fails_and_blocks_g2."""
import datetime as dt
import json

import pytest

from rai_events import make_event
from rai_events.backends.memory import MemoryBackend
from rai_events.cli import main as cli
from rai_events.controls import (ControlEvaluator, ControlRule, Evaluator, MemoryFacts, RuleSet, SqliteFacts,
                                 StaticContext, load_rules, starter_rules)
from rai_events.controls.context import ServerContext
from rai_events.controls.rules import RuleError
from rai_events.controls.sources import SourceError, number, parse_duration, parse_source
from rai_events.envelope import check

from conftest import SYS

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone.utc)
REPORT = {"uri": "s3://evidence/eval/report.html", "sha256": "a" * 64}

HANDOVER = {"evaluation": {
    "fairness": [{"metric": "Demographic parity difference", "group": "sex", "threshold": "<= 0.10", "result": ""},
                 {"metric": "Demographic parity difference", "group": "age band", "threshold": "10%", "result": ""}],
    "metrics": [{"metric": "AUC", "threshold": "0.80", "result": "", "dataset": "holdout"}]}}
HIGH_ML = {"form": "ml", "risk_tier": "high", "lifecycle_stage": "evaluation", "personal_data": True,
           "handover": HANDOVER}


def at(days_ago: float = 0) -> str:
    return (NOW - dt.timedelta(days=days_ago)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def evaluation(sex_gap: float = 0.04, age_gap: float = 0.06, auc: float = 0.83, days_ago: float = 1,
               report: dict | None = REPORT, system: str = SYS, eid: str | None = None) -> dict:
    data = {"eval_id": "ev-1", "target": {"name": "credit-gbm", "version": "3.5.0"}, "datasets": [{"name": "holdout"}],
            "metrics": [{"name": "auc", "value": auc, "direction": "higher"}],
            "fairness": [{"name": "demographic_parity_difference", "group": "Sex", "value": sex_gap},
                         {"name": "demographic_parity_difference", "group": "age-band", "value": age_gap}],
            "passed": True, "independence": {"evaluator": "validation team"}, "report": report or REPORT}
    e = make_event("rai.evaluation.completed", data, source="/tests/controls", env="test", systemid=system,
                   time=at(days_ago), **({"id": eid} if eid else {}))
    assert check(e) == [], check(e)
    if report is None:
        e["data"].pop("report")             # an event as an older producer sent it, without the report file
    return e


def drill(days_ago: float = 10, result: str = "stopped") -> dict:
    return make_event("rai.killswitch.tested", {"environment": "prod", "result": result, "time_to_stop_s": 4.2,
                                                "witnesses": ["ops"]},
                      source="/tests/controls", env="test", systemid=SYS, time=at(days_ago))


def handover_check(gate: str = "G2", passed: bool = True) -> dict:
    return make_event("rai.handover.validated", {"system_id": SYS, "gate": gate, "passed": passed, "missing": [],
                                                 "problems": [], "tool_version": "3.11.0", "ci_run_url": "https://ci/1"},
                      source="/tests/controls", env="test", systemid=SYS, time=at(2))


def run(events, ctx=None, rules=None, now=NOW, only=None):
    facts = MemoryFacts()
    for e in events:
        facts.add(e)
    ev = Evaluator(rules or starter_rules(), facts)
    return {v.control_id: v for v in ev.evaluate(SYS, HIGH_ML if ctx is None else ctx, now, only=only)}


# ---------------------------------------------------------------------------------------------- sources and rules
def test_source_forms():
    s = parse_source("handover:evaluation.fairness[*].threshold")
    assert (s.kind, s.path) == ("handover", ["evaluation", "fairness", "*", "threshold"])
    s = parse_source("event:rai.evaluation.completed.data.fairness[*].value")
    assert (s.kind, s.ref, s.path) == ("event", "rai.evaluation.completed", ["fairness", "*", "value"])
    s = parse_source({"aggregate": "max", "of": "event:rai.inference.window_summary.data.latency_p95_ms", "over": "P30D"})
    assert (s.aggregate, s.window) == ("max", dt.timedelta(days=30))
    assert s.describe() == "max event:rai.inference.window_summary.data.latency_p95_ms over 30d"
    s = parse_source("exists event:rai.killswitch.tested within 180d")
    assert (s.aggregate, s.window.days) == ("exists", 180)
    assert parse_source("control:CTRL-AUC-MIN").ref == "rai.control.observed"
    assert parse_source(0.8).value == 0.8
    with pytest.raises(SourceError):
        parse_source("event:Evaluation done")
    with pytest.raises(SourceError):
        parse_duration("ninety days")


@pytest.mark.parametrize("text,value", [("0.10", 0.1), ("<= 0.1", 0.1), ("10%", 0.1), ("max gap 0.05", 0.05),
                                        ("3", 3), ("n/a", "n/a"), (True, True), (0.2, 0.2)])
def test_number(text, value):
    assert number(text) == value


def test_rule_problems_are_listed_together():
    with pytest.raises(RuleError) as err:
        ControlRule.from_dict({"id": "X", "kind": "magic", "expected": "handover:", "on_fail": {"block_gate": "G9"}})
    text = str(err.value)
    assert "kind must be one of" in text and "block_gate" in text and "expected" in text


def test_starter_rules_load_and_bundle_round_trips():
    rules = starter_rules()
    assert rules.version.startswith("local:")
    assert {r.id for r in rules} >= {"CTRL-FAIR-001", "CTRL-PERF-001", "CTRL-HO-G2", "CTRL-KILL-001"}
    again = load_rules(rules.bundle())
    assert again.version == rules.version and [r.id for r in again] == [r.id for r in rules]
    assert {r.id for r in rules.by_type("rai.evaluation.completed")} == {"CTRL-FAIR-001", "CTRL-PERF-001"}


# ---------------------------------------------------------------------------------------------- verdicts
def test_fairness_gap_fails_and_blocks_g2():
    """Phase 7 is done when a fairness gap over the declared limit fails the control and blocks G2."""
    v = run([evaluation(sex_gap=0.12)])["CTRL-FAIR-001"]
    assert v.verdict == "fail"
    assert v.block_gate == "G2" and v.severity == "high" and v.open_risk
    failing = [r for r in v.rows if r["verdict"] == "fail"]
    assert len(failing) == 1 and failing[0]["expected"] == 0.1 and failing[0]["observed"] == 0.12
    assert "0.12" in v.reason
    assert v.evidence and v.evidence[0]["type"] == "rai.evaluation.completed"
    event = make_event("rai.control.evaluated", v.data(), source="/tests", env="test", systemid=SYS)
    assert check(event) == []


def test_fairness_within_limits_passes():
    verdicts = run([evaluation(), drill(), handover_check()])
    assert verdicts["CTRL-FAIR-001"].verdict == "pass"
    assert verdicts["CTRL-PERF-001"].verdict == "pass"
    assert verdicts["CTRL-KILL-001"].verdict == "pass"
    assert verdicts["CTRL-HO-G2"].verdict == "pass"
    assert verdicts["CTRL-REDTEAM-001"].verdict == "not_applicable"


def test_no_evidence_is_missing_not_pass():
    verdicts = run([])
    assert verdicts["CTRL-FAIR-001"].verdict == "missing"
    assert verdicts["CTRL-HO-G2"].verdict == "missing"
    assert verdicts["CTRL-KILL-001"].verdict == "fail"          # "exists ... within 180d" is false


def test_a_limit_that_is_not_a_number_is_missing():
    ctx = json.loads(json.dumps(HIGH_ML))
    for row in ctx["handover"]["evaluation"]["fairness"]:
        row["threshold"] = "agreed with legal"
    assert run([evaluation()], ctx)["CTRL-FAIR-001"].verdict == "missing"


def test_unmatched_group_is_missing():
    ctx = json.loads(json.dumps(HIGH_ML))
    ctx["handover"]["evaluation"]["fairness"].append(
        {"metric": "Demographic parity difference", "group": "region", "threshold": "0.1", "result": ""})
    v = run([evaluation()], ctx)["CTRL-FAIR-001"]
    assert v.verdict == "missing" and "region" in v.reason


def test_old_evidence_is_stale():
    assert run([evaluation(days_ago=120)])["CTRL-FAIR-001"].verdict == "stale"


def test_old_drill_fails_the_kill_switch_control():
    assert run([drill(days_ago=200)])["CTRL-KILL-001"].verdict == "fail"
    assert run([drill(result="did not stop")])["CTRL-KILL-001"].verdict == "fail"


def test_handover_check_for_another_gate_does_not_count():
    assert run([handover_check(gate="G1")])["CTRL-HO-G2"].verdict == "missing"
    assert run([handover_check(passed=False)])["CTRL-HO-G2"].verdict == "fail"


def test_report_file_is_required():
    assert run([evaluation(report=None)])["CTRL-FAIR-001"].verdict == "missing"


def test_rules_that_do_not_apply():
    ctx = dict(HIGH_ML, form="rules")
    assert run([evaluation()], ctx)["CTRL-FAIR-001"].verdict == "not_applicable"
    ctx = dict(HIGH_ML, risk_tier="minimal")
    assert run([], ctx)["CTRL-KILL-001"].verdict == "not_applicable"


def test_exception_waives_a_failure_and_keeps_the_underlying_verdict():
    ctx = dict(HIGH_ML, exceptions={"CTRL-FAIR-001": {"id": "EXC-0003", "expires": "2027-01-31"}})
    v = run([evaluation(sex_gap=0.2)], ctx)["CTRL-FAIR-001"]
    assert (v.verdict, v.underlying) == ("waived", "fail")
    assert v.waiver["id"] == "EXC-0003"
    expired = dict(HIGH_ML, exceptions={"CTRL-FAIR-001": {"id": "EXC-0003", "expires": "2026-12-01"}})
    assert run([evaluation(sex_gap=0.2)], expired)["CTRL-FAIR-001"].verdict == "fail"


def test_newest_event_wins():
    old = evaluation(sex_gap=0.3, days_ago=5)
    new = evaluation(sex_gap=0.05, days_ago=1)
    assert run([old, new])["CTRL-FAIR-001"].verdict == "pass"


def test_sensitive_values_are_hashed():
    rules = load_rules({"version": "t1", "rules": [{
        "id": "CTRL-T", "title": "t", "kind": "event", "sensitive": True,
        "refs": {"nist_ai_rmf": ["MEASURE 2.3"]},
        "expected": 0.8, "observed": "event:rai.evaluation.completed.data.metrics[*].value",
        "rule": "observed >= expected"}]})
    v = run([evaluation()], rules=rules)["CTRL-T"]
    assert v.verdict == "pass"
    assert str(v.observed).startswith("sha256:")


def test_window_aggregates():
    rules = load_rules({"version": "t2", "rules": [{
        "id": "CTRL-W", "title": "worst gap in 30 days", "kind": "event", "refs": {"nist_ai_rmf": ["MEASURE 2.11"]},
        "expected": 0.1, "observed": "max over 30d of event:rai.evaluation.completed.data.fairness[*].value",
        "rule": "observed <= expected"}]})
    assert run([evaluation(sex_gap=0.3, days_ago=20), evaluation(days_ago=1)], rules=rules)["CTRL-W"].verdict == "fail"
    assert run([evaluation(sex_gap=0.3, days_ago=40), evaluation(days_ago=1)], rules=rules)["CTRL-W"].verdict == "pass"


def test_fingerprint_changes_only_with_the_verdict_inputs():
    a = run([evaluation(sex_gap=0.12, eid="0b7c3f3e-1c55-4f7e-9a51-6a1d4f0e0001")])["CTRL-FAIR-001"]
    b = run([evaluation(sex_gap=0.12, eid="0b7c3f3e-1c55-4f7e-9a51-6a1d4f0e0001")], now=NOW + dt.timedelta(hours=1))["CTRL-FAIR-001"]
    c = run([evaluation(sex_gap=0.13, eid="0b7c3f3e-1c55-4f7e-9a51-6a1d4f0e0002")])["CTRL-FAIR-001"]
    assert a.fingerprint == b.fingerprint != c.fingerprint


# ---------------------------------------------------------------------------------------------- the service
def test_service_publishes_a_verdict_once_per_change():
    bus = MemoryBackend()
    ctx = StaticContext({SYS: HIGH_ML})
    svc = ControlEvaluator(bus, ctx, rules=starter_rules())
    out = svc.handle_event(evaluation(sex_gap=0.12), now=NOW)
    verdicts = {e["data"]["control_id"]: e["data"]["verdict"] for e in out}
    assert verdicts == {"CTRL-FAIR-001": "fail", "CTRL-PERF-001": "pass"}
    assert all(check(e) == [] for e in out)
    assert ctx.reported == out
    assert svc.handle_event(evaluation(sex_gap=0.12, eid=out[0]["data"]["evidence"][0]["event_id"]), now=NOW) == []
    again = svc.handle_event(evaluation(sex_gap=0.05, days_ago=0.5), now=NOW)     # new evidence: both re-sent
    assert {e["data"]["control_id"]: e["data"]["verdict"] for e in again} == {"CTRL-FAIR-001": "pass",
                                                                              "CTRL-PERF-001": "pass"}
    assert svc.handle_event(out[0], now=NOW) == []                                   # its own output


def test_service_drains_the_bus_and_reevaluates_on_a_rule_change():
    bus = MemoryBackend()
    ctx = StaticContext({SYS: HIGH_ML}, rules=starter_rules())
    svc = ControlEvaluator(bus, ctx)
    bus.publish([evaluation(sex_gap=0.12)])
    stats = svc.drain(idle=0.2)
    assert stats["verdicts"] == 2 and stats["errors"] == 0
    loose = load_rules({"version": "v2", "rules": [dict(r.raw, rule="observed <= 0.2")
                                                          for r in starter_rules() if r.id == "CTRL-FAIR-001"]})
    ctx._rules = loose
    changed = svc.handle_event(make_event("rai.control.rule_changed", {}, source="/server", env="test"), now=NOW)
    assert [(e["data"]["control_id"], e["data"]["verdict"], e["data"]["rule_version"]) for e in changed] == \
        [("CTRL-FAIR-001", "pass", "v2")]


def test_tick_picks_up_a_rule_set_it_missed():
    ctx = StaticContext({SYS: HIGH_ML}, rules=starter_rules())
    svc = ControlEvaluator(None, ctx)
    svc.handle_event(evaluation(sex_gap=0.12), now=NOW)
    ctx._rules = load_rules({"version": "v2", "rules": [dict(r.raw, rule="observed <= 0.2")
                                                       for r in starter_rules() if r.id == "CTRL-FAIR-001"]})
    out = svc.tick(now=NOW)
    assert svc.rules.version == "v2"
    assert [(e["data"]["control_id"], e["data"]["verdict"]) for e in out] == [("CTRL-FAIR-001", "pass")]


def test_sqlite_facts_survive_a_restart(tmp_path):
    path = tmp_path / "state.db"
    svc = ControlEvaluator(None, StaticContext({SYS: HIGH_ML}), rules=starter_rules(), facts=SqliteFacts(path))
    first = svc.handle_event(evaluation(sex_gap=0.12), now=NOW)
    assert first
    svc2 = ControlEvaluator(None, StaticContext({SYS: HIGH_ML}), rules=starter_rules(), facts=SqliteFacts(path))
    assert svc2.facts.systems() == [SYS]
    assert svc2.tick(now=NOW) and all(e["data"]["control_id"] not in {"CTRL-FAIR-001", "CTRL-PERF-001"}
                                      for e in svc2.sent)


class FakeServer:
    """Stands in for urlopen and answers ServerContext's three calls the way the RAI server does."""

    def __init__(self, rules: RuleSet) -> None:
        self.rules, self.posted, self.calls = rules, [], []

    def __call__(self, req, timeout=None):
        import io
        import urllib.error
        path = req.full_url.split("rai.example", 1)[1]
        self.calls.append((req.get_method(), path))
        assert req.get_header("Authorization") == "Bearer tok"
        status, headers, body = 404, {}, {"title": "not found"}
        if path == "/api/v1/control-rules/bundle":
            if req.get_header("If-none-match") == '"v"':
                raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, io.BytesIO(b""))
            status, headers, body = 200, {"ETag": '"v"'}, self.rules.bundle()
        elif path.startswith("/api/v1/systems/"):
            status, body = 200, HIGH_ML
        elif path == "/api/v1/events":
            self.posted.append(json.loads(req.data))
            status, body = 202, {"accepted": 1}
        return _Resp(status, headers, body)


class _Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self._raw = status, headers, json.dumps(body).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_server_context_caches_and_reports():
    server = FakeServer(starter_rules())
    ctx = ServerContext("https://rai.example", "tok", opener=server)
    assert ctx.rules().version == starter_rules().version
    assert ctx.rules().version == starter_rules().version                          # 304 keeps the cached set
    assert ctx.context(SYS)["risk_tier"] == "high"
    ctx.context(SYS)
    assert server.calls.count(("GET", f"/api/v1/systems/{SYS}/control-context")) == 1
    svc = ControlEvaluator(None, ctx)
    svc.handle_event(evaluation(sex_gap=0.12), now=NOW)
    assert {b["data"]["control_id"] for b in server.posted} == {"CTRL-FAIR-001", "CTRL-PERF-001"}


# ---------------------------------------------------------------------------------------------- CLI and SDK
def test_cli_check_and_eval(tmp_path, capsys):
    assert cli(["controls", "check"]) == 0
    assert "CTRL-FAIR-001" in capsys.readouterr().out
    events = tmp_path / "events.ndjson"
    e = evaluation(sex_gap=0.12)
    e["time"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    events.write_text(json.dumps(e) + "\n", encoding="utf-8")
    context = tmp_path / "context.json"
    context.write_text(json.dumps({SYS: HIGH_ML}), encoding="utf-8")
    code = cli(["controls", "eval", "--events", str(events), "--context", str(context), "--json", "--fail-on", "fail"])
    rows = json.loads(capsys.readouterr().out)
    assert code == 1
    assert {r["control_id"]: r["verdict"] for r in rows}["CTRL-FAIR-001"] == "fail"


def test_cli_check_refuses_a_rule_that_reads_nothing(tmp_path, capsys):
    bad = tmp_path / "rules.yaml"
    bad.write_text("rules:\n  - id: X-1\n    title: t\n    kind: event\n    refs: {nist_ai_rmf: [MAP 1.1]}\n"
                   "    expected: 0.1\n    observed: event:rai.evaluation.completed.data.fairness[*].vaule\n",
                   encoding="utf-8")
    assert cli(["controls", "check", "--rules", str(bad)]) != 0
    assert "vaule" in capsys.readouterr().err


def test_sdk_controls_report(tmp_path, monkeypatch):
    from rai_events import RaiEvents
    monkeypatch.delenv("RAI_EVENTS_CONTROLS_URL", raising=False)
    rai = RaiEvents(MemoryBackend(), source="/tests/sdk", env="test", systemid=SYS, spool_dir=tmp_path / "spool")
    rai.emit("rai.evaluation.completed", evaluation(sex_gap=0.12, days_ago=0)["data"])
    report = rai.controls(context=HIGH_ML)
    assert report.get("CTRL-FAIR-001").verdict == "fail"
    assert "CTRL-FAIR-001" in str(report) and "<table" in report._repr_html_()
