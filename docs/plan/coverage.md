# Coverage: EU AI Act and NIST AI RMF

Generated from handover design 3.10.0: every field carries a `cover` list (AI Act and GDPR articles, NIST AI RMF
subcategories, ISO/IEC 42001 controls, best practices), so this file is a read of the design, not a hand-kept list.

**Short answer.** The form records evidence for 51 of the 72 NIST AI RMF subcategories and cites every EU AI Act
article that can apply to a system the company builds or uses. The plan reaches all 72 subcategories in three ways:

1. **Events turn claims into checks.** Retention comes from the deployed configuration, incident deadlines from the
   incident clock, marking from a test event, fairness from evaluation events. A control compares each with what the
   handover declared.
2. **Organisation-level records** in the RAI server (11 subcategories: quality management system, AI literacy,
   policies, decision teams, external feedback) emit events and are linked from every handover instead of being
   repeated in each one.
3. **Handover 3.11** (proposed, section 3) adds the 10 per-system items the form still lacks.

A coverage test in CI (phase 4) reads the design's cover codes, the control catalog and the event catalog, and fails
when a requirement has nothing that proves it. This is a working map prepared by engineering, not legal advice; legal
confirms which rows apply and the periods.

## 1. NIST AI RMF 1.0: all 72 subcategories

`In the form (3.10.0)` lists the handover sections whose fields cover the subcategory. **org** marks an
organisation-level record; **3.11** marks a proposed handover addition.

