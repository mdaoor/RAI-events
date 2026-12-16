"""End-to-end demo 1: a high-risk credit scoring model (ml form), from intake to production and support.

    python examples/e2e_credit_scoring.py [workdir]

Every step is done by the tool that would do it in production, through the integration for that tool:

1. CI (ai-handover): the handover's first version becomes section, row and gate events.
2. RAI server: the system is registered, screened and its expected value recorded; risks are assessed; G1, G2 and
   G3 are approved. The demo stands in for the server here, sending the events its outbox sends.
3. Airflow: the feature pipeline registers and checks its datasets, scans them for personal data, examines bias
   and publishes the data contract; each task is a step.
4. MLflow: the experiment, the training run, the model registry entry and the evaluation with fairness metrics.
5. Release: the image is built and scanned, released, deployed, and the kill switch is tested.
6. FastAPI: the scoring service serves requests; every one is an inference event with the request id the caller
   sent, failures are counted into error events, and OPA's decision log for manual review arrives as policy events.
7. Operations: monitoring, an alert, an incident, a change and customer feedback.
8. The recorder writes it all to the evidence folder, the control evaluator reads it with the handover and sends
   its verdicts, and the report lists the recorded evidence behind every handover section.
"""
from __future__ import annotations

import gzip
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import Demo, print_report  # noqa: E402

from rai_events.blocks import Actor, CodeRef, DatasetRef, EvidenceRef, GroupMetric  # noqa: E402
from rai_events.handover.events import handover_events, record_sha256  # noqa: E402
from rai_events.ids import sha256_hex, uuid7  # noqa: E402
from rai_events.integrations.airflow import AirflowEvents  # noqa: E402
from rai_events.integrations.ci import load  # noqa: E402
from rai_events.integrations.mlflow import MlflowEvents  # noqa: E402

HERE = Path(__file__).resolve().parent
HANDOVER = HERE / "handovers" / "credit-scoring.json"
REPO = "https://git.example.org/risk/credit-scoring"
COMMIT = "4f2a9c1e7b3d"


class Obj(dict):
    """A stand-in for a tool's own object (an MLflow run, an Airflow task instance): attribute access to a dict."""
    __getattr__ = dict.get


def _report(name: str) -> EvidenceRef:
    return EvidenceRef(uri=f"s3://credit-scoring-reports/{name}", sha256=sha256_hex(name))


