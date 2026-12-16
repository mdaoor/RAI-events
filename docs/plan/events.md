# Event catalog

Everything that happens in responsible AI work becomes a CloudEvents 1.0 event: every handover section, table row and
handover action, every action the RAI server records, every governance step of the new model, and every step of the
AI lifecycle from exploration to production inference. This file lists them all. The handover and server parts are
generated from the form design and the server source, so the lists stay complete when either changes (see 6).

## 1. Envelope

The envelope the RAI server already uses: CloudEvents 1.0, structured JSON mode, with these
extension attributes (lower-case letters and digits, as the specification requires):

| Attribute | Required | Value |
|---|---|---|
| `id` | yes | UUID v7, time ordered; `source` + `id` is unique |
| `source` | yes | `/<app>/<environment>`, for example `/agentic-cvm/prod`, `/ai-handover/ci`, `/rai-registry/prod` |
| `type` | yes | `rai.<domain>.<action>`, action in the past tense |
| `time` | yes | RFC 3339 UTC |
| `subject` | for system events | `systems/<system_id>[/<path>]`, for example `systems/3d45.../handover/risks/risks/R-3` |
| `dataschema` | yes | `rai:schema:<type>:<semver>`; generated handover schemas use `rai:schema:handover.<section>:<design version>` |
| `systemid` | for system events | handover `project.system_id` |
| `stage` | yes | one of the stages in 2 |
| `env` | yes | `dev`, `test`, `prod` |
| `release` | when known | handover `project.version` |
| `partitionkey` | yes | `systemid`, or `source` when there is none |
| `correlationid`, `causationid` | when paired or caused | request and outcome; the event that caused this one |
| `traceparent`, `tracestate` | optional | W3C trace context, joins OpenTelemetry traces |
| `authtype`, `authid` | set by the SDK or gateway | who emitted it |
| `sensitivity` | yes | `public`, `internal`, `confidential`; `restricted` is refused |
| `evidenceclass` | yes | `governance`, `security`, `operational`, `inference_sample`; sets retention |
| `dataref` | optional | claim check for a large payload, with its sha256 in `data` |

Event payloads reuse a few blocks so the same thing looks the same everywhere:

| Block | Fields |
|---|---|
| `ArtifactRef` | `uri`, `sha256`, `size`, `media_type`, `version` |
| `DatasetRef` | `name`, `uri`, `version` (Iceberg snapshot id, Delta version, Git LFS oid or file sha256), `contract` (`ContractRef` name and version), `data_class`, `rows` |
| `ModelRef` | `name`, `version`, `registry_uri` (MLflow or other), `artifact` (`ArtifactRef`), `provider` and `model_name` for vendor models |
| `ConfigRef` | `config_sha256`, `components[]` (`component`, `version`, `sha256`), `git_commit` |
| `CodeRef` | `repo`, `commit`, `path`, `ci_run_url` |
| `Metric` | `name`, `value`, `threshold`, `direction`, `passed`, `dataset` |
| `GroupMetric` | `Metric` plus `group` (a group label, never a person) |
| `Finding` | `id`, `severity`, `title`, `reference` (CWE, ATLAS, OWASP LLM id) |
| `Actor` | `kind` (`person`, `service`, `agent`), `id` (employee or service id, never a customer id) |
| `EvidenceRef` | `evidence_id` (registry human id) or `uri` + `sha256` |
| `InputPathRef` | `path` (handover input path) and `expected` value, for declared-versus-observed checks |

## 2. Stages

| Stage | Covers |
|---|---|
| `usecase` | Proposal, screening, system registration, project card |
| `handover` | Every handover section, table row and handover action (Parts A, B, C) |
| `experiment` | Exploration in notebooks and sandboxes |
| `data` | Datasets, contracts, quality, bias, PII, knowledge bases |
| `training` | Training, fine-tuning, model registration, prompts, configs |
| `evaluation` | Evaluation, fairness, robustness, red team, safety, marking tests, business acceptance |
| `governance` | Risks, controls, approvals, gates, policies, exceptions, ownership, reviews, vendors, registers, organisation records |
| `release` | Build, release, deployment, rollback, kill switch, deployed configuration |
| `inference` | Production use, sampled and summarised |
| `monitoring` | Signals, drift, alerts, value, energy |
| `incident` | Incidents, errors, authority notices |
| `change` | Change requests and re-gating |
| `retirement` | Decommissioning |
| `security` | Sign-ins, access, tokens, share links, evidence reads |
| `platform` | The event system itself: recorder segments, anchors, schema changes, replays |

## 3. Handover: every section, every row, every action

### 3.1 One event type per section (38, generated)

When a handover version changes a section, one `rai.handover.<section>_declared` event carries the whole section,
typed by the generated object model (one class per section, see architecture.md 5), plus the input paths that
changed. It is emitted by whichever side sees the change first: `ai-handover` in CI (`ai-handover events`), or the
RAI server when it ingests a version. Both use the same diff code from `rai_events.handover`, and the event `id` is
derived from the system, version and section, so the same change is never counted twice.

Common `data` for every section event: `system_id`, `handover_version`, `design_version`, `record_sha256`,
`section_sha256`, `changed[]` (input paths), `author`, `gate`, and `section` (the typed section).