| Subcategory | What it asks | In the form (3.10.0) | Proven by |
|---|---|---|---|
| GOVERN 1.1 | Legal and regulatory requirements are understood, managed and documented | regulatory, governance | `rai.handover.regulatory_declared`, legal screen approval (E) |
| GOVERN 1.2 | Trustworthy AI characteristics are built into policies and practices | **none** | **org:** policy versions (E), `rai.policy.version_approved`; controls mapped to trustworthy characteristics |
| GOVERN 1.3 | The level of risk management activity follows the organisation's risk tolerance | **none** | **org:** risk matrix and tolerance (E); approval rules by tier, `rai.approval_rules.approved` |
| GOVERN 1.4 | The risk management process and its outcomes are set through transparent policies and controls | governance | `rai.policy.*`, `rai.control.rule_changed`, `rai.control.evaluated` |
| GOVERN 1.5 | Ongoing monitoring and periodic review are planned, with roles and frequency | project | `rai.review.due`, `rai.review.completed` |
| GOVERN 1.6 | AI systems are inventoried | project, governance | `rai.system.registered`, `rai.handover.project_declared` |
| GOVERN 1.7 | AI systems are decommissioned safely | decommission | `rai.handover.decommission_declared`, `rai.retirement.completed` |
| GOVERN 2.1 | Roles, responsibilities and lines of communication are documented | project, g1_signoff, governance, error_catalogue, g2_signoff, post_market_monitoring, g3_signoff | `rai.ownership.assigned`, sign-off events |
| GOVERN 2.2 | Staff and partners are trained to do their AI risk duties | oversight | `rai.literacy.training_completed`, `rai.oversight.trained` |
| GOVERN 2.3 | Executive leadership takes responsibility for AI risk decisions | **none** | **org:** QMS procedure for executive accountability, `rai.qms.procedure_approved`; G0 approvers by tier |
| GOVERN 3.1 | Decisions are informed by a diverse team | **none** | **org:** decision-team composition in the QMS; the G0 snapshot lists who took part (roles only) |
| GOVERN 3.2 | Roles for human-AI configurations and oversight are defined | **none** | **org:** `config/raci.yaml`; `rai.ownership.assigned`, `rai.delegation.granted` |
| GOVERN 4.1 | A culture of critical thinking and safety first | **none** | **org:** QMS procedure, `rai.literacy.training_completed`, `rai.access.denied` trends |
| GOVERN 4.2 | Teams document and communicate risks and impacts | **none** | **org:** the risk register events (`rai.risk.*`) are the record of documenting and communicating risk |
| GOVERN 4.3 | Testing, incident identification and information sharing practices | automation, incident | incident, scan and red-team events |
| GOVERN 5.1 | Feedback from outside the team is collected and used | oversight, post_market_monitoring | `rai.feedback.received` |
| GOVERN 5.2 | Adjudicated feedback is fed back into system design | **none** | **org:** `rai.feedback.actioned`, linked to risks and changes |
| GOVERN 6.1 | Third-party risks are covered by policies | regulatory, third_party, provider | vendor events, `rai.handover.third_party_declared` |
| GOVERN 6.2 | Contingency processes for third-party failures | third_party, provider | vendor assessments, `rai.handover.third_party_declared` (exit plans) |
| MAP 1.1 | Intended purpose, context, users and laws are understood | project, purpose, regulatory, low_level_design, governance | `rai.handover.purpose_declared`, `rai.handover.regulatory_declared` |
| MAP 1.2 | Context setting involves interdisciplinary participants | **none** | **3.11:** context-setting participants by role, in the G0 snapshot |
| MAP 1.3 | The organisation's mission and goals for AI are documented | **none** | **org:** QMS record of the organisation's mission and goals for AI |
| MAP 1.4 | Business value is defined | business_value | `rai.value.snapshot_recorded` |
| MAP 1.5 | Risk tolerances are set and documented | risks | `rai.risk.assessed` |
| MAP 1.6 | System requirements are gathered from the people concerned | **none** | **3.11:** requirement sources (who asked for what) |
| MAP 2.1 | Tasks and methods are defined | model, purpose, agents, tools | `rai.handover.model_declared`, `rai.handover.agents_declared` |
| MAP 2.2 | Knowledge limits and how humans oversee outputs are documented | solution_architecture, contracts, low_level_design, data, risks, architecture, changes, config, agents, tools | architecture and design section events |
| MAP 2.3 | Scientific integrity and test, evaluation, verification and validation (TEVV) are documented | regulatory, low_level_design, data, model, evaluation, provider, knowledge | data, model and knowledge section events; `rai.evaluation.completed` |
| MAP 3.1 | Benefits are examined | business_value | `rai.value.snapshot_recorded` |
| MAP 3.2 | Costs, including non-monetary ones, are examined | purpose, business_value, architecture | `rai.value.snapshot_recorded`, `rai.inference.window_summary` (cost) |
| MAP 3.3 | The application scope is specified | purpose, service, project | `rai.handover.purpose_declared` |
| MAP 3.4 | Operator proficiency is defined and checked | oversight | `rai.oversight.trained` |
| MAP 3.5 | Human oversight processes are defined | purpose, regulatory, oversight, tools | `rai.handover.oversight_declared`, `rai.human.reviewed` |
| MAP 4.1 | Legal risks of components, including third-party data and software, are mapped | regulatory, model, third_party, architecture, provider, knowledge | regulatory, third-party, provider and knowledge section events |
| MAP 4.2 | Internal risk controls for each component are identified | **none** | **3.11:** `component` column on the controls table; control rules per component |
| MAP 5.1 | Likelihood and size of impacts are identified | purpose, regulatory, risks | `rai.risk.assessed` |
| MAP 5.2 | Regular engagement with affected people and feedback routes | **none** | **3.11:** feedback routes for affected people; `rai.feedback.received` |
| MEASURE 1.1 | Methods and metrics for the main risks are chosen | model, evaluation, risks, metric_acceptance | `rai.control.rule_changed` |
| MEASURE 1.2 | Metrics and controls are regularly reviewed | **none** | **org:** review plan `control_evidence` (E), `rai.control.rule_changed` |
| MEASURE 1.3 | Independent assessors are involved | evaluation, governance, security | `rai.evaluation.completed` (`independence`), `rai.redteam.completed` |
| MEASURE 2.1 | Test sets, metrics and tools are documented | data, evaluation | `rai.testset.documented` |
| MEASURE 2.2 | Evaluations with people meet requirements | **none** | **3.11:** human-subject evaluation approval; `rai.approval.recorded` |
| MEASURE 2.3 | Performance is measured in conditions like deployment | purpose, evaluation, release | `rai.evaluation.completed` |
| MEASURE 2.4 | Behaviour is monitored in production | architecture, logging, monitoring, oversight | `rai.monitor.*`, `rai.inference.window_summary` |
| MEASURE 2.5 | Validity and reliability are shown | model, evaluation | `rai.evaluation.completed`, `rai.robustness.tested` |
| MEASURE 2.6 | Safety risks are evaluated, with limits and fail-safe behaviour | evaluation, architecture, agents | `rai.safety.tested`, `rai.killswitch.tested` |
| MEASURE 2.7 | Security and resilience are evaluated | security, tools, runtime_controls | `rai.redteam.completed`, `rai.build.completed`, scan events |
| MEASURE 2.8 | Transparency and accountability risks are examined | regulatory, governance, logging | `rai.inference.served` (`ai_disclosed`, `explanation_given`), `rai.marking.tested` |
| MEASURE 2.9 | The model is explained, validated and documented | regulatory, model, evaluation, governance | `rai.handover.document_generated` (model card), `rai.model.registered` |
| MEASURE 2.10 | Privacy risk is examined | regulatory, data, evaluation, logging, agents, tools | `rai.data_pii.scanned`, DPIA register (E) |
| MEASURE 2.11 | Fairness and bias are evaluated | data, model, evaluation, governance | `rai.evaluation.completed` (`fairness[]`), `rai.data_bias.examined` |
| MEASURE 2.12 | Environmental impact is assessed | **none** | **3.11:** environmental impact (compute, energy); `rai.energy.reported` |
| MEASURE 2.13 | The test metrics themselves are checked for effectiveness | evaluation | `rai.evaluation.judge_calibrated`, `rai.evaluation.completed` |
| MEASURE 3.1 | Existing, unexpected and emerging risks are tracked | post_market_monitoring | `rai.risk.proposed`, `rai.monitor.breached` |
| MEASURE 3.2 | Risks that are hard to measure are tracked | **none** | **3.11:** `measurability` column on the risks table |
| MEASURE 3.3 | Feedback routes for users and affected communities exist | oversight, post_market_monitoring | `rai.feedback.received` |
| MEASURE 4.1 | Measurement is tied to the deployment context with domain experts | **none** | **3.11:** domain experts in evaluation; `rai.evaluation.accepted` |
| MEASURE 4.2 | Measurement results are checked with domain experts and users | metric_acceptance | `rai.evaluation.accepted`, `rai.feedback.actioned` |
| MEASURE 4.3 | Improvements and declines are found with feedback | **none** | **org:** `rai.monitor.reported` trends, `rai.feedback.received` across systems |
| MANAGE 1.1 | It is decided whether the system meets its purpose and should go ahead | metric_acceptance, governance, release, g2_signoff | `rai.project.approved` (G0), gate events |
| MANAGE 1.2 | Treatment of risks is prioritised | risks | `rai.risk.assessed` |
| MANAGE 1.3 | Responses to high-priority risks are documented | data, risks, controls, security | `rai.risk.assessed`, control links |
| MANAGE 1.4 | Remaining negative risks are documented | risks, governance | `rai.risk.accepted` |
| MANAGE 2.1 | Resources are planned, and non-AI alternatives considered | **none** | **3.11:** non-AI alternative considered, in the G0 snapshot |
| MANAGE 2.2 | The system's value is sustained | business_value | `rai.value.actual_reported` (E) |
| MANAGE 2.3 | There are procedures for risks no one predicted | **none** | **3.11:** procedure for risks no one predicted; `rai.risk.proposed` from incidents |
| MANAGE 2.4 | Systems can be superseded, disengaged or deactivated | oversight, architecture, release, decommission, provider, tools, runtime_controls | `rai.killswitch.tested`, `rai.killswitch.triggered`, `rai.deployment.rolled_back` |
| MANAGE 3.1 | Third-party risks are monitored and controlled | third_party, service | vendor events, `rai.handover.third_party_declared` |
| MANAGE 3.2 | Pre-trained models are monitored | third_party, provider | `rai.model.drift_detected`, `rai.handover.provider_declared` |
| MANAGE 4.1 | Post-deployment monitoring plans are carried out | monitoring, service, alerts, post_market_monitoring | `rai.monitor.*`, `rai.handover.post_market_monitoring_declared` |
| MANAGE 4.2 | Continual improvement is measured | model, changes | `rai.change.*`, `rai.feedback.actioned` |
| MANAGE 4.3 | Incidents and errors are communicated | regulatory, error_catalogue, incident | `rai.incident.*`, `rai.error.occurred` |

