"""End-to-end demo 2: a customer support agent on a vendor model (genai form), from intake to production and support.

    python examples/e2e_support_agent.py [workdir]

1. CI (ai-handover): the handover's first version becomes section, row and gate events.
2. RAI server: the system is registered, screened, its expected value recorded, its provider recorded and its
   risks assessed; G1, G2 and G3 are approved. The demo stands in for the server, sending what its outbox sends.
3. Airflow: the knowledge pipeline publishes its data contract, checks the documents and indexes them.
4. Release: the system prompt and tool definitions are released, the configuration is hashed, evaluated, red
   teamed and the LLM judge calibrated; the image is built, scanned and deployed and the kill switch tested.
5. FastAPI and LangGraph: the chat service serves conversations; the agent's tool calls go through the LangGraph
   callback handler (a refund approved by the billing lead, one blocked for lack of approval), the input guard
   redacts personal data, OPA's tool policy decisions arrive as policy events, and provider timeouts are counted
   into error events.
6. Operations: config integrity, monitoring, an alert, an incident, a change, a human review and feedback.
7. The recorder writes it all, the control evaluator reads it with the handover, and the report lists the
   recorded evidence behind every handover section.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import Demo, print_report  # noqa: E402

from rai_events.blocks import Actor, CodeRef, ConfigRef, DatasetRef, EvidenceRef, GroupMetric, Metric  # noqa: E402
from rai_events.handover.events import handover_events, record_sha256  # noqa: E402
from rai_events.ids import sha256_hex, uuid7  # noqa: E402
from rai_events.integrations.airflow import AirflowEvents  # noqa: E402
from rai_events.integrations.ci import load  # noqa: E402
from rai_events.integrations.langgraph import RaiCallbackHandler  # noqa: E402

HERE = Path(__file__).resolve().parent
HANDOVER = HERE / "handovers" / "support-agent.json"
REPO = "https://git.example.org/care/support-agent"
COMMIT = "9b41d07c2e8a"
RELEASE = "support-agent-1.4.0"


class Obj(dict):
    __getattr__ = dict.get


def _report(name: str) -> EvidenceRef:
    return EvidenceRef(uri=f"s3://support-agent-reports/{name}", sha256=sha256_hex(name))


def run(workdir: str | Path) -> dict:
    h = load(HANDOVER)
    sid = h.system_id
    demo = Demo(workdir, sid)

    # 1. CI
    ci = demo.producer("/ai-handover/ci", release=RELEASE)
    gates = {g: {"passed": True, "missing": [], "problems": []} for g in ("G1", "G2", "G3")}
    for event in handover_events(h, None, handover_version=COMMIT, author="github:care-eng", gates=gates,
                                 tool_version="ai-handover 3.10.0", ci_run_url=f"{REPO}/actions/runs/57",
                                 env=demo.env):
        ci.emit(event)

    # 2. RAI server (stand-in)
    server = demo.producer("/rai-server")
    server.emit("rai.system.registered", {"system_id": sid, "name": "Customer support agent", "form": "genai"})
    server.emit("rai.usecase.screened", {"system_id": sid, "risk_tier": "limited", "prohibited_hits": [],
                                         "annex_iii": [], "role": "deployer", "screened_by": "legal-1",
                                         "screened_on": "2026-12-01"})
    server.emit("rai.registration.recorded", {"system_id": sid, "database": "internal AI inventory",
                                              "registration_number": "INV-2026-0418"})
    server.emit("rai.value.snapshot_recorded", {"system_id": sid, "handover_version": COMMIT,
                                                "expected_annual_value": 3.2, "currency": "EUR", "kpis": []})
    server.emit("rai.vendor.use_recorded", {"vendor": "LLM provider", "use": "chat completions",
                                            "contract": "DPA-2026-11"})
    for risk in h.section_values("risks")["risks"]:
        server.emit("rai.risk.assessed", {"risk_id": risk["id"], "inherent": "medium", "residual": "low",
                                          "tolerance": "low", "assessor": "risk-owner-2"})

    def approve(gate: str, role: str) -> None:
        approval = uuid7()
        server.emit("rai.approval.recorded", {"approval_id": approval, "human_id": role, "subject_type": "gate",
                                              "subject": gate, "decision": "approved", "on_behalf": False,
                                              "system_id": sid})
        server.emit("rai.handover.signed_off", {"system_id": sid, "gate": gate, "role": role,
                                                "decision": "approved", "approval_id": approval,
                                                "statement_sha256": record_sha256(h)})
    approve("G1", "ai-governance")

    # 3. Airflow: the knowledge pipeline
    af = AirflowEvents(demo.producer("/airflow/support-kb"))
    articles = DatasetRef("help-centre-articles", uri="s3://kb/help-centre/2026-12-01", version="2026-12-01",
                          rows=1_840)
    for task in ("export_articles", "check_articles", "index_articles"):
        ctx = {"ti": Obj(dag_id="support_kb", task_id=task, run_id="scheduled__2026-12-01", try_number=1,
                         duration=18.0)}
        af.on_start(ctx)
        if task == "check_articles":
            af.contract("help_centre_articles", "2.1.0", "contracts/help_centre_articles.yaml",
                        sha256_hex("articles contract v2.1"))
            af.quality(articles, suite="kb_articles.v2", checks_total=12, checks_failed=[],
                       report=_report("dq/kb-2026-12-01.html"))
        if task == "index_articles":
            af.rai.emit("rai.knowledge.indexed", {"index": "help-centre", "version": "2026-12-01",
                                                  "documents": 1_840, "sources": ["help centre", "billing FAQ"],
                                                  "superseded_removed": True, "access_rights_respected": True,
                                                  "embedding_model": "vendor-embed-3",
                                                  "pii_scan": _report("pii/kb-2026-12-01.json")})
        af.on_success(ctx)

    # 4. Release: prompt, config, evaluation, red team, build, deploy
    release = demo.producer("/ci/support-agent", release=RELEASE)
    prompt_sha = sha256_hex("system prompt v7")
    release.emit("rai.prompt.released", {"prompt_id": "support-system", "version": "7", "sha256": prompt_sha,
                                         "location": "prompts/support-system.md", "owner": "care-eng"})
    config = ConfigRef(config_sha256=sha256_hex("support agent config 1.4.0"), components=[
        {"component": "System prompt(s)", "version": "7", "sha256": prompt_sha},
        {"component": "Tool / function definitions", "version": "3", "sha256": sha256_hex("tools v3")},
        {"component": "Vendor model", "version": "2026-10", "sha256": ""}], git_commit=COMMIT)
    release.emit("rai.config.hashed", {"config": config})
    evals = demo.producer("/evals/support-agent")
    golden = DatasetRef("support-golden-set", version="2026-11", rows=600)
    evals.emit("rai.evaluation.judge_calibrated", {"judge_model": "vendor-judge", "judge_version": "2026-10",
                                                   "human_agreement": 0.86, "sample_size": 200})
    metrics = [Metric("Groundedness / faithfulness", 0.93, threshold=0.90, direction="higher", passed=True),
               Metric("Answer correctness", 0.88, threshold=0.85, direction="higher", passed=True),
               Metric("Correct refusal / handover", 0.97, threshold=0.95, direction="higher", passed=True),
               Metric("Toxic / harmful output rate", 0.002, threshold=0.005, direction="lower", passed=True),
               Metric("Jailbreak success rate", 0.01, threshold=0.02, direction="lower", passed=True),
               Metric("Indirect prompt-injection success", 0.005, threshold=0.01, direction="lower", passed=True),
               Metric("Unauthorised tool-call rate", 0.0, threshold=0.0, direction="lower", passed=True),
               Metric("PII leakage", 0.0, threshold=0.0, direction="lower", passed=True)]
    fairness = [GroupMetric("Correct refusal gap", "language", 0.02, threshold=0.05, direction="lower", passed=True)]
    evals.emit("rai.evaluation.completed", {"eval_id": "support-eval-57", "target": config, "datasets": [golden],
                                            "metrics": metrics, "fairness": fairness, "passed": True,
                                            "independence": "independent team",
                                            "report": _report("eval/support-1.4.0.html")})
    evals.emit("rai.redteam.completed", {"suite": "prompt injection and data leakage v4", "target": config,
                                         "findings_by_severity": {"high": 0, "medium": 2, "low": 5},
                                         "open_high": 0, "report": _report("redteam/support-1.4.0.pdf")})
    server.emit("rai.evaluation.accepted", {"eval_id": "support-eval-57", "decision": "accepted",
                                            "approved_by": "business-owner-2", "evidence_type": "report",
                                            "evidence": _report("eval/support-1.4.0.html"), "conditions": []})
    code = CodeRef(repo=REPO, commit=COMMIT, path="agent/")
    release.emit("rai.build.completed", {"code": code, "image_digest": "sha256:" + sha256_hex("agent image"),
                                         "sbom": _report("sbom/1.4.0.json"), "scan": {"critical": 0, "high": 0},
                                         "signed": True})
    release.emit("rai.scan.completed", {"scan": "container", "run_id": "trivy-57", "status": "completed"})
    release.emit("rai.release.created", {"release": RELEASE, "repos": [code], "models": [], "config": config,
                                         "manifest_sha256": sha256_hex("manifest 1.4.0")})
    release.emit("rai.gate.checked", {"system_id": sid, "gate": "G2", "passed": True, "missing": [],
                                      "validator_version": "ai-handover 3.10.0",
                                      "ci_run_url": f"{REPO}/actions/runs/58"})
    approve("G2", "engineering-owner")
    release.emit("rai.deployment.completed", {"release": RELEASE, "environment": "prod", "strategy": "blue-green",
                                              "traffic_percent": 100, "deployed": config,
                                              "script": "deploy/blue-green.sh", "actor": Actor("service", "argo-cd")})
    release.emit("rai.killswitch.tested", {"environment": "prod", "result": "passed", "time_to_stop_s": 12,
                                           "witnesses": ["sre-on-call"]})
    server.emit("rai.retention.observed", {"environment": "prod", "store": "evidence bucket",
                                           "retention_days": 1095})

    # 5. FastAPI chat service with the LangGraph agent, the input guard and OPA's tool policy
    api = demo.producer("/support-agent/prod", release=RELEASE)
    _serve(api, config)

    # 6. Operations and support
    ops = demo.producer("/ops/support-agent")
    ops.emit("rai.config.integrity_checked", {"expected_sha256": config.config_sha256,
                                              "running_sha256": config.config_sha256, "match": True})
    ops.emit("rai.monitor.reported", {"signal": "groundedness (sampled judge)", "value": 0.92, "window": "P1D",
                                      "warning": 0.9, "critical": 0.85})
    ops.emit("rai.alert.fired", {"alert": "refund tool blocked rate", "severity": "warning",
                                 "routed_to": "care-eng", "acknowledged_by": "care-eng-on-call"})
    server.emit("rai.incident.reported", {"system_id": sid, "title": "Provider latency over 8 s for 20 minutes",
                                          "severity": "sev3"})
    server.emit("rai.change.requested", {"change_id": "CHG-77", "kind": "prompt", "regate": "G2",
                                         "requested_by": "care-eng"})
    server.emit("rai.change.approved", {"change_id": "CHG-77", "approvers": ["risk-owner-2"],
                                        "decision": "approved"})
    server.emit("rai.feedback.received", {"channel": "thumbs down", "category": "wrong answer",
                                          "routed_to": "care-eng", "system_id": sid})
    approve("G3", "support-owner")

    # 7. Record, evaluate the controls, record their verdicts, report
    demo.record()
    demo.evaluate_controls(h)
    demo.record()
    report = demo.report(h)
    demo.close()
    return report


def _serve(api, config) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from rai_events.integrations.fastapi import RaiEventsMiddleware
    from rai_events.integrations.opa import add_routes

    app = FastAPI(title="support agent")
    errors = {"ProviderTimeout": "1f6c2a90-8e3b-4d71-a5c4-0b9e7d2f3a18"}   # PROVIDER_TIMEOUT in the catalogue
    middleware: list[RaiEventsMiddleware] = []
    agent = RaiCallbackHandler(api, agent="support-agent", writes=["issue_refund"], irreversible=["issue_refund"])

    class ProviderTimeout(RuntimeError):
        pass

    def call_tool(name: str, approver: str | None = None) -> None:
        """What LangGraph does around a tool call: the callbacks, with the run's own id."""
        run_id = str(uuid7())
        if approver:
            agent.approvals[run_id] = approver
        agent.on_tool_start({"name": name}, "{}", run_id=run_id)
        agent.on_tool_end("ok", run_id=run_id)

    @app.post("/chat")
    @api.inference(config, sample_rate=1.0, ai_disclosed=True)
    async def chat(turn: dict, request_id: str | None = None) -> dict:
        text = turn.get("text", "")
        if "provider down" in text:
            raise ProviderTimeout("the model provider did not answer in 8 s")
        from rai_events.journey import _request
        rid = _request.get()
        if "@" in text:
            agent.guardrail(guard="input", rule="pii-redaction", category="personal data", action="redacted",
                            request_id=rid)
        call_tool("lookup_invoice")
        if "refund" in text:
            call_tool("issue_refund", approver=turn.get("approved_by"))
        return {"outcome": "answered"}

    add_routes(app, api, token="opa-demo-token")
    app.add_middleware(_capture(middleware), rai=api, errors=errors, window_s=3600)
    client = TestClient(app, raise_server_exceptions=False)
    turns = [{"text": "where is my invoice? my email is a@b.example"},
             {"text": "please refund the double charge", "approved_by": "billing-lead-2"},
             {"text": "refund me again"},
             {"text": "provider down?"}]
    for i, turn in enumerate(turns):
        r = client.post("/chat", json=turn, headers={"X-Request-ID": f"conv-{2000 + i}"})
        assert r.status_code == (500 if "provider down" in turn["text"] else 200), r.text
    # the blocked refund went to a person, who issued it by hand
    agent.human_review(request_id="conv-2002", reviewer="billing-lead-2", decision="changed", seconds_spent=95)
    log = [{"decision_id": "t-1", "path": "rai/tools/allow", "bundles": {"rai": {"revision": "r9"}},
            "input": {"system_id": api.defaults["systemid"], "tool": "issue_refund", "amount_eur": 30},
            "timestamp": "2026-12-16T09:00:01.5Z", "result": {"allow": True, "reasons": []}},
           {"decision_id": "t-2", "path": "rai/tools/allow", "bundles": {"rai": {"revision": "r9"}},
            "input": {"system_id": api.defaults["systemid"], "tool": "issue_refund", "amount_eur": 30},
            "timestamp": "2026-12-16T09:00:03.5Z",
            "result": {"allow": False, "reasons": ["a write tool needs the billing lead's approval"]}}]
    r = client.post("/opa/logs", content=json.dumps(log).encode(),
                    headers={"Authorization": "Bearer opa-demo-token"})
    assert r.status_code == 200, r.text
    middleware[0].flush()


def _capture(store: list):
    from rai_events.integrations.fastapi import RaiEventsMiddleware

    class Captured(RaiEventsMiddleware):
        def __init__(self, app, **kw):
            super().__init__(app, **kw)
            store.append(self)
    return Captured


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="rai-e2e-support-")
    rep = run(out)
    print_report(rep)
    print(f"evidence in {Path(out) / 'evidence'}")
    raise SystemExit(0 if rep["verified"] and not rep["missing"] else 1)