Each field's `cover` list from the design (3.10.0) goes into the generated JSON Schema as
`x-cover`, so the evidence recorder can index every stored section by AI Act article, NIST subcategory and ISO/IEC
42001 control without a separate mapping. The two right-hand columns are read from those cover lists.

| Event type | Section | Part | Gate | Owners | Fields | Tables | NIST AI RMF | EU AI Act |
|---|---|---|---|---|---|---|---|---|
| `rai.handover.project_declared` | Project card | Project card | G1 | Data science, Engineering | 21 | none | GOVERN 1.5, GOVERN 1.6, GOVERN 2.1, MAP 1.1, MAP 3.3 | 2 |
| `rai.handover.purpose_declared` | Purpose and use | Part A | G1 | Data science | 15 | intended_uses, stakeholders, error_impact | MAP 1.1, MAP 2.1, MAP 3.2, MAP 3.3, MAP 3.5, MAP 5.1, MEASURE 2.3 | 6, 9, 13 |
| `rai.handover.business_value_declared` | Business value | Part A | G1 | Data science | 9 | kpis | MAP 1.4, MAP 3.1, MANAGE 2.2 | none |
| `rai.handover.regulatory_declared` | Regulatory screening | Part A | G1 | Data science, Governance / Legal | 39 | none | GOVERN 1.1, GOVERN 6.1, MAP 2.3, MAP 3.5, MAP 4.1, MAP 5.1, MEASURE 2.8, MEASURE 2.9, MEASURE 2.10, MANAGE 4.3 | 3, 5, 6, 25, 26, 27, 49, 50, 53, 73, 79, 86, Annex I, Annex III |
| `rai.handover.solution_architecture_declared` | Solution architecture | Part A | G1 | Data science, Engineering | 3 | layers | MAP 2.2 | none |
| `rai.handover.contracts_declared` | Data contracts | Part A | G1 | Data science, Engineering | 3 | none | MAP 2.2 | none |
| `rai.handover.low_level_design_declared` | Low-level design | Part A | G1 | Data science, Engineering | 8 | sources, workflow, use_cases, sequences, interfaces | MAP 1.1, MAP 2.2, MAP 2.3 | none |
| `rai.handover.provider_declared` | Models and provider | Part A | G1 | Data science | 7 | models | GOVERN 6.1, GOVERN 6.2, MAP 2.3, MAP 4.1, MANAGE 2.4, MANAGE 3.2 | 53 |
| `rai.handover.config_declared` | Configuration components | Part A | G1 | Data science | 1 | components | MAP 2.2 | none |
| `rai.handover.agents_declared` | Agents | Part A | G1 | Data science, Engineering | 3 | agents | MAP 2.1, MEASURE 2.6, MEASURE 2.10 | none |
| `rai.handover.data_declared` | Data governance | Part A | G1 | Data science | 11 | none | MAP 2.2, MAP 2.3, MEASURE 2.1, MEASURE 2.10, MEASURE 2.11, MANAGE 1.3 | 4a, 10 |
| `rai.handover.knowledge_declared` | Knowledge base governance | Part A | G1 | Data science | 2 | none | MAP 2.3, MAP 4.1 | none |
| `rai.handover.model_declared` | Model | Part A | G1 | Data science | 12 | none | MAP 2.1, MAP 2.3, MAP 4.1, MEASURE 1.1, MEASURE 2.5, MEASURE 2.9, MEASURE 2.11, MANAGE 4.2 | 15 |
| `rai.handover.tools_declared` | Tools and agent permissions | Part A | G1 | Data science | 6 | tools | MAP 2.1, MAP 2.2, MAP 3.5, MEASURE 2.7, MEASURE 2.10, MANAGE 2.4 | 14 |
| `rai.handover.third_party_declared` | Third parties | Part A | G1 | Data science, Governance / Legal | 2 | suppliers | GOVERN 6.1, MANAGE 3.1 | none |
| `rai.handover.evaluation_declared` | Evaluation | Part A | G1 | Data science | 11 | metrics, fairness | MAP 2.3, MEASURE 1.1, MEASURE 1.3, MEASURE 2.1, MEASURE 2.3, MEASURE 2.5, MEASURE 2.6, MEASURE 2.9, MEASURE 2.10, MEASURE 2.11, MEASURE 2.13 | 10, 15 |
| `rai.handover.risks_declared` | Risks and limitations | Part A | G1 | Data science | 4 | risks | MAP 1.5, MAP 2.2, MAP 5.1, MANAGE 1.2, MANAGE 1.3, MANAGE 1.4 | 9 |
| `rai.handover.controls_declared` | Controls and evidence | Part A | G1 | Data science, Engineering, Governance / Legal | 2 | controls, evidence | MANAGE 1.3 | none |
| `rai.handover.oversight_declared` | Human oversight | Part A | G1 | Data science | 10 | none | GOVERN 2.2, GOVERN 5.1, MAP 3.4, MAP 3.5, MEASURE 2.4, MEASURE 3.3, MANAGE 2.4 | 4, 14, 26 |
| `rai.handover.g1_signoff_declared` | G1 · Intake acceptance | Part A | G1 | Data science, Engineering, Governance / Legal | 2 | signoff | GOVERN 2.1 | none |
| `rai.handover.architecture_declared` | Runtime and service levels | Part B | G2 | Engineering | 9 | none | MAP 2.2, MAP 3.2, MAP 4.1, MEASURE 2.4, MEASURE 2.6, MANAGE 2.4 | 15 |
| `rai.handover.runtime_controls_declared` | Runtime control points | Part B | G2 | Engineering | 1 | none | MEASURE 2.7, MANAGE 2.4 | none |
| `rai.handover.automation_declared` | Automation (pipelines and CI/CD) | Part B | G2 | Engineering | 3 | none | GOVERN 4.3 | none |
| `rai.handover.metric_acceptance_declared` | Business approval of evaluation results | Part B | G2 | Data science, Engineering | 7 | none | MEASURE 4.2, MANAGE 1.1 | none |
| `rai.handover.governance_declared` | Governance gate | Part B | G2 | Engineering, Governance / Legal | 30 | exceptions, approvals | GOVERN 1.1, GOVERN 1.4, GOVERN 1.6, GOVERN 2.1, MAP 1.1, MEASURE 1.3, MEASURE 2.8, MEASURE 2.9, MEASURE 2.11, MANAGE 1.1, MANAGE 1.4 | 11, 13, 17, 18, 22, 40, 41, 43, 44, 47, 48, 49, 71, Annex IV, Annex V, Annex VIII |
| `rai.handover.logging_declared` | Logging and retention | Part B | G2 | Engineering | 5 | none | MEASURE 2.4, MEASURE 2.8, MEASURE 2.10 | 12, 19, 26 |
| `rai.handover.monitoring_declared` | Monitoring | Part B | G2 | Engineering | 2 | signals | MEASURE 2.4, MANAGE 4.1 | none |
| `rai.handover.security_declared` | Security | Part B | G2 | Engineering | 7 | none | MEASURE 1.3, MEASURE 2.7, MANAGE 1.3 | none |
| `rai.handover.release_declared` | Release, rollback, kill switch | Part B | G2 | Engineering | 7 | none | MEASURE 2.3, MANAGE 1.1, MANAGE 2.4 | 14, 57, 60 |
| `rai.handover.error_catalogue_declared` | Error catalogue | Part B | G2 | Engineering, Support | 3 | errors, teams | GOVERN 2.1, MANAGE 4.3 | none |
| `rai.handover.g2_signoff_declared` | G2 · Production sign-off | Part B | G2 | Engineering, Governance / Legal | 1 | signoff | GOVERN 2.1, MANAGE 1.1 | none |
| `rai.handover.service_declared` | Service summary | Part C | G3 | Engineering, Support | 6 | none | MAP 3.3, MANAGE 3.1, MANAGE 4.1 | none |
| `rai.handover.alerts_declared` | Alert → action matrix | Part C | G3 | Engineering, Support | 1 | matrix | MANAGE 4.1 | none |
| `rai.handover.incident_declared` | Incident handling | Part C | G3 | Engineering, Support, Governance / Legal | 5 | incidents | GOVERN 4.3, MANAGE 4.3 | 20, 73 |
| `rai.handover.changes_declared` | Change management | Part C | G3 | Engineering, Support | 3 | rules | MAP 2.2, MANAGE 4.2 | 43, Annex IV |
| `rai.handover.post_market_monitoring_declared` | Post-market monitoring | Part C | G3 | Support, Governance / Legal | 4 | none | GOVERN 2.1, GOVERN 5.1, MEASURE 3.1, MEASURE 3.3, MANAGE 4.1 | 72 |
| `rai.handover.decommission_declared` | Decommissioning | Part C | G3 | Engineering, Support | 3 | none | GOVERN 1.7, MANAGE 2.4 | none |
| `rai.handover.g3_signoff_declared` | G3 · Support acceptance | Part C | G3 | Engineering, Support | 2 | signoff | GOVERN 2.1 | none |