In the form today: 51 of 72. Organisation records: 11. Proposed for 3.11: 10. Total with this plan: 72 of 72.

## 2. EU AI Act obligations

`Fields` counts the handover fields that cite the article in their cover list; the sections are where they sit.

| Article | Obligation | Applies to | Fields | Sections | Events with this plan |
|---|---|---|---|---|---|
| Art. 4 | AI literacy of staff | all | 1 | oversight | `rai.literacy.training_completed`; organisation record |
| Art. 5 | Prohibited practices | all | 1 | regulatory | G0 stops on a hit (`rai.project.rejected`) |
| Art. 6, Annex I, III | High-risk classification and the Art. 6(3) exemption | all | 10 | purpose, regulatory | tier in the G0 snapshot; `rai.system.changed` |
| Art. 9 | Risk management system | provider (high) | 3 | purpose, risks | G0, risk events, ownership events, control verdicts |
| Art. 10, 4a | Data and data governance | provider (high) | 11 | data, evaluation | data-stage events; data quality, bias and PII controls |
| Art. 11, Annex IV | Technical documentation | provider (high) | 4 | changes, governance | `rai.handover.document_generated` |
| Art. 12 | Automatic logging | provider (high) | 1 | logging | the event store itself; `rai.retention.observed` |
| Art. 13 | Transparency and instructions for use | provider (high) | 5 | governance, purpose | `rai.handover.document_generated` |
| Art. 14 | Human oversight | provider (high) | 7 | oversight, release, tools | `rai.human.reviewed`, `rai.oversight.trained` |
| Art. 15 | Accuracy, robustness, cybersecurity | provider (high) | 5 | architecture, evaluation, model | evaluation, robustness, red-team and scan events and controls |
| Art. 17 | Quality management system | provider (high) | 1 | governance | organisation QMS record, `rai.qms.procedure_approved` |
| Art. 18 | Keep documentation 10 years | provider (high) | 1 | governance | evidence class `governance` kept 10 years |
| Art. 19 | Keep logs at least 6 months | provider (high) | 1 | logging | control on `rai.retention.observed` against the declared days |
| Art. 20 | Corrective actions and duty of information | provider (high) | 1 | incident | `rai.corrective_action.taken` |
| Art. 22 | Authorised representative | provider outside the EU | 2 | governance | organisation record |
| Art. 25 | Responsibilities along the value chain | all | 2 | regulatory | vendor events, `rai.handover.third_party_declared` |
| Art. 26 | Deployer obligations | deployer (high) | 7 | logging, oversight, regulatory | monitoring events, `rai.provider.informed`, `rai.oversight.trained` |
| Art. 27 | Fundamental rights impact assessment | deployer (some) | 5 | regulatory | FRIA register (E), `rai.handover.regulatory_declared` (FRIA elements) |
| Art. 40, 41 | Harmonised standards and common specifications | provider (high) | 1 | governance | `rai.conformity.declared` (standards applied) |
| Art. 43, 44 | Conformity assessment and certificates | provider (high) | 5 | changes, governance | `rai.conformity.declared` |
| Art. 47, 48, Annex V | EU declaration of conformity, CE marking | provider (high) | 3 | governance | `rai.conformity.declared` |
| Art. 49, 71, Annex VIII | Registration in the EU database | provider, some deployers | 6 | governance, regulatory | `rai.registration.recorded` |
| Art. 50 | Transparency for certain AI systems, marking | provider, deployer | 6 | regulatory | `rai.marking.tested`; control on detection rate |
| Art. 53, 55 | General-purpose AI model duties | GPAI provider | 4 | provider, regulatory | `rai.training.completed` (`compute`) |
| Art. 57, 60 | Sandboxes and real-world testing | provider | 1 | release | `rai.release.*` with the test plan reference |
| Art. 72 | Post-market monitoring plan | provider (high) | 4 | post_market_monitoring | `rai.handover.post_market_monitoring_declared`, monitoring events |
| Art. 73 | Serious incident reporting deadlines | provider (high) | 4 | incident, regulatory | incident clock (E), `rai.incident.authority_notified` |
| Art. 79 | Procedure for systems presenting a risk | provider (high) | 1 | regulatory | `rai.incident.*`, `rai.corrective_action.taken` |
| Art. 86 | Right to an explanation | deployer (high) | 1 | regulatory | `rai.inference.served` (`explanation_given`) |