def run(workdir: str | Path) -> dict:
    h = load(HANDOVER)
    sid = h.system_id
    demo = Demo(workdir, sid)

    # 1. CI: the handover's first version, and the gate results ai-handover validate gave
    ci = demo.producer("/ai-handover/ci", release="credit-scoring-3.5.0")
    gates = {g: {"passed": True, "missing": [], "problems": []} for g in ("G1", "G2", "G3")}
    for event in handover_events(h, None, handover_version=COMMIT, author="github:risk-ds", gates=gates,
                                 tool_version="ai-handover 3.10.0",
                                 ci_run_url=f"{REPO}/actions/runs/812", env=demo.env):
        ci.emit(event)

    # 2. RAI server (stand-in): register, screen, value, risks, G1 approval
    server = demo.producer("/rai-server")
    server.emit("rai.system.registered", {"system_id": sid, "name": "Credit scoring", "form": "ml"})
    server.emit("rai.usecase.screened", {"system_id": sid, "risk_tier": "high", "prohibited_hits": [],
                                         "annex_iii": ["5(b)"], "role": "provider", "screened_by": "legal-1",
                                         "screened_on": "2026-12-01"})
    server.emit("rai.registration.recorded", {"system_id": sid, "database": "EU database (Art. 71)",
                                              "registration_number": "EU-HR-2026-000123"})
    server.emit("rai.value.snapshot_recorded", {"system_id": sid, "handover_version": COMMIT,
                                                "expected_annual_value": 12.5, "currency": "EGP", "kpis": []})
    for risk in h.section_values("risks")["risks"]:
        server.emit("rai.risk.assessed", {"risk_id": risk["id"], "inherent": "medium", "residual": "low",
                                          "tolerance": "low", "assessor": "risk-owner-1"})

    def approve(gate: str, role: str) -> None:
        approval = uuid7()
        server.emit("rai.approval.recorded", {"approval_id": approval, "human_id": role, "subject_type": "gate",
                                              "subject": gate, "decision": "approved", "on_behalf": False,
                                              "system_id": sid})
        server.emit("rai.handover.signed_off", {"system_id": sid, "gate": gate, "role": role,
                                                "decision": "approved", "approval_id": approval,
                                                "statement_sha256": record_sha256(h)})
    approve("G1", "ai-governance")

    # 3. Airflow: the feature pipeline
    airflow = demo.producer("/airflow/credit-features")
    af = AirflowEvents(airflow)
    features = DatasetRef("credit-features", uri="s3://lake/credit/features/2026-12-01", version="2026-12-01",
                          rows=184_220)
    for task in ("extract_bureau", "validate_features", "build_training_set"):
        ctx = {"ti": Obj(dag_id="credit_features", task_id=task, run_id="scheduled__2026-12-01", try_number=1,
                         duration=42.0)}
        af.on_start(ctx)
        if task == "validate_features":
            af.dataset(features, role="training", licence="internal; bureau data under contract BUR-7")
            af.quality(features, suite="credit_features.v3", checks_total=48, checks_failed=[],
                       report=_report("dq/2026-12-01.html"))
            af.pii_scan(features, tool="presidio 2.2", findings_by_kind={"national_id": 0, "phone": 0},
                        action="none")
            af.bias_examined(features, attributes=["age_band", "gender"], method="representation vs census",
                             findings="age 18-25 under-represented by 3 points; reweighted",
                             report=_report("bias/2026-12-01.html"))
            af.contract("credit_features", "3.0.0", "contracts/credit_features.yaml", sha256_hex("contract v3"))
        af.on_success(ctx)
    server.emit("rai.vendor.use_recorded", {"vendor": "National credit bureau", "use": "bureau attributes",
                                            "contract": "BUR-7"})

    # 4. MLflow: experiment, training, registry, evaluation
    mlflow = demo.producer("/mlflow/risk")
    ml = MlflowEvents(mlflow)
    run_ = Obj(info=Obj(run_id="8f3a2c", start_time=1_765_000_000_000, end_time=1_765_000_960_000),
               data=Obj(params={"max_depth": "6", "n_estimators": "400"}, metrics={"auc": 0.83, "recall": 0.74},
                        tags={"mlflow.source.git.repoURL": REPO, "mlflow.source.git.commit": COMMIT,
                              "mlflow.source.name": "train.py"}))
    ml.experiment_started("credit-gbm-2026q4", "beat the scorecard's AUC with no fairness regression",
                          "risk-ds", [features])
    ml.training_started(run_, datasets=[features])
    candidate = ml.training_completed(run_, model_name="credit-gbm", accelerator_hours=0.0)
    ml.experiment_completed("credit-gbm-2026q4", "promoted", candidate, [])
    model = ml.model_registered(run_, Obj(name="credit-gbm", version="12", current_stage="Staging"),
                                datasets=[features], signature={"inputs": 41, "outputs": 1})
    holdout = DatasetRef("credit-holdout-2026q3", version="2026-10-01", rows=21_400)
    passed = ml.evaluation_completed(
        run_, model, datasets=[holdout], thresholds={"auc": (0.80, "higher"), "recall": (0.70, "higher")},
        fairness=[GroupMetric("Demographic parity difference", "age_band", 0.03, threshold=0.05,
                              direction="lower", passed=True),
                  GroupMetric("Equalised odds difference", "age_band", 0.04, threshold=0.05, direction="lower",
                              passed=True)],
        independence="independent validation team", report=_report("eval/credit-gbm-12.html"),
        names={"auc": "AUC", "recall": "Recall (positive class)"})
    assert passed
    server.emit("rai.evaluation.accepted", {"eval_id": "8f3a2c", "decision": "accepted",
                                            "approved_by": "business-owner-1", "evidence_type": "report",
                                            "evidence": _report("eval/credit-gbm-12.html"), "conditions": []})

    # 5. Release
    release = demo.producer("/ci/credit-scoring", release="credit-scoring-3.5.0")
    code = CodeRef(repo=REPO, commit=COMMIT, path="service/")
    release.emit("rai.build.completed", {"code": code, "image_digest": "sha256:" + sha256_hex("image"),
                                         "sbom": _report("sbom/3.5.0.json"), "scan": {"critical": 0, "high": 0},
                                         "signed": True})
    release.emit("rai.scan.completed", {"scan": "container", "run_id": "trivy-812", "status": "completed"})
    release.emit("rai.release.created", {"release": "credit-scoring-3.5.0", "repos": [code], "models": [model],
                                         "config": {"config_sha256": sha256_hex("service config 3.5.0")},
                                         "manifest_sha256": sha256_hex("manifest 3.5.0")})
    release.emit("rai.gate.checked", {"system_id": sid, "gate": "G2", "passed": True, "missing": [],
                                      "validator_version": "ai-handover 3.10.0",
                                      "ci_run_url": f"{REPO}/actions/runs/815"})
    server.emit("rai.conformity.declared", {"system_id": sid, "procedure": "internal control (Annex VI)",
                                            "declaration": _report("conformity/3.5.0.pdf"), "ce_marking": True})
    approve("G2", "engineering-owner")
    release.emit("rai.deployment.completed", {"release": "credit-scoring-3.5.0", "environment": "prod",
                                              "strategy": "canary", "traffic_percent": 100, "deployed": model,
                                              "script": "deploy/canary.sh", "actor": Actor("service", "argo-cd")})
    release.emit("rai.killswitch.tested", {"environment": "prod", "result": "passed", "time_to_stop_s": 38,
                                           "witnesses": ["sre-on-call", "risk-owner-1"]})
    server.emit("rai.retention.observed", {"environment": "prod", "store": "evidence bucket",
                                           "retention_days": 3650})

    # 6. FastAPI scoring service with OPA decision logs
    api = demo.producer("/credit-api/prod", release="credit-scoring-3.5.0")
    _serve(api, model)

    # 7. Operations and support
    ops = demo.producer("/ops/credit-scoring")
    ops.emit("rai.monitor.reported", {"signal": "PSI of bureau score", "value": 0.07, "window": "P1D",
                                      "warning": 0.1, "critical": 0.25})
    ops.emit("rai.model.drift_detected", {"kind": "data", "feature": "bureau_score", "statistic": "psi",
                                          "value": 0.12, "threshold": 0.1})
    ops.emit("rai.alert.fired", {"alert": "bureau_score drift", "severity": "warning", "routed_to": "risk-ds",
                                 "acknowledged_by": "risk-ds-on-call"})
    server.emit("rai.incident.reported", {"system_id": sid, "title": "Bureau feed late for 3 hours",
                                          "severity": "sev3"})
    server.emit("rai.change.requested", {"change_id": "CHG-41", "kind": "retrain", "regate": "G2",
                                         "requested_by": "risk-ds"})
    server.emit("rai.change.approved", {"change_id": "CHG-41", "approvers": ["risk-owner-1"], "decision": "approved"})
    server.emit("rai.feedback.received", {"channel": "complaints", "category": "decision explanation",
                                          "routed_to": "credit-ops", "system_id": sid})
    server.emit("rai.human.reviewed", {"request_id": "app-1001", "reviewer": Actor("person", "credit-officer-7"),
                                       "decision": "changed", "seconds_spent": 240})
    approve("G3", "support-owner")

    # 8. Record, evaluate the controls, record their verdicts, report
    demo.record()
    demo.evaluate_controls(h)
    demo.record()
    report = demo.report(h)
    demo.close()
    return report