### 3.2 Table rows (3 types, 31 tables)

Rows of the 31 tables (risks, controls, sign-offs, metrics, tools, suppliers, signals, incidents, ...) also emit
row events, so a consumer can follow one risk or one sign-off without reading the whole section. The row is typed
by its table's schema, `rai:schema:handover.<section>.<table>.row:<design version>`.

| Event type | Required `data` |
|---|---|
| `rai.handover.row_added` | `system_id`, `section`, `table`, `row_key`, `row` (typed by the table's schema), `author` |
| `rai.handover.row_changed` | `system_id`, `section`, `table`, `row_key`, `changed[]` (column, old_sha256, new value or its hash), `author` |
| `rai.handover.row_removed` | `system_id`, `section`, `table`, `row_key`, `author` |

Tables: `purpose.intended_uses`, `purpose.stakeholders`, `purpose.error_impact`, `business_value.kpis`, `solution_architecture.layers`, `low_level_design.sources`, `low_level_design.workflow`, `low_level_design.use_cases`, `low_level_design.sequences`, `low_level_design.interfaces`, `provider.models`, `config.components`, `agents.agents`, `tools.tools`, `third_party.suppliers`, `evaluation.metrics`, `evaluation.fairness`, `risks.risks`, `controls.controls`, `controls.evidence`, `g1_signoff.signoff`, `governance.exceptions`, `governance.approvals`, `monitoring.signals`, `error_catalogue.errors`, `error_catalogue.teams`, `g2_signoff.signoff`, `alerts.matrix`, `incident.incidents`, `changes.rules`, `g3_signoff.signoff`.

### 3.3 Handover actions

| Event type | | Emitted by | Required `data` | Meaning |
|---|---|---|---|---|
| `rai.handover.created` | N | client, server | `system_id`, `form`, `design_version`, `starter` (if any), `author` | A handover record was started (blank, from a starter or from an older handover) |
| `rai.handover.validated` | N | client (CI), server | `system_id`, `gate`, `passed`, `missing[]` (input paths), `problems[]` (rule ids), `tool_version`, `ci_run_url` | Result of `ai-handover validate` for one gate |
| `rai.handover.gate_ready` | N | client, server | `system_id`, `gate`, `record_sha256` | Every required input of the gate is valid; sign-off can start |
| `rai.handover.signed_off` | N | server | `system_id`, `gate`, `role`, `decision`, `approval_id`, `statement_sha256` | One sign-off row was signed (also recorded as an approval, E) |
| `rai.handover.built` | N | client (CI) | `system_id`, `release`, `artefacts[]` (ArtifactRef: YAML, docs, error catalogue, contract reports, governance files) | `ai-handover build` wrote the release artefacts |
| `rai.handover.document_generated` | N | client | `system_id`, `document` (model_card, system_card, ...), `artifact` (ArtifactRef) | A generated document |
| `rai.handover.applied` | N | client, server | `system_id`, `source_system`, `sections[]`, `inputs_changed[]` | Section files written by another system were applied |
| `rai.handover.upgraded` | N | client | `system_id`, `from_design`, `to_design`, `fields_moved[]`, `fields_dropped[]` | An older handover was rewritten in the current design |
| `rai.handover.exported` | N | client | `system_id`, `kind` (governance files, section, json schema, openapi), `artifact` | An export was written |
| `rai.handover.design_changed` | N | client admin, server | `design_id`, `from_version`, `to_version`, `sections_changed[]`, `fields_added[]`, `fields_removed[]` | The form design itself changed; regenerates schemas and classes |
| `rai.handover.companion_stored` | N | server | `system_id`, `kind`, `evidence_id` | A companion file (contracts index, docs) was stored with a handover version |
| `rai.value.snapshot_recorded` | N | server | `system_id`, `handover_version`, `expected_annual_value`, `currency`, `kpis[]` | Expected value from the business value section was recorded |
| `rai.handover.ingested` | E | server | as today | The server ingested a handover version |
| `rai.sections.changed` | E | server | as today | Sections changed between two registry versions |

### 3.4 What section events set off

Some sections also create or update governance records in the RAI server, which emit their own events:

| Section or table | Server record | Events |
|---|---|---|
| `risks.risks` | proposed risks | `rai.risk.proposed`, `rai.risk.created` |
| `controls.controls`, `controls.evidence` | proposed controls, evidence links | `rai.control.proposed`, `rai.evidence.external_recorded` |
| `g1_signoff`, `g2_signoff`, `g3_signoff` | gate approvals | `rai.handover.signed_off`, `rai.approval.recorded`, `rai.gate.changed` |
| `governance.exceptions` | policy exceptions | `rai.exception.proposed` |
| `governance.approvals` | approvals recorded on behalf | `rai.approval.recorded` |
| `metric_acceptance` | metric acceptance approval | `rai.approval.recorded`, `rai.evaluation.accepted` |
| `third_party.suppliers`, `provider.models` | vendors and vendor uses | `rai.vendor.created`, `rai.vendor.use_recorded` |
| `incident.incidents` | incidents | `rai.incident.reported` |
| `business_value` | value snapshot | `rai.value.snapshot_recorded` |
| `regulatory` | legal screen, risk tier | `rai.system.changed`, `rai.project.approval_requested` (when G0 is requested) |
| `contracts` | contract index | `rai.contract.published` |

## 4. RAI server: every recorded action

The server writes every change to its hash-chained audit log; the code records 79 different
actions today, and emits 28 event types. The plan makes the audit log the single source: the `audit()`
function also writes an event to the outbox in the same transaction, so every action becomes an event, and a new
action without a typed schema fails CI. Content stays in the server; the event carries ids, hashes and the fields
that changed, never the before and after values of personal data.

| Audit action | Event type | | Evidence class |
|---|---|---|---|
| `approval.recorded` | `rai.approval.recorded` | E | governance |
| `approval.verified` | `rai.approval.verified` | N | governance |
| `audit.chain_verified` | `rai.audit.chain_verified` | N | security |
| `auth.failed` | `rai.auth.failed` | N | security |
| `auth.reauthenticated` | `rai.auth.reauthenticated` | N | security |
| `auth.sign_in` | `rai.auth.signed_in` | N | security |
| `bundle.published` | `rai.bundle.published` | E | governance |
| `control.applied` | `rai.control.applied` | N | governance |
| `control.changed` | `rai.control.changed` | N | governance |
| `control.created` | `rai.control.created` | N | governance |
| `control.proposed` | `rai.control.proposed` | N | governance |
| `design.uploaded` | `rai.design.uploaded` | N | governance |
| `event.replayed` | `rai.event.replayed` | N | security |
| `evidence.external_recorded` | `rai.evidence.external_recorded` | N | governance |
| `evidence.legal_hold` | `rai.evidence.legal_hold_changed` | N | governance |
| `evidence.read` | `rai.evidence.read` | N | security |
| `evidence.stored` | `rai.evidence.uploaded` | E | governance |
| `evidence.verified` | `rai.evidence.verified` | N | governance |
| `exception.changed` | `rai.exception.changed` | N | governance |
| `exception.decided` | `rai.exception.decided` | N | governance |
| `exception.proposed` | `rai.exception.proposed` | N | governance |
| `exception.requested` | `rai.exception.requested` | N | governance |
| `export.created` | `rai.export.created` | N | governance |
| `export.imported` | `rai.export.imported` | N | governance |
| `external_view.created` | `rai.external_view.created` | N | governance |
| `external_view.updated` | `rai.external_view.updated` | N | governance |
| `framework.legal_confirmed` | `rai.framework.legal_confirmed` | N | governance |
| `handover.companion` | `rai.handover.companion_stored` | N | governance |
| `handover.ingested` | `rai.handover.ingested` | E | governance |
| `incident.changed` | `rai.incident.changed` | N | governance |
| `incident.classified` | `rai.incident.classified` | N | governance |
| `incident.closed` | `rai.incident.closed` | E | governance |
| `incident.created` | `rai.incident.opened` | E | governance |
| `incident.follow_up` | `rai.incident.follow_up_recorded` | N | governance |
| `incident.notification_recorded` | `rai.incident.notification_recorded` | N | governance |
| `notice.resolved` | `rai.notice.resolved` | N | governance |
| `opa.logs_received` | `rai.policy.decided` | N | governance |
| `person.pseudonymised` | `rai.person.pseudonymised` | N | security |
| `person.roles_override` | `rai.person.roles_overridden` | N | security |
| `policy.acknowledged` | `rai.policy.acknowledged` | N | governance |
| `policy.changed` | `rai.policy.changed` | N | governance |
| `policy.created` | `rai.policy.created` | N | governance |
| `policy.retired` | `rai.policy.retired` | E | governance |
| `policy.version_added` | `rai.policy.version_added` | N | governance |
| `policy.version_approved` | `rai.policy.version_approved` | N | governance |
| `policy.version_checked` | `rai.policy.version_checked` | N | governance |
| `policy.version_rejected` | `rai.policy.version_rejected` | N | governance |
| `policy.version_submitted` | `rai.policy.version_submitted` | N | governance |
| `register_entry.changed` | `rai.register_entry.changed` | N | governance |
| `register_entry.created` | `rai.register_entry.created` | N | governance |
| `review.completed` | `rai.review.completed` | E | governance |
| `review.waived` | `rai.review.waived` | N | governance |
| `review_plan.created` | `rai.review_plan.created` | N | governance |
| `risk.accepted` | `rai.risk.accepted` | N | governance |
| `risk.changed` | `rai.risk.changed` | E | governance |
| `risk.created` | `rai.risk.created` | E | governance |
| `risk.deleted` | `rai.risk.deleted` | N | governance |
| `risk.proposed` | `rai.risk.proposed` | N | governance |
| `scan.evaluated` | `rai.scan.evaluated` | E | governance |
| `scan.requested` | `rai.scan.requested` | E | governance |
| `scan.timed_out` | `rai.scan.timed_out` | E | governance |
| `scan_definition.changed` | `rai.scan_definition.changed` | N | governance |
| `share_link.created` | `rai.share_link.created` | N | security |
| `share_link.opened` | `rai.share_link.opened` | N | security |
| `share_link.revoked` | `rai.share_link.revoked` | N | security |
| `system.changed` | `rai.system.changed` | N | governance |
| `system.registered` | `rai.system.registered` | E | governance |
| `token.created` | `rai.token.created` | N | security |
| `token.revoked` | `rai.token.revoked` | N | security |
| `value.actual_confirmed` | `rai.value.actual_confirmed` | N | governance |
| `value.actual_recorded` | `rai.value.actual_reported` | E | governance |
| `value.rate_set` | `rai.value.rate_set` | N | governance |
| `vendor.assessment_completed` | `rai.vendor.assessment_completed` | N | governance |
| `vendor.assessment_started` | `rai.vendor.assessment_started` | N | governance |
| `vendor.changed` | `rai.vendor.changed` | N | governance |
| `vendor.created` | `rai.vendor.created` | N | governance |
| `vendor.decided` | `rai.vendor.decided` | N | governance |
| `vendor.use_recorded` | `rai.vendor.use_recorded` | N | governance |
| `webhook_target.created` | `rai.webhook_target.created` | N | governance |

Types the server emits today without an audit action of the same name (all kept): `rai.evidence.scan_result`, `rai.gate.changed`, `rai.incident.clock_warning`, `rai.incident.reported`, `rai.incident.updated`, `rai.policy.approved`, `rai.review.due`, `rai.review.overdue`, `rai.risk.above_tolerance`, `rai.scan.acknowledged`, `rai.scan.completed`, `rai.sections.changed`, `rai.system.drift_detected`.

## 5. Governance model events (new)

From governance-model.md: project approval, accountability, risk and control steps, and organisation-level records
that close the EU AI Act and NIST AI RMF gaps (coverage.md).

| Event type | Group | Required `data` | Evidence class |
|---|---|---|---|
| `rai.project.approval_requested` | approval | `system_id`, `gate` (G0), `risk_tier`, `rules_version`, `requested_by` | governance |
| `rai.project.approved` | approval | `system_id`, `approval_id`, `decision` (approved, conditional), `conditions[]`, `rules_version`, `expires`, `snapshot_sha256` | governance |
| `rai.project.rejected` | approval | `system_id`, `approval_id` or `screen_id`, `reason` | governance |
| `rai.project.approval_at_risk` | approval | `system_id`, `approval_id`, `causes[]` (event ids) | governance |
| `rai.project.approval_expired` | approval | `system_id`, `approval_id`, `expired_on` | governance |
| `rai.gate.readiness_changed` | approval | `system_id`, `gate`, `ready`, `blocking[]` (check id, reason, owner) | governance |
| `rai.approval_rules.approved` | approval | `version`, `sha256`, `approval_id`, `effective_from` | governance |
| `rai.condition.set` | approval | `condition_id`, `approval_id`, `owner`, `due`, `text_sha256` | governance |
| `rai.condition.met` | approval | `condition_id`, `closed_by`, `evidence[]` | governance |
| `rai.condition.overdue` | approval | `condition_id`, `owner`, `due` | governance |
| `rai.ownership.assigned` | accountability | `object` (type, id), `role` (accountable, responsible), `person`, `assigned_by` | governance |
| `rai.ownership.transferred` | accountability | `object`, `from_person`, `to_person`, `reason`, `accepted_by_new_owner` | governance |
| `rai.ownership.vacated` | accountability | `object`, `person`, `cause` (left, deactivated, role removed) | governance |
| `rai.delegation.granted` | accountability | `from_person`, `to_person`, `scope`, `valid_from`, `valid_to` | governance |
| `rai.delegation.expired` | accountability | `delegation_id` | governance |
| `rai.access.denied` | accountability | `action`, `object`, `actor`, `rule` (permission or separation of duties) | security |
| `rai.risk.assessed` | risk | `risk_id`, `inherent`, `residual`, `tolerance`, `assessor` | governance |
| `rai.risk.accepted` | risk | `risk_id`, `approval_id`, `accepted_by`, `residual`, `tolerance`, `expires` | governance |
| `rai.risk.closed` | risk | `risk_id`, `reason`, `closed_by` | governance |
| `rai.risk.proposed` | risk | `risk_id`, `source` (handover, scan, vendor, control failure), `source_ref` | governance |
| `rai.control.rule_changed` | control | `control_id`, `rule_version`, `sha256`, `changed_by`, `approval_id` | governance |
| `rai.control.observed` | control | `control_id`, `system_id`, `value`, `unit`, `evidence[]` (EvidenceRef), `code` (CodeRef), `observed_by` (Actor) | governance |
| `rai.control.evaluated` | control | `control_id`, `rule_version`, `system_id`, `verdict`, `expected`, `observed`, `evidence[]` (event id, sha256), `evaluated_at` | governance |
| `rai.control.status_changed` | control | `control_id`, `system_id`, `from`, `to` | governance |
| `rai.exception.granted` | control | `exception_id`, `control`, `approver`, `expires` | governance |
| `rai.exception.expired` | control | `exception_id`, `control` | governance |
| `rai.qms.procedure_approved` | organisation | `procedure` (design control, data management, resources, accountability, ...), `version`, `approval_id` | governance |
| `rai.literacy.training_completed` | organisation | `team` or `person`, `course`, `completed_on`, `system_ids[]` | governance |
| `rai.feedback.received` | organisation | `system_id` (optional), `channel`, `category`, `routed_to` (no personal data in the event) | operational |
| `rai.feedback.actioned` | organisation | `feedback_id`, `action`, `risk_id` (optional) | governance |
| `rai.corrective_action.taken` | organisation | `system_id`, `action` (withdraw, disable, recall, fix), `reason`, `informed[]` (distributors, deployers, authority) | governance |
| `rai.conformity.declared` | organisation | `system_id`, `procedure` (Art. 43), `declaration` (EvidenceRef), `ce_marking` | governance |
| `rai.registration.recorded` | organisation | `system_id`, `database` (EU database), `registration_number` | governance |
| `rai.provider.informed` | organisation | `system_id`, `provider`, `about` (risk, serious incident), `informed_on` | governance |

## 6. AI lifecycle events, exploration to production inference

`N` marks a new type, `E` one the RAI server already emits. The last group closes gaps found in coverage.md.

| `rai.usecase.screened` | N | both | `system_id`, `risk_tier`, `prohibited_hits[]`, `annex_iii[]`, `role`, `screened_by`, `screened_on` | governance |
| `rai.handover.ingested` | E | both | `system_id`, `handover_version`, `gates` | governance |
| `rai.system.registered` | E | both | `system_id`, `name`, `form` | governance |

**experiment**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.experiment.started` | N | both | `experiment_id`, `objective`, `owner`, `datasets[]` (DatasetRef) | operational |
| `rai.experiment.completed` | N | both | `experiment_id`, `outcome` (`promoted`, `dropped`), `metrics[]`, `candidate` (ModelRef or ConfigRef) | operational |
| `rai.experiment.failed` | N | both | `experiment_id`, `reason` | operational |
| `rai.dataset.accessed` | N | both | `dataset` (DatasetRef), `purpose`, `actor`, `legal_basis` | governance |

**data**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.dataset.registered` | N | both | `dataset` (DatasetRef), `role` (training, validation, testing, inference, knowledge base, fine-tuning, evaluation), `licence` | governance |
| `rai.contract.published` | N | both | `contract` (name, version, path, sha256), `breaking` | governance |
| `rai.data_quality.checked` | N | both | `dataset`, `suite`, `passed`, `checks_total`, `checks_failed[]`, `report` (EvidenceRef) | governance |
| `rai.data_bias.examined` | N | ML | `dataset`, `attributes_examined[]` (names only), `method`, `findings`, `report` | governance |
| `rai.data_pii.scanned` | N | both | `dataset`, `tool`, `findings_by_kind`, `action` (`none`, `masked`, `removed`, `blocked`) | governance |
| `rai.knowledge.indexed` | N | GenAI | `index`, `version`, `documents`, `sources[]`, `superseded_removed`, `access_rights_respected`, `embedding_model`, `pii_scan` (EvidenceRef) | governance |

**training**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.training.started` | N | ML, fine-tune | `run_id`, `code` (CodeRef), `datasets[]`, `params_sha256` | operational |
| `rai.training.completed` | N | ML, fine-tune | `run_id`, `model` (ModelRef), `metrics[]`, `duration_s`, `compute` (`accelerator_hours`, `flops` when known) | governance |
| `rai.training.failed` | N | ML, fine-tune | `run_id`, `reason` | operational |
| `rai.model.registered` | N | both | `model` (ModelRef), `run_id`, `datasets[]`, `signature`, `stage` | governance |
| `rai.prompt.released` | N | GenAI | `prompt_id`, `version`, `sha256`, `location`, `owner` | governance |
| `rai.config.hashed` | N | GenAI | `config` (ConfigRef) | governance |

**evaluation**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.evaluation.started` | N | both | `eval_id`, `target` (ModelRef or ConfigRef), `suite` | operational |
| `rai.evaluation.completed` | N | both | `eval_id`, `target`, `datasets[]`, `metrics[]`, `fairness[]` (GroupMetric), `passed`, `independence`, `report` | governance |
| `rai.evaluation.failed` | N | both | `eval_id`, `target`, `reason` | operational |
| `rai.evaluation.judge_calibrated` | N | GenAI | `judge_model`, `judge_version`, `human_agreement`, `sample_size` | governance |
| `rai.redteam.completed` | N | GenAI (ML high-risk) | `suite`, `target`, `findings_by_severity`, `open_high`, `report` | governance |
| `rai.robustness.tested` | N | ML | `target`, `checks[]` (name, passed, value) | governance |
| `rai.evaluation.accepted` | N | both | `eval_id`, `decision`, `approved_by`, `evidence_type`, `evidence` (EvidenceRef), `conditions` | governance |

**governance**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.gate.checked` | N | both | `system_id`, `gate`, `passed`, `missing[]` (input paths), `validator_version`, `ci_run_url` | governance |
| `rai.gate.changed` | E | both | `system_id`, `gate`, `complete` | governance |
| `rai.risk.created`, `.changed`, `.above_tolerance` | E | both | as today | governance |
| `rai.approval.recorded` | E (also accepted inbound) | both | as today | governance |
| `rai.policy.approved`, `.retired` | E | both | as today | governance |
| `rai.policy.decided` | N | both | `decision_id`, `package`, `bundle_revision`, `result` (`allow`, `deny`), `input_sha256`, `reasons[]` | operational (deny: governance) |
| `rai.exception.granted`, `rai.exception.expired` | N | both | `exception_id`, `control`, `approver`, `expires` | governance |
| `rai.review.due`, `.overdue`, `.completed` | E | both | as today | governance |

**release**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.build.completed` | N | both | `code`, `image_digest`, `sbom` (EvidenceRef), `scan` (`critical`, `high`), `signed` | governance |
| `rai.release.created` | N | both | `release`, `repos[]` (CodeRef), `models[]`, `config`, `manifest_sha256` | governance |
| `rai.deployment.completed` | N | both | `release`, `environment`, `strategy`, `traffic_percent`, `deployed` (ModelRef or ConfigRef as running), `script`, `actor` | governance |
| `rai.deployment.rolled_back` | N | both | `from_release`, `to_release`, `reason`, `actor` | governance |
| `rai.killswitch.tested` | N | both | `environment`, `result`, `time_to_stop_s`, `witnesses[]` | governance |
| `rai.killswitch.triggered` | N | both | `environment`, `reason`, `actor` | governance |
| `rai.config.integrity_checked` | N | GenAI | `expected_sha256`, `running_sha256`, `match` | governance |

**inference**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.inference.served` | N | both, sampled | `request_id`, `model` or `config`, `latency_ms`, `outcome` (class, score band or `answered`/`refused`), `explanation_given`, `ai_disclosed`, `human_review` | inference sample |
| `rai.inference.batch_scored` | N | ML | `job_id`, `model`, `input` (DatasetRef), `output` (DatasetRef), `rows`, `outcome_distribution` | operational |
| `rai.inference.window_summary` | N | both | `window_start`, `window_end`, `requests`, `errors`, `latency_p50_ms`, `latency_p95_ms`, `outcome_distribution`, `tokens_in`, `tokens_out`, `cost`, `guardrail_hits` | operational |
| `rai.guardrail.triggered` | N | GenAI | `guard` (`input`, `output`, `tool`), `rule`, `category`, `action` (`blocked`, `redacted`, `flagged`), `request_id` | operational |
| `rai.tool.invoked` | N | agentic | `agent`, `tool`, `mode` (`read`, `submit`, `write`), `impact`, `approval_required`, `approved_by`, `outcome`, `reversible`, `request_id` | operational (write or high impact: governance) |
| `rai.human.reviewed` | N | both | `request_id`, `reviewer` (Actor), `decision` (`confirmed`, `changed`, `rejected`), `seconds_spent` | governance |
| `rai.budget.exceeded` | N | GenAI | `budget`, `limit`, `value`, `action` | operational |

**monitoring**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.monitor.reported` | N | both | `signal`, `value`, `window`, `warning`, `critical` | operational |
| `rai.monitor.breached` | N | both | `signal`, `level` (`warning`, `critical`), `value`, `threshold`, `action_taken` | governance |
| `rai.model.drift_detected` | N | ML (and embeddings) | `kind` (`data`, `concept`, `prediction`), `feature`, `statistic`, `value`, `threshold` | governance |
| `rai.alert.fired` | N | both | `alert`, `severity`, `routed_to`, `acknowledged_by` | operational |
| `rai.system.drift_detected` | E | both | as today (declared versus registry state) | governance |
| `rai.value.actual_reported` | E | both | as today | governance |

**incident**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.error.occurred` | N | both, aggregated | `error_id` (catalogue UUID), `code`, `severity`, `count`, `window_start`, `window_end` | operational |
| `rai.incident.reported`, `.opened`, `.updated`, `.clock_warning`, `.closed` | E | both | as today | governance |
| `rai.incident.authority_notified` | N | both | `incident_id`, `authority`, `kind` (`general`, `widespread`, `death`), `notified_on`, `reference` | governance |

**change and retirement**

| Type | | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.change.requested` | N | both | `change_id`, `kind` (retrain, prompt, model swap, tool added, threshold), `regate` (gate or none), `requested_by` | governance |
| `rai.change.approved` | N | both | `change_id`, `approvers[]`, `decision` | governance |
| `rai.retirement.started` | N | both | `plan` (EvidenceRef), `last_day` | governance |
| `rai.data.deleted` | N | both | `what`, `location`, `method`, `certificate` (EvidenceRef) | governance |
| `rai.model.archived` | N | both | `model`, `archive_uri`, `retain_until` | governance |
| `rai.users.notified` | N | both | `audience`, `channel`, `notified_on` | governance |
| `rai.retirement.completed` | N | both | `system_id`, `completed_on` | governance |

**recorder (emitted by this system about itself)**

| Type | | Required `data` | Evidence class |
|---|---|---|---|
| `rai.evidence.recorded` | N | `segment_key`, `sha256`, `events`, `first_time`, `last_time`, `chain_seq`, `prev_sha256` | governance |
| `rai.evidence.anchored` | N | `date`, `chains[]` (head sha256), `merkle_root`, `audit_seq` | governance |
| `rai.evidence.uploaded`, `rai.evidence.scan_result` | E | as today | governance |

**Added for coverage**

| Type | Stage | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.marking.tested` | evaluation | GenAI | `method`, `sample_size`, `detection_rate`, `report` | governance |
| `rai.safety.tested` | evaluation | both | `scenarios`, `failures`, `fail_safe_behaviour`, `report` | governance |
| `rai.testset.documented` | evaluation | both | `dataset`, `purpose`, `tools[]`, `limitations` | governance |
| `rai.retention.observed` | release | both | `environment`, `store`, `retention_days` (as deployed) | governance |
| `rai.energy.reported` | monitoring | both | `window`, `kwh` or `accelerator_hours`, `region`, `method` | operational |
| `rai.oversight.trained` | governance | both | `system_id`, `overseer_role`, `course`, `authority_confirmed` | governance |

**Added for the SDK**

A step that has no typed event of its own (`with rai.step(...)`, `%%rai step`) emits these. A step named after a
domain that has typed events, such as `evaluation` or `redteam`, emits the typed events instead where they exist.

| Type | Stage | Apps | Required `data` | Evidence class |
|---|---|---|---|---|
| `rai.step.started` | experiment | both | `step_id`, `name` | operational |
| `rai.step.completed` | experiment | both | `step_id`, `name`, `duration_s` | operational |
| `rai.step.failed` | experiment | both | `step_id`, `name`, `duration_s`, `reason` | operational |

## 7. Counts

| Group | Types |
|---|---|
| Existing server types (kept as they are) | 28 |
| Handover: 38 section types, 3 row types, 12 action types | 53 |
| Server audit actions without an event today | 64 |
| Governance model (not already in the line above) | 32 |
| Lifecycle, exploration to retirement, platform and SDK steps | 63 |
| **New types in total** | **211** |
| **All types** | **239** |

Example payloads for every stage are in event-examples.md.