Which rows apply to a system comes from its AI Act role (provider, deployer, both) and risk tier, as the server's
framework file does with `applies_when`. Articles 2 and 3 (scope and definitions) are cited by the project and
regulatory fields that set the role and geography.

## 3. Proposed handover 3.11

Per-system items still missing after 3.10. Nothing changes in the form until approved; each becomes a design change
(`rai.handover.design_changed`) and regenerates the input classes and section schemas.

| NIST subcategory | Addition |
|---|---|
| MAP 1.2 | context-setting participants by role, in the G0 snapshot |
| MAP 1.6 | requirement sources (who asked for what) |
| MAP 4.2 | `component` column on the controls table; control rules per component |
| MAP 5.2 | feedback routes for affected people; `rai.feedback.received` |
| MEASURE 2.2 | human-subject evaluation approval; `rai.approval.recorded` |
| MEASURE 2.12 | environmental impact (compute, energy); `rai.energy.reported` |
| MEASURE 3.2 | `measurability` column on the risks table |
| MEASURE 4.1 | domain experts in evaluation; `rai.evaluation.accepted` |
| MANAGE 2.1 | non-AI alternative considered, in the G0 snapshot |
| MANAGE 2.3 | procedure for risks no one predicted; `rai.risk.proposed` from incidents |

## 4. Kept in the RAI server, linked from each handover

| Record | Covers | Events |
|---|---|---|
| Quality management system procedures | EU AI Act Art. 17; GOVERN 2.3, 4.1; MAP 1.3; ISO/IEC 42001 clauses 4 to 10 | `rai.qms.procedure_approved` |
| AI literacy programme and records | Art. 4; GOVERN 2.2, 4.1 | `rai.literacy.training_completed` |
| Policies | GOVERN 1.2, 1.4 | `rai.policy.*` (E records) |
| Risk appetite and approval rules | GOVERN 1.3; MAP 1.5 | `rai.approval_rules.approved` |
| Decision-team composition, RACI | GOVERN 3.1, 3.2 | `rai.ownership.*` |
| Risk register as the communication record | GOVERN 4.2 | `rai.risk.*` |
| External feedback programme | GOVERN 5.1, 5.2; MEASURE 3.3, 4.3 | `rai.feedback.received`, `rai.feedback.actioned` |
| Control-rule reviews | MEASURE 1.2 | `rai.control.rule_changed`, review events |