def _serve(api, model) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from rai_events.integrations.fastapi import RaiEventsMiddleware
    from rai_events.integrations.opa import add_routes

    app = FastAPI(title="credit scoring")
    errors = {"BureauTimeout": "77bdc9fb-d3f7-4fde-89b3-dd1ce36edaa8"}   # FEATURE_SOURCE_STALE in the catalogue
    middleware: list[RaiEventsMiddleware] = []

    class BureauTimeout(RuntimeError):
        pass

    @app.post("/score")
    @api.inference(model, sample_rate=1.0, ai_disclosed=True, explanation_given=True)
    async def score(application: dict, request_id: str | None = None) -> dict:
        if application.get("bureau") == "down":
            raise BureauTimeout("bureau did not answer")
        return {"outcome": "approve" if application.get("income", 0) > 3 * application.get("installment", 1)
                else "refer"}

    add_routes(app, api, token="opa-demo-token")
    app.add_middleware(_capture(middleware), rai=api, errors=errors, window_s=3600)
    client = TestClient(app, raise_server_exceptions=False)
    for i, body in enumerate([{"income": 9000, "installment": 1200}, {"income": 3000, "installment": 1500},
                              {"income": 5000, "installment": 900, "bureau": "down"}]):
        r = client.post("/score", json=body, headers={"X-Request-ID": f"app-{1000 + i}"})
        # an unhandled error is answered by the server's own error handler, outside the middleware
        assert r.status_code == 500 if body.get("bureau") == "down" else r.headers["x-request-id"] == f"app-{1000 + i}"
    log = [{"decision_id": "d-1", "path": "credit/manual_review/allow", "bundles": {"credit": {"revision": "r42"}},
            "input": {"system_id": api.defaults["systemid"], "score": 0.41}, "timestamp": "2026-12-16T09:00:00.123456789Z",
            "result": {"allow": False, "reasons": ["score in the referral band: a credit officer decides"]}}]
    r = client.post("/opa/logs", content=gzip.compress(json.dumps(log).encode()),
                    headers={"Authorization": "Bearer opa-demo-token", "Content-Encoding": "gzip"})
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
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="rai-e2e-credit-")
    rep = run(out)
    print_report(rep)
    print(f"evidence in {Path(out) / 'evidence'}")
    raise SystemExit(0 if rep["verified"] and not rep["missing"] else 1)
