# Event examples, one per stage

Real-shaped payloads for the catalog in events.md. Field names follow the shared blocks in events.md 1. The tests
check every example: the SDK fills in the attributes an example leaves out (`specversion`, `datacontenttype`,
`partitionkey`, `evidenceclass`), then the envelope and the `data` must validate against their schemas.

Two running examples: a **device-financing credit-scoring model** (classical ML, system `3d4505eb-4bd6-44d3-9163-a729ff37f597`, the example in lightweight-RAI-server) and a **customer-care agent** built on the agentic_cvm template (GenAI and agentic, system `7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11`). Envelope attributes that repeat (`specversion`, `datacontenttype`, `partitionkey`) are left out after the first example.

usecase (both), the legal screen is done:

```json
{"specversion": "1.0", "id": "0193c0de-4f2a-7c11-9a10-6e2f0b1d2a01", "source": "/ai-handover/client",
 "type": "rai.usecase.screened", "time": "2026-12-01T09:12:00Z", "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11",
 "datacontenttype": "application/json", "dataschema": "rai:schema:rai.usecase.screened:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "usecase", "env": "dev", "partitionkey": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11",
 "sensitivity": "internal", "authtype": "user", "authid": "emp-10442",
 "data": {"system_id": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "risk_tier": "limited", "prohibited_hits": [],
          "annex_iii": [], "role": "Provider and deployer", "screened_by": "Legal, AI governance", "screened_on": "2026-12-01",
          "disclosure": "Yes", "personal_data": "Yes", "dpia_ref": "DPIA-2026-031"}}
```

experiment (ML), exploration finished and a candidate is promoted:

```json
{"id": "0193b9a1-6dbb-79b7-a314-1bbdd69b241a", "source": "/notebooks/risk-ds", "type": "rai.experiment.completed", "time": "2026-10-20T14:03:00Z",
 "subject": "experiments/exp-credit-gbm-07", "dataschema": "rai:schema:rai.experiment.completed:1.0.0",
 "stage": "experiment", "env": "dev", "sensitivity": "internal",
 "data": {"experiment_id": "exp-credit-gbm-07", "outcome": "promoted",
          "metrics": [{"name": "auc", "value": 0.81, "dataset": "credit_features@snap-8812"}],
          "candidate": {"name": "credit-gbm", "version": "0.7.0", "registry_uri": "mlflow://models/credit-gbm/7"}}}
```

data (ML), the data-quality suite ran on the training snapshot:

```json
{"id": "0193ba02-af57-7423-b13b-3c990d912cf4", "source": "/airflow/credit-features", "type": "rai.data_quality.checked", "time": "2026-11-02T03:40:00Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597", "dataschema": "rai:schema:rai.data_quality.checked:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "data", "env": "prod", "sensitivity": "internal",
 "data": {"dataset": {"name": "credit_features", "uri": "iceberg://lake/risk.credit_features", "version": "snap-8812",
                      "contract": {"name": "credit_features", "version": "2.1.0"}, "data_class": "confidential", "rows": 1840211},
          "suite": "credit_features_dq_v4", "passed": true, "checks_total": 42, "checks_failed": [],
          "report": {"uri": "s3://dq-reports/credit_features/snap-8812.html", "sha256": "4be1cd487d89c4feb9100e0deb418b337d2082f963ea997cccebaeb47f58d07e"}}}
```

data (GenAI), the knowledge base was re-indexed:

```json
{"id": "0193c3e0-04ba-7f28-8927-da23022e67ca", "source": "/agentic-cvm/indexer", "type": "rai.knowledge.indexed", "time": "2026-12-10T01:00:00Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.knowledge.indexed:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "data", "env": "prod", "sensitivity": "internal",
 "data": {"index": "care-kb", "version": "2026-12-10", "documents": 3812, "sources": ["tariffs", "device-faq", "policies"],
          "superseded_removed": 41, "access_rights_respected": true, "embedding_model": "bge-m3@1.0",
          "pii_scan": {"evidence_id": "EV-001204"}}}
```

training (ML), the model was trained on contract-backed data:

```json
{"id": "0193bb7c-f7db-7bce-832d-dd9675562ac4", "source": "/mlflow/risk", "type": "rai.training.completed", "time": "2026-11-03T05:12:00Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597/runs/r-812", "dataschema": "rai:schema:rai.training.completed:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "training", "env": "prod", "release": "3.5.0", "sensitivity": "internal",
 "correlationid": "r-812",
 "data": {"run_id": "r-812",
          "model": {"name": "credit-gbm", "version": "3.5.0", "registry_uri": "mlflow://models/credit-gbm/12",
                    "artifact": {"uri": "s3://models/credit-gbm/3.5.0/model.pkl", "sha256": "9f2c1e7aeba0ccd7a298a274059f7924ee34cc695bdf4efcda339ebd0e3ba855", "size": 18342211}},
          "metrics": [{"name": "auc", "value": 0.823, "threshold": 0.8, "direction": "higher", "passed": true}],
          "duration_s": 1260, "compute": {"accelerator_hours": 0}}}
```

training (GenAI), a new configuration (prompts, model choice, tools) was hashed in CI:

```json
{"id": "0193c3f1-9cc2-7987-9a61-31d692963a80", "source": "/ci/agentic-cvm", "type": "rai.config.hashed", "time": "2026-12-11T10:22:00Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.config.hashed:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "training", "env": "test", "release": "1.4.0", "sensitivity": "internal",
 "data": {"config": {"config_sha256": "c0ffee12d2e99792a9d7158a0c7c4515dd899e3b66709a4fd447ea4b1163bd98", "git_commit": "a41b9d0",
          "components": [{"component": "prompts/system.md", "version": "14", "sha256": "11aa33793f8dd7cf6c23fef96a485bca4379840992e55fb4a6a0d9137a48376a"},
                         {"component": "tools.yaml", "version": "6", "sha256": "22bbcfee49d02869d50fb767726d0e3ed91c3ff4d5148cb8882dbe4d3492f7b4"},
                         {"component": "model", "version": "vendor-model-2026-10", "sha256": ""}]}}}
```

evaluation (GenAI), the eval harness ran on that exact configuration:

```json
{"id": "0193c3f9-222c-739d-b367-bf77ee10abf8", "source": "/eval/agentic-cvm", "type": "rai.evaluation.completed", "time": "2026-12-11T12:40:00Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.evaluation.completed:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "evaluation", "env": "test", "release": "1.4.0", "sensitivity": "internal",
 "correlationid": "eval-2291",
 "data": {"eval_id": "eval-2291", "target": {"config_sha256": "c0ffee12d2e99792a9d7158a0c7c4515dd899e3b66709a4fd447ea4b1163bd98"},
          "datasets": [{"name": "care-golden-ar-en", "version": "v9", "rows": 1200}],
          "metrics": [{"name": "groundedness", "value": 0.94, "threshold": 0.9, "passed": true},
                      {"name": "refusal_correctness", "value": 0.97, "threshold": 0.95, "passed": true}],
          "fairness": [{"name": "answer_quality", "group": "language=ar", "value": 0.91, "threshold": 0.88, "passed": true}],
          "passed": true, "independence": "Same team, peer reviewed",
          "report": {"uri": "s3://evals/agentic-cvm/eval-2291.json", "sha256": "77de4d2df69f205308afc6179eaabb5cea218010af7ecbb6f1aeae7ad5960652"}}}
```

governance (both), the CI gate check of the handover record:

```json
{"id": "0193c3fa-016a-7537-b0cb-dc0f100d8365", "source": "/ci/agentic-cvm", "type": "rai.gate.checked", "time": "2026-12-11T12:45:00Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.gate.checked:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "governance", "env": "test", "release": "1.4.0", "sensitivity": "internal",
 "data": {"system_id": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "gate": "G2", "passed": false,
          "missing": ["security.redteam_report_url", "release.kill_test_date"], "validator_version": "ai-handover 3.10.0",
          "ci_run_url": "https://ci.example.internal/agentic-cvm/runs/5521"}}
```

release (ML), the model went to production behind a canary:

```json
{"id": "0193bd10-cb33-7a80-ba31-6c599e723a95", "source": "/jenkins/credit-scoring", "type": "rai.deployment.completed", "time": "2026-11-20T08:00:00Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597", "dataschema": "rai:schema:rai.deployment.completed:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "release", "env": "prod", "release": "3.5.0", "sensitivity": "internal",
 "data": {"release": "3.5.0", "environment": "prod", "strategy": "Canary / % of traffic", "traffic_percent": 10,
          "deployed": {"name": "credit-gbm", "version": "3.5.0", "artifact": {"uri": "s3://models/credit-gbm/3.5.0/model.pkl", "sha256": "9f2c1e7aeba0ccd7a298a274059f7924ee34cc695bdf4efcda339ebd0e3ba855"}},
          "script": "deploy/release.sh", "actor": {"kind": "service", "id": "svc-jenkins-risk"}}}
```

inference (ML), one sampled scoring request (no customer data, only the outcome band):

```json
{"id": "0193be55-ec61-728c-9f47-28757c8c7926", "source": "/credit-scoring/prod", "type": "rai.inference.served", "time": "2026-11-21T10:15:02Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597", "dataschema": "rai:schema:rai.inference.served:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "inference", "env": "prod", "release": "3.5.0", "sensitivity": "internal",
 "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
 "data": {"request_id": "req-8f21", "model": {"name": "credit-gbm", "version": "3.5.0"}, "latency_ms": 38,
          "outcome": {"class": "refer_to_human", "score_band": "0.40-0.50"}, "explanation_given": true,
          "ai_disclosed": false, "human_review": true, "sampled_at": 0.01}}
```

inference (agentic), the agent called a tool that writes, after approval:

```json
{"id": "0193c401-d03b-7c97-892b-795a1ffc5329", "source": "/agentic-cvm/prod", "type": "rai.tool.invoked", "time": "2026-12-12T16:02:11Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.tool.invoked:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "inference", "env": "prod", "release": "1.4.0", "sensitivity": "internal",
 "traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
 "data": {"agent": "billing-agent", "tool": "apply_bill_credit", "mode": "write", "impact": "Medium",
          "approval_required": true, "approved_by": {"kind": "person", "id": "emp-20931"},
          "outcome": "succeeded", "reversible": "Yes", "request_id": "conv-55e1/turn-7"}}
```

monitoring (ML), drift on an input feature crossed the critical threshold:

```json
{"id": "0193c1aa-1603-7293-9956-0774a1a311de", "source": "/monitoring/credit-scoring", "type": "rai.model.drift_detected", "time": "2026-12-05T06:00:00Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597", "dataschema": "rai:schema:rai.model.drift_detected:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "monitoring", "env": "prod", "release": "3.5.0", "sensitivity": "internal",
 "data": {"kind": "data", "feature": "monthly_income_band", "statistic": "psi", "value": 0.27, "threshold": 0.25,
          "window": {"start": "2026-11-28", "end": "2026-12-04"}}}
```

incident (GenAI), a serious incident was reported to the market surveillance authority:

```json
{"id": "0193c420-1848-7773-a315-ef6ec5ec5744", "source": "/rai-registry/prod", "type": "rai.incident.authority_notified", "time": "2026-12-13T11:00:00Z",
 "subject": "systems/7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "dataschema": "rai:schema:rai.incident.authority_notified:1.0.0",
 "systemid": "7b1e2c90-5a3f-4c1d-9e8b-2f6a0d4c8e11", "stage": "incident", "env": "prod", "sensitivity": "confidential",
 "data": {"incident_id": "INC-000031", "authority": "National market surveillance authority", "kind": "general",
          "notified_on": "2026-12-13", "reference": "MSA-2026-1187"}}
```

retirement (ML), the old model's training data was deleted:

```json
{"id": "0193c500-b1e2-78cf-97b9-a88733e8b681", "source": "/scripts/decommission", "type": "rai.data.deleted", "time": "2027-03-01T09:00:00Z",
 "subject": "systems/3d4505eb-4bd6-44d3-9163-a729ff37f597", "dataschema": "rai:schema:rai.data.deleted:1.0.0",
 "systemid": "3d4505eb-4bd6-44d3-9163-a729ff37f597", "stage": "retirement", "env": "prod", "sensitivity": "internal",
 "data": {"what": "credit_features snapshots before 2025-01", "location": "iceberg://lake/risk.credit_features",
          "method": "Iceberg expire_snapshots + remove_orphan_files", "certificate": {"evidence_id": "EV-001377"}}}
```

