# Handover inputs as classes

Generated from handover design 3.10.0. Every input of the form, with the class attribute the object model gives it
(architecture.md 5), its Python type, when it is required, and what it covers (the field's `cover` list: AI Act
articles as `AIA`, GDPR, NIST AI RMF subcategories, ISO/IEC 42001 controls as `ISO`, and best practices as `BP`).
The same cover list goes into each generated class as `__cover__` per attribute and into the section's JSON Schema
as `x-cover`, so an event, a stored evidence segment and a tooltip all name the same requirement.

Totals: 38 section classes, 270 section inputs, 31 row classes with 255 columns.
Enums are named `<Section><Field>`; row classes `<Section><Table>Row`; chain steps `<Owner><Field>Step`.

## Project card · `ProjectSection`

Section id `project`, gate G1, forms ml, genai. Event `rai.handover.project_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `project.system_id` | System ID (generated) | `SystemId` | yes | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.name` | System name | `str` | yes | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.repo_id` | Repository system ID | `str` | no | GOVERN 1.6, ISO A.4.2, BP vcs |
| `project.description` | Description | `Markdown` | no | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.version` | Version | `str` | yes | GOVERN 1.6, ISO A.4.2, BP semver |
| `project.lifecycle_stage` | Lifecycle stage | `ProjectLifecycleStage` | yes | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.record_status` | Status of this record | `ProjectRecordStatus` | yes | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.config_sha256` | Config hash (model + prompts + tools + index + guardrails) | `str` | no | GOVERN 1.6, ISO A.4.2, BP mlops |
| `project.business_owner` | Business owner | `str` | yes | GOVERN 2.1, ISO A.3.2, BP raci |
| `project.ds_owner` | Data science / AI owner | `str` | yes | GOVERN 2.1, ISO A.3.2, BP raci |
| `project.eng_owner` | Engineering owner | `str` | yes | GOVERN 2.1, ISO A.3.2, BP raci |
| `project.support_owner` | Support owner | `str` | no | GOVERN 2.1, ISO A.3.2, BP raci |
| `project.governance_contact` | Risk owner (AI governance contact) | `str` | yes | GOVERN 2.1, ISO A.3.2, BP raci |
| `project.repo_url` | Repository URL | `Url` | no | GOVERN 1.6, ISO A.4.2, BP vcs |
| `project.channels` | Channels (web chat, app, internal tool, API, batch) | `str` | no | MAP 3.3, ISO A.4.2, BP inventory |
| `project.go_live` | Target go-live date | `date` | no | GOVERN 1.6, ISO A.4.2, BP inventory |
| `project.geographies` | Where it is used (countries, comma separated) | `str` | no | AIA 2, MAP 1.1, ISO A.4.2, BP inventory |
| `project.review_last` | Record last reviewed on | `date` | no | GOVERN 1.5, ISO A.4.2, BP inventory |
| `project.review_next` | Next review due | `date` | yes | GOVERN 1.5, ISO A.4.2, BP inventory |
| `project.reviewers` | Reviewers (comma separated) | `str` | no | GOVERN 1.5, ISO A.3.2, BP inventory |
| `project.repo_passthrough` | Repository settings kept from import | `str` | no | GOVERN 1.6, ISO A.4.2, BP vcs |

## Purpose and use · `PurposeSection`

Section id `purpose`, gate G1, forms ml, genai. Event `rai.handover.purpose_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `purpose.intended_purpose` | Intended purpose (what decision it supports, for whom) | `Markdown` | yes | AIA 6, AIA 13, MAP 1.1, ISO A.9.4 |
| `purpose.intended_uses` | Intended uses, each with evidence that the system is fit for it | `list[PurposeIntendedUsesRow]` | yes | MS A1, MS A3, MAP 1.1, MEASURE 2.3, ISO A.9.4 |
| `purpose.stakeholders` | Stakeholders: who benefits and who could be harmed | `list[PurposeStakeholdersRow]` | yes | MS A1, MAP 5.1, ISO A.5.4 |
| `purpose.error_impact` | What each kind of error costs, and whom | `list[PurposeErrorImpactRow]` | yes | MS A1, MAP 5.1, MAP 3.2, ISO A.5.4 |
| `purpose.pattern` | Pattern | `frozenset[PurposePattern]` | yes | MAP 2.1, ISO A.9.4 |
| `purpose.interacts_with` | Who interacts with it | `frozenset[PurposeInteractsWith]` | yes | MAP 1.1, ISO A.9.4 |
| `purpose.output_users` | Users of the output (team / system) | `str` | yes | MAP 1.1, ISO A.9.4 |
| `purpose.affected_people` | People affected by the output | `str` | yes | MAP 1.1, ISO A.5.4 |
| `purpose.decision_type` | Decision type | `PurposeDecisionType` | yes | MAP 1.1, MAP 3.5, ISO A.9.4 |
| `purpose.significant_effect` | Legal or similarly significant effect on a person (credit, contract, price, job, access)? | `PurposeSignificantEffect` | yes | GDPR 22, MAP 5.1, ISO A.5.4 |
| `purpose.tech_readiness` | Technology readiness for this task | `PurposeTechReadiness` | yes | MS A1, MAP 1.1, ISO A.9.4 |
| `purpose.task_complexity` | Task complexity | `PurposeTaskComplexity` | yes | MS A1, MAP 1.1, ISO A.9.4 |
| `purpose.deployment_complexity` | Deployment environment | `PurposeDeploymentComplexity` | yes | MS A1, MAP 1.1, ISO A.9.4 |
| `purpose.languages` | Supported languages | `str` | no | MAP 3.3, ISO A.9.4 |
| `purpose.out_of_scope` | Out-of-scope uses (must refuse / never be used for) | `Markdown` | no | AIA 9(2)(b), AIA 13(3)(b)(iii), MAP 3.3, ISO A.9.4 |

Row class `PurposeIntendedUsesRow` for `purpose.intended_uses`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `use` | Intended use (short name) | `str` | yes |
| `users` | Who uses it | `str` | yes |
| `task` | For what task or decision | `str` | yes |
| `context` | Where / in what setting | `str` | no |
| `fitness_evidence` | Evidence it is fit for this use (metric, run or report) | `str` | yes |

Row class `PurposeStakeholdersRow` for `purpose.stakeholders`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `stakeholder` | Stakeholder (person, group or role) | `str` | yes |
| `type` | Type | `PurposeStakeholdersType` | yes |
| `intended_use` | Intended use | `str` | no |
| `benefits` | Potential benefits | `str` | yes |
| `harms` | Potential harms | `str` | yes |
| `mitigation` | How the harm is reduced | `str` | no |
| `risk` | Risk register ID (if tracked there) | `str` | no |

Row class `PurposeErrorImpactRow` for `purpose.error_impact`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `error_type` | Error type | `PurposeErrorImpactErrorType \| str` | yes |
| `meaning` | What it means here | `str` | yes |
| `who_is_harmed` | Who is harmed | `str` | yes |
| `harm` | The harm | `str` | yes |
| `mitigation` | How it is reduced or caught | `str` | no |

## Business value · `BusinessValueSection`

Section id `business_value`, gate G1, forms ml, genai. Event `rai.handover.business_value_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `business_value.value_type` | Type of value | `BusinessValueValueType` | yes | MAP 1.4, BP benefits |
| `business_value.expected_annual_value` | Expected annual value (number only) | `Decimal` | yes | MAP 1.4, BP benefits |
| `business_value.currency` | Currency | `BusinessValueCurrency \| str` | yes | MAP 1.4, BP benefits |
| `business_value.confidence` | Confidence in the estimate | `BusinessValueConfidence` | yes | MAP 1.4, BP benefits |
| `business_value.assumptions` | Assumptions behind the estimate | `Markdown` | yes | MAP 3.1, BP benefits |
| `business_value.kpis` | KPIs (each one measured by a named job, not by opinion) | `list[BusinessValueKpisRow]` | yes | MAP 1.4, MANAGE 2.2, BP benefits |
| `business_value.value_job_url` | Value-measurement job URL (computes realised value) | `Url` | yes | MANAGE 2.2, BP benefits |
| `business_value.value_start_date` | Value expected from | `date` | no | MAP 1.4, BP benefits |
| `business_value.dashboard_ref` | Board dashboard entry (URL) | `Url` | no | MANAGE 2.2, BP benefits |

Row class `BusinessValueKpisRow` for `business_value.kpis`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `kpi` | KPI | `str` | yes |
| `unit` | Unit | `str` | yes |
| `baseline` | Baseline | `Decimal` | yes |
| `target` | Target | `Decimal` | yes |
| `direction` | Direction | `BusinessValueKpisDirection` | yes |
| `method` | Measured by | `BusinessValueKpisMethod \| str` | yes |
| `measurement_url` | Measurement job / query URL | `Url` | yes |
| `frequency` | Refresh | `BusinessValueKpisFrequency \| str` | yes |
| `owner` | KPI owner | `str` | yes |

## Regulatory screening · `RegulatorySection`

Section id `regulatory`, gate G1, forms ml, genai. Event `rai.handover.regulatory_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `regulatory.prohibited_screen` | Prohibited-practice screen — any tick other than 'None' stops the project | `frozenset[RegulatoryProhibitedScreen]` | yes | AIA 5(1)(a)-(h), (ba), (bb), GOVERN 1.1, ISO A.5.2 |
| `regulatory.annex_i_product` | Safety component of a product under Annex I EU law (machinery, toys, medical devices, vehicles...)? | `RegulatoryAnnexIProduct` | yes | AIA 6(1), AIA Annex I, GOVERN 1.1, ISO A.5.2 |
| `regulatory.annex_iii` | High-risk screen — purpose in an Annex III area? | `frozenset[RegulatoryAnnexIii]` | yes | AIA 6, AIA Annex III, GOVERN 1.1, ISO A.5.2 |
| `regulatory.annex_iii_points` | Annex III use case (by point) | `frozenset[RegulatoryAnnexIiiPoints]` | no | AIA Annex III 1 to 8, GOVERN 1.1, ISO A.5.2 |
| `regulatory.art6_3_exemption` | Annex III area ticked but not high-risk: which Art. 6(3) condition applies? | `RegulatoryArt63Exemption` | no | AIA 6(3), AIA 6(4), GOVERN 1.1, ISO A.5.2 |
| `regulatory.art6_3_decided_by` | Art. 6(3) assessment confirmed by | `str` | when `art6_3_exemption` is "Narrow procedural task" or "Improves the result of a completed human activity" or "Detects decision patterns without replacing human assessment" or "Preparatory task to an assessment" | AIA 6(4), GOVERN 1.1, ISO A.5.2 |
| `regulatory.art6_3_record` | Art. 6(4) assessment record and Art. 49(2) registration reference | `str` | when `art6_3_exemption` is "Narrow procedural task" or "Improves the result of a completed human activity" or "Detects decision patterns without replacing human assessment" or "Preparatory task to an assessment" | AIA 6(4), AIA 49(2), GOVERN 1.1, ISO A.5.2 |
| `regulatory.sensitive_use` | Sensitive-use screen: could the system have any of these effects? | `frozenset[RegulatorySensitiveUse]` | yes | MS A2, MAP 5.1, ISO A.5.5 |
| `regulatory.sensitive_use_review` | Sensitive-use review reference (needed when any effect above is ticked) | `str` | no | MS A2, GOVERN 1.1, ISO A.5.3 |
| `regulatory.profiling` | Profiles natural persons? | `RegulatoryProfiling` | yes | AIA 6(3), GOVERN 1.1, ISO A.5.2 |
| `regulatory.risk_tier` | Proposed risk tier | `RegulatoryRiskTier` | yes | AIA 6, GOVERN 1.1, MAP 5.1, ISO A.5.2 |
| `regulatory.risk_tier_basis` | Why this risk tier | `Markdown` | yes | AIA 6, MAP 5.1, ISO A.5.3 |
| `regulatory.role` | Our role | `RegulatoryRole` | yes | AIA 3(3), AIA 3(4), AIA 25, GOVERN 6.1, ISO A.10.2 |
| `regulatory.value_chain` | Do we put our name or trademark on a vendor's high-risk system, change it substantially, or change its purpose so it becomes high-risk? | `RegulatoryValueChain` | when `role` is "Deployer (vendor product)" or "Provider and deployer" | AIA 25(1), GOVERN 1.1, ISO A.10.2 |
| `regulatory.public_service` | Are we a public authority, or a private entity providing public services? | `RegulatoryPublicService` | no | AIA 27(1), AIA 49(3), GOVERN 1.1, ISO A.5.5 |
| `regulatory.provider_ifu_url` | Provider's instructions for use that we follow | `Url` | no | AIA 26(1), MAP 4.1, ISO A.9.2 |
| `regulatory.input_data_control` | Input data we control: how we keep it relevant and representative | `Markdown` | no | AIA 26(4), MAP 2.3, ISO A.7.4 |
| `regulatory.provider_informed_route` | How we tell the provider and the authority about a risk, and suspend use | `str` | no | AIA 26(5), AIA 73, AIA 79(1), MANAGE 4.3, ISO A.8.3 |
| `regulatory.workers_informed` | Workers and their representatives informed before use at work | `RegulatoryWorkersInformed` | no | AIA 26(7), MEASURE 2.8, ISO A.8.5 |
| `regulatory.affected_people_informed` | People subject to its decisions are told a high-risk AI system is used | `RegulatoryAffectedPeopleInformed` | no | AIA 26(11), MEASURE 2.8, ISO A.8.5 |
| `regulatory.explanation_route` | How a person can get an explanation of a decision | `str` | no | AIA 86, GDPR 22(3), MEASURE 2.9, MEASURE 2.8, ISO A.8.5 |
| `regulatory.gpai_status` | GPAI status | `RegulatoryGpaiStatus` | yes | AIA 53, MAP 4.1, ISO A.10.3 |
| `regulatory.placed_on_market` | When this generative system was first placed on the market or put into service | `RegulatoryPlacedOnMarket` | yes | EU 2026/1744, AIA 50, GOVERN 1.1, ISO A.5.2 |
| `regulatory.finetune_ratio` | Fine-tuning compute ratio vs base model (legal review if approaching 1/3) | `str` | when `gpai_status` is "We fine-tune (compute ratio documented)" | AIA 53, MAP 4.1, ISO A.5.2 |
| `regulatory.disclosure` | AI disclosure at first interaction | `RegulatoryDisclosure` | yes | AIA 50(1), MEASURE 2.8, ISO A.8.2 |
| `regulatory.marking` | Machine-readable marking of generated content (audio, image, video and text) | `RegulatoryMarking` | yes | AIA 50(2), MEASURE 2.8, ISO A.8.2 |
| `regulatory.marking_method` | Marking method, or why the exemption applies | `str` | when `marking` is "Yes" or "Planned before go-live" or "Exempt — assistive or standard editing only" | AIA 50(2), MEASURE 2.8, ISO A.5.2 |
| `regulatory.art50_3_notice` | Emotion recognition or biometric categorisation: are the people exposed informed? | `RegulatoryArt503Notice` | yes | AIA 50(3), MEASURE 2.8, ISO A.8.2 |
| `regulatory.art50_4_label` | Deepfakes and AI-written public-interest text are labelled as AI-generated | `RegulatoryArt504Label` | yes | AIA 50(4), MEASURE 2.8, ISO A.8.2 |
| `regulatory.personal_data` | Personal data used (training, prompts, knowledge base, memory, logs)? | `RegulatoryPersonalData` | yes | GDPR 35, MEASURE 2.10, ISO A.7.2 |
| `regulatory.dpia_ref` | DPIA reference or URL | `str` | when `personal_data` is "Yes" | GDPR 35, MEASURE 2.10, ISO A.5.3 |
| `regulatory.art22_basis` | Art. 22 basis if fully automated with significant effect | `RegulatoryArt22Basis` | no | GDPR 22, MEASURE 2.10, MAP 3.5, ISO A.5.2 |
| `regulatory.fria` | Fundamental-rights impact assessment needed? | `RegulatoryFria` | yes | AIA 27, MAP 5.1, ISO A.5.4 |
| `regulatory.fria_ref` | FRIA reference or URL | `str` | when `fria` is "Yes" | AIA 27(1), MAP 5.1, ISO A.5.3 |
| `regulatory.fria_elements` | FRIA covers | `frozenset[RegulatoryFriaElements]` | when `fria` is "Yes" | AIA 27(1)(a)-(f), MAP 5.1, ISO A.5.4, ISO A.5.5 |
| `regulatory.fria_notified_on` | Date the market surveillance authority was told the FRIA results | `date` | when `fria` is "Yes" | AIA 27(3), GOVERN 1.1, ISO A.8.3 |
| `regulatory.legal_screen_by` | Legal / governance screen signed by | `str` | yes | GOVERN 1.1, ISO A.3.2 |
| `regulatory.legal_screen_date` | Screen date | `date` | yes | GOVERN 1.1, ISO A.5.2 |
| `regulatory.frameworks` | Frameworks this system is mapped to | `frozenset[RegulatoryFrameworks]` | no | GOVERN 1.1, ISO A.2.3 |

## Solution architecture · `SolutionArchitectureSection`

Section id `solution_architecture`, gate G1, forms ml, genai. Event `rai.handover.solution_architecture_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `solution_architecture.overview` | Where the model or agent sits in the wider system | `Markdown` | yes | MAP 2.2, ISO A.6.2.3, BP c4 |
| `solution_architecture.layers` | Layers of the system (top layer first) | `list[SolutionArchitectureLayersRow]` | yes | MAP 2.2, ISO A.6.2.3, BP c4 |
| `solution_architecture.design_doc_url` | Detailed design document URL | `Url` | no | MAP 2.2, ISO A.6.2.3, ISO A.6.2.7, BP c4 |

Row class `SolutionArchitectureLayersRow` for `solution_architecture.layers`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `layer` | Layer | `str` | yes |
| `components` | Components in this layer (comma separated) | `str` | yes |
| `ai_components` | Which of them are the AI part | `str` | no |
| `notes` | Notes | `str` | no |

## Data contracts · `ContractsSection`

Section id `contracts`, gate G1, forms ml, genai. Event `rai.handover.contracts_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `contracts.inputs` | Input data contracts (upload the contract files; one per source) | `list[ContractRef]` | yes | MAP 2.2, ISO A.7.2, ISO A.7.5, BP odcs |
| `contracts.features` | Feature contracts (the feature list the model consumes) | `list[ContractRef]` | no | MAP 2.2, ISO A.7.2, ISO A.7.5, BP odcs |
| `contracts.output` | Output data contract (what the model / assistant emits to consumers) | `ContractRef` | yes | MAP 2.2, ISO A.7.2, ISO A.7.5, BP odcs |

## Low-level design · `LowLevelDesignSection`

Section id `low_level_design`, gate G1, forms ml, genai. Event `rai.handover.low_level_design_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `low_level_design.inputs_summary` | What goes in | `Markdown` | yes | MAP 2.2, ISO A.6.2.3 |
| `low_level_design.outputs_summary` | What comes out | `Markdown` | yes | MAP 2.2, ISO A.6.2.3 |
| `low_level_design.sources` | Sources and sinks (each one linked to its data contract) | `list[LowLevelDesignSourcesRow]` | yes | MAP 2.2, ISO A.7.5, BP odcs |
| `low_level_design.workflow` | Workflow, step by step | `list[LowLevelDesignWorkflowRow]` | yes | MAP 2.2, ISO A.6.2.3 |
| `low_level_design.feature_notes` | Engineered features and their logic | `Markdown` | no | MAP 2.3, ISO A.7.6 |
| `low_level_design.use_cases` | Use cases: who uses the system, for what, and the steps | `list[LowLevelDesignUseCasesRow]` | no | MAP 1.1, MAP 2.2, ISO A.6.2.3 |
| `low_level_design.sequences` | Sequence diagrams: who calls whom, in what order | `list[LowLevelDesignSequencesRow]` | no | MAP 2.2, ISO A.6.2.3, BP uml-seq |
| `low_level_design.interfaces` | Interfaces: how the models and agents are called (REST) | `list[LowLevelDesignInterfacesRow]` | no | MAP 2.2, ISO A.6.2.3, BP openapi |

Row class `LowLevelDesignSourcesRow` for `low_level_design.sources`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `name` | Name | `str` | yes |
| `direction` | Direction | `LowLevelDesignSourcesDirection` | yes |
| `system` | System | `str` | no |
| `contract` | Data contract (name) | `str` | yes |
| `refresh` | Refresh | `str` | no |
| `notes` | Notes | `str` | no |

Row class `LowLevelDesignWorkflowRow` for `low_level_design.workflow`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `step` | Step | `Decimal` | yes |
| `name` | What happens | `str` | yes |
| `type` | Kind | `LowLevelDesignWorkflowType \| str` | yes |
| `input` | Input | `str` | no |
| `output` | Output | `str` | no |
| `contract` | Data contract produced (name) | `str` | no |
| `runs_in` | Runs in (job / service) | `str` | no |
| `owner` | Owner | `str` | no |

Row class `LowLevelDesignUseCasesRow` for `low_level_design.use_cases`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `name` | Use case | `str` | yes |
| `actors` | Actors (comma separated) | `str` | yes |
| `goal` | Goal | `Markdown` | yes |
| `trigger` | Starts when | `str` | no |
| `preconditions` | Must be true before it starts | `Markdown` | no |
| `main_flow` | Main flow | `list[LowLevelDesignUseCasesMainFlowStep]` | yes |
| `alternatives` | Other paths and failures | `Markdown` | no |
| `postconditions` | True when it ends | `Markdown` | no |
| `intended_use` | Intended use it serves | `str` | no |

Row class `LowLevelDesignSequencesRow` for `low_level_design.sequences`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `name` | Diagram | `str` | yes |
| `purpose` | What it shows | `Markdown` | no |
| `use_case` | Use case it belongs to | `str` | no |
| `participants` | Participants, left to right | `list[LowLevelDesignSequencesParticipantsStep]` | yes |
| `messages` | Messages, top to bottom | `list[LowLevelDesignSequencesMessagesStep]` | yes |

Row class `LowLevelDesignInterfacesRow` for `low_level_design.interfaces`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `name` | Interface | `str` | yes |
| `method` | Method | `LowLevelDesignInterfacesMethod` | yes |
| `path` | Path | `str` | yes |
| `description` | What it does | `Markdown` | no |
| `serves` | Model or agent behind it | `str` | no |
| `consumers` | Called by | `str` | no |
| `auth` | Authentication | `LowLevelDesignInterfacesAuth \| str` | no |
| `version` | Interface version | `str` | no |
| `timeout` | Timeout | `str` | no |
| `rate_limit` | Rate limit | `str` | no |
| `request_sample` | Sample request (JSON) | `JsonValue` | no |
| `request_schema` | Request schema (JSON Schema) | `JsonValue` | no |
| `response_sample` | Sample response (JSON) | `JsonValue` | no |
| `response_schema` | Response schema (JSON Schema) | `JsonValue` | yes |
| `errors` | Error responses | `list[LowLevelDesignInterfacesErrorsStep]` | no |

## Models and provider · `ProviderSection`

Section id `provider`, gate G1, forms genai. Event `rai.handover.provider_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `provider.models` | Models the system can use | `list[ProviderModelsRow]` | yes | AIA 53, MAP 4.1, MANAGE 3.2, ISO A.10.3 |
| `provider.region` | Region / data residency | `str` | yes | GDPR 44, MAP 4.1, ISO A.10.3 |
| `provider.contract_dpa` | Contract: no training on our data; DPA reference | `str` | yes | GDPR 28, GOVERN 6.1, ISO A.10.2 |
| `provider.provider_docs_url` | Provider model documentation URL | `Url` | yes | AIA 53(1)(b), MANAGE 3.2, ISO A.10.3 |
| `provider.fine_tuning` | Fine-tuning (data, method, compute) | `Markdown` | no | MAP 2.3, ISO A.7.6 |
| `provider.fallback_model` | Fallback model | `str` | no | MANAGE 2.4, GOVERN 6.2, ISO A.10.3 |
| `provider.embedding_model` | Embedding model + version | `str` | no | MAP 4.1, ISO A.10.3, BP mlops |

Row class `ProviderModelsRow` for `provider.models`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `purpose` | Used for | `str` | yes |
| `provider` | Provider | `str` | yes |
| `model_name` | Model name | `str` | yes |
| `version` | Version | `str` | yes |
| `hosting` | Hosting | `ProviderModelsHosting` | yes |
| `license` | Licence | `str` | no |
| `approved_data_classification` | Approved for data up to | `ProviderModelsApprovedDataClassification` | yes |
| `owner` | Owner | `str` | yes |
| `status` | Status | `ProviderModelsStatus` | yes |
| `safety_evidence` | Safety evidence (IDs) | `str` | no |
| `notes` | Notes | `str` | no |

## Configuration components · `ConfigSection`

Section id `config`, gate G1, forms genai. Event `rai.handover.config_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `config.components` | Version-controlled components (any change = new config hash = re-evaluate) | `list[ConfigComponentsRow]` | yes | MAP 2.2, ISO A.6.2.3, BP mlops |

Row class `ConfigComponentsRow` for `config.components`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `component` | Component | `str` | no |
| `location` | Location in repo | `str` | yes |
| `version` | Version | `str` | yes |
| `owner` | Owner | `str` | no |

## Agents · `AgentsSection`

Section id `agents`, gate G1, forms genai. Event `rai.handover.agents_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `agents.agents` | Agents: what each one does, what it may use, and what holds it in check | `list[AgentsAgentsRow]` | yes | MAP 2.1, ISO A.6.2.2, BP owasp-llm |
| `agents.max_steps` | Step budget per request | `Decimal` | no | MEASURE 2.6, ISO A.6.2.2, BP owasp-llm |
| `agents.data_classes` | Data classes processed | `str` | no | MEASURE 2.10, ISO A.7.2 |

Row class `AgentsAgentsRow` for `agents.agents`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `name` | Agent | `str` | yes |
| `description` | Its single job | `str` | yes |
| `kind` | Kind | `AgentsAgentsKind` | yes |
| `classification` | Data class | `AgentsAgentsClassification` | yes |
| `owner` | Owner | `str` | yes |
| `tools` | Tools it may call | `str` | no |
| `prompt` | Prompt | `str` | no |
| `model` | Model | `str` | no |
| `next` | Hands over to | `str` | no |
| `autonomy` | Autonomy | `AgentsAgentsAutonomy` | yes |
| `runs_as` | Identity it runs as (service account and role) | `str` | no |
| `data_access` | Data it may read and write | `Markdown` | no |
| `memory` | Memory | `AgentsAgentsMemory` | no |
| `guardrails` | Guardrails applied (control IDs) | `str` | no |
| `approval` | Actions that need human approval | `str` | no |
| `limits` | Limits (steps, time, cost, amount) | `str` | no |
| `on_failure` | When it fails or is blocked | `str` | no |

## Data governance · `DataSection`

Section id `data`, gate G1, forms ml. Event `rai.handover.data_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `data.dq_suite` | Data-quality test suite and result | `str` | yes | AIA 10(3), MAP 2.3, MEASURE 2.1, ISO A.7.4, BP datasheets |
| `data.data_origin` | Where the data comes from and how it was collected | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 10(2)(b), MAP 2.3, ISO A.7.3, ISO A.7.5, BP datasheets |
| `data.data_preparation` | Preparation, assumptions and whether there is enough suitable data | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 10(2)(c)-(e), MAP 2.3, ISO A.7.6, BP datasheets |
| `data.label_definition` | Label definition | `Markdown` | yes | MAP 2.3, ISO A.7.6, BP datasheets |
| `data.representativeness` | Representativeness vs current population (metric, value) | `str` | yes | AIA 10(3)-(4), MAP 2.3, ISO A.7.4, BP datasheets |
| `data.bias_examination` | Bias examination — groups, metrics, results | `Markdown` | yes | AIA 10(2)(f), AIA 4a, MEASURE 2.11, ISO A.7.4, BP datasheets |
| `data.bias_mitigation` | Measures to detect, prevent and reduce the biases found | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 10(2)(g), MEASURE 2.11, MANAGE 1.3, ISO A.7.4, BP datasheets |
| `data.special_category_data` | Special-category personal data used? | `DataSpecialCategoryData` | when `regulatory.risk_tier` is "high" | AIA 4a, GDPR 9, MEASURE 2.10, ISO A.7.2, BP datasheets |
| `data.special_category_record` | Record of why it was strictly necessary and the safeguards | `str` | when `special_category_data` is "Yes — only to detect and correct bias, under Art. 4a" or "Yes — for another purpose (Legal confirms the GDPR basis)" | AIA 4a, MEASURE 2.10, ISO A.7.2, BP datasheets |
| `data.gaps` | Known data gaps / limitations | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 10(2)(h), MAP 2.2, ISO A.7.4, BP datasheets |
| `data.proxies` | Proxy features reviewed (e.g. postcode ↔ nationality) | `Markdown` | no | MEASURE 2.11, ISO A.7.4, BP datasheets |

## Knowledge base governance · `KnowledgeSection`

Section id `knowledge`, gate G1, forms genai. Event `rai.handover.knowledge_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `knowledge.kb_summary` | What the knowledge base covers and how it is refreshed | `Markdown` | yes | MAP 2.3, MAP 4.1, ISO A.7.5 |
| `knowledge.kb_checks` | Controls in place | `frozenset[KnowledgeKbChecks]` | no | MAP 2.3, MAP 4.1, ISO A.7.4, ISO A.7.5 |

## Model · `ModelSection`

Section id `model`, gate G1, forms ml. Event `rai.handover.model_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `model.algorithm` | Algorithm / library and version | `str` | yes | MAP 2.1, ISO A.6.2.3, BP model-cards |
| `model.feature_list_url` | Feature list URL | `Url` | yes | MAP 2.3, ISO A.6.2.3, BP odcs |
| `model.training_entry` | Training code entry point (not notebooks only) | `str` | yes | MAP 2.3, ISO A.6.2.3, BP mlops |
| `model.artifact_location` | Model artifact location | `str` | yes | MAP 2.1, MEASURE 2.9, ISO A.6.2.3, BP mlops |
| `model.artifact_sha256` | Model artifact SHA-256 | `str` | yes | AIA 15, MEASURE 2.9, ISO A.6.2.3, BP mlops |
| `model.run_id` | Experiment run ID (MLflow / W&B) | `str` | yes | MAP 2.3, ISO A.6.2.3, BP mlops |
| `model.reproducible` | `make train` reproduces metrics within tolerance | `bool` | yes | MAP 2.3, MEASURE 2.5, ISO A.6.2.3, BP mlops |
| `model.threshold` | Decision threshold(s) and how they were chosen | `Markdown` | no | MEASURE 1.1, MAP 2.3, ISO A.6.2.3, BP model-cards |
| `model.retraining` | Retraining approach (frequency, trigger) | `str` | no | MANAGE 4.2, ISO A.6.2.6, BP model-cards |
| `model.continual_learning` | Does the model keep learning after it goes live? | `ModelContinualLearning` | when `regulatory.risk_tier` is "high" | AIA 15(4), MANAGE 4.2, ISO A.6.2.6, BP model-cards |
| `model.feedback_loop_controls` | How biased outputs are kept out of later training | `Markdown` | when `continual_learning` is "Yes — it keeps learning in production" | AIA 15(4), MEASURE 2.11, ISO A.6.2.6, BP model-cards |
| `model.dependencies` | Dependency lock file | `str` | no | MAP 4.1, ISO A.6.2.3, BP slsa |

## Tools and agent permissions · `ToolsSection`

Section id `tools`, gate G1, forms genai. Event `rai.handover.tools_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `tools.tools` | Tools (leave empty if no tools) | `list[ToolsToolsRow]` | no | AIA 14, MAP 2.2, MANAGE 2.4, ISO A.9.2, BP owasp-llm |
| `tools.autonomy` | Autonomy level | `ToolsAutonomy` | yes | MAP 3.5, MANAGE 2.4, ISO A.9.2, BP owasp-llm |
| `tools.identity_checks` | Identity checks before write tools | `str` | no | MEASURE 2.7, ISO A.9.2, BP owasp-llm |
| `tools.memory` | Memory / state kept between sessions (what, how long) | `str` | no | MEASURE 2.10, ISO A.9.2, BP owasp-llm |
| `tools.delegation` | Delegation to other agents | `str` | no | MAP 2.1, ISO A.9.2, BP owasp-llm |
| `tools.bound_approvals` | Approvals bound to exact action and amount; approver ≠ requester | `bool` | no | MAP 3.5, ISO A.9.2, BP four-eyes |

Row class `ToolsToolsRow` for `tools.tools`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `tool` | Tool | `str` | yes |
| `description` | What it may do | `str` | yes |
| `mode` | Side effect | `ToolsToolsMode` | yes |
| `classification` | Data class | `ToolsToolsClassification` | yes |
| `owner` | Owner | `str` | yes |
| `scope` | Scope | `str` | no |
| `impact` | Impact | `ToolsToolsImpact` | yes |
| `limits` | Limits (amount, rate, rows) | `str` | no |
| `approval` | Human approval | `ToolsToolsApproval` | yes |
| `approver` | Approver role | `str` | no |
| `reversible` | Reversible | `ToolsToolsReversible` | no |

## Third parties · `ThirdPartySection`

Section id `third_party`, gate G1, forms ml, genai. Event `rai.handover.third_party_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `third_party.suppliers` | Third-party AI components, data and services | `list[ThirdPartySuppliersRow]` | no | GOVERN 6.1, MANAGE 3.1, ISO A.10.3 |
| `third_party.third_party_none` | No third parties besides those in the provider section | `bool` | no | GOVERN 6.1, MANAGE 3.1, ISO A.10.3 |

Row class `ThirdPartySuppliersRow` for `third_party.suppliers`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `supplier` | Supplier | `str` | yes |
| `type` | Type | `ThirdPartySuppliersType` | yes |
| `supplies` | What they supply | `str` | yes |
| `contract_ref` | Contract or terms reference | `str` | no |
| `incident_contact` | Incident contact | `str` | no |
| `last_review` | Last due-diligence review | `date` | no |

## Evaluation · `EvaluationSection`

Section id `evaluation`, gate G1, forms ml, genai. Event `rai.handover.evaluation_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `evaluation.eval_job_url` | Evaluation job run URL (the run that produced these numbers) | `Url` | yes | MEASURE 2.3, MAP 2.3, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.eval_report_url` | Evaluation report URL | `Url` | no | MEASURE 2.3, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.eval_adapters` | Evaluated against (model and tool adapters) | `str` | yes | MEASURE 2.3, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.metrics` | Metrics with agreed thresholds | `list[EvaluationMetricsRow]` | yes | AIA 15, MEASURE 1.1, MEASURE 2.5, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.fairness` | Results by group (fairness; for GenAI also by language and user group) | `list[EvaluationFairnessRow]` | no | AIA 10(2)(f), MS F1, MS F2, MEASURE 2.11, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.test_data` | Test and validation data: origin, how representative it is, and bias checks | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 10(3), AIA 10(4), AIA 10(6), MEASURE 2.1, ISO A.6.2.4, ISO A.7.4, BP eval-hygiene |
| `evaluation.robustness` | Robustness / quality tests passed | `frozenset[EvaluationRobustness]` | no | MEASURE 2.5, MEASURE 2.6, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.eval_hygiene` | Evaluation hygiene | `frozenset[EvaluationEvalHygiene]` | no | MEASURE 2.13, MAP 2.3, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.test_independence` | Who ran the evaluation | `EvaluationTestIndependence` | no | MEASURE 1.3, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.explainability_method` | Explainability method and what it showed | `Markdown` | no | MEASURE 2.9, ISO A.6.2.4, BP eval-hygiene |
| `evaluation.privacy_metrics` | Privacy tests and results | `Markdown` | no | MEASURE 2.10, ISO A.6.2.4, BP eval-hygiene |

Row class `EvaluationMetricsRow` for `evaluation.metrics`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `metric` | Metric | `str` | no |
| `threshold` | Threshold | `str` | yes |
| `result` | Result | `str` | yes |
| `dataset` | Dataset / date | `str` | no |

Row class `EvaluationFairnessRow` for `evaluation.fairness`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `metric` | Metric | `str` | no |
| `group` | Group | `str` | no |
| `threshold` | Threshold | `str` | no |
| `result` | Result | `str` | no |

## Risks and limitations · `RisksSection`

Section id `risks`, gate G1, forms ml, genai. Event `rai.handover.risks_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `risks.risk_tolerance_ref` | Risk tolerance used for these ratings | `str` | no | MAP 1.5, ISO 6.1.2 |
| `risks.risks` | Risk register | `list[RisksRisksRow]` | yes | AIA 9, MAP 5.1, MANAGE 1.2, MANAGE 1.3, MANAGE 1.4, ISO 6.1.2, ISO 6.1.3 |
| `risks.limitations` | Known failure modes / where it must not be trusted | `Markdown` | no | MAP 2.2, ISO A.8.2 |
| `risks.vulnerable_groups` | Effect on people under 18 and other vulnerable groups | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 9(9), MAP 5.1, MANAGE 1.3, ISO A.5.4 |

Row class `RisksRisksRow` for `risks.risks`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `title` | Risk | `str` | yes |
| `description` | What can go wrong, for whom | `str` | yes |
| `category` | Category | `RisksRisksCategory` | yes |
| `inherent_likelihood` | Inherent likelihood | `RisksRisksInherentLikelihood` | yes |
| `inherent_impact` | Inherent impact | `RisksRisksInherentImpact` | yes |
| `residual_likelihood` | Residual likelihood | `RisksRisksResidualLikelihood` | yes |
| `residual_impact` | Residual impact | `RisksRisksResidualImpact` | yes |
| `mitigations` | Mitigating controls (IDs) | `str` | no |
| `owner` | Owner | `str` | yes |
| `assessor` | Assessor | `str` | yes |
| `treatment` | Treatment | `RisksRisksTreatment` | no |
| `accepted_by` | Accepted by (name, role) | `str` | no |
| `nist_characteristics` | Trustworthiness characteristics | `str` | no |
| `nist_refs` | NIST AI RMF subcategories | `str` | no |
| `status` | Status | `RisksRisksStatus` | yes |
| `assessed_on` | Assessed on | `date` | no |
| `review_due` | Review due | `date` | yes |
| `notes` | Notes | `str` | no |

## Controls and evidence · `ControlsSection`

Section id `controls`, gate G1, forms ml, genai. Event `rai.handover.controls_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `controls.controls` | Control library | `list[ControlsControlsRow]` | yes | MANAGE 1.3, ISO 6.1.3 |
| `controls.evidence` | Evidence register | `list[ControlsEvidenceRow]` | yes | MANAGE 1.3, ISO 7.5 |

Row class `ControlsControlsRow` for `controls.controls`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `title` | Control | `str` | yes |
| `description` | What it does | `str` | yes |
| `type` | Type | `ControlsControlsType` | yes |
| `enforcement` | Upheld by | `ControlsControlsEnforcement` | yes |
| `status` | Status | `ControlsControlsStatus` | yes |
| `owner` | Owner | `str` | yes |
| `implemented_by` | Implemented by (components) | `str` | no |
| `evidence` | Evidence (IDs) | `str` | no |
| `review_frequency` | Review | `ControlsControlsReviewFrequency` | no |
| `limitations` | What it does not cover | `str` | no |
| `framework_refs` | Framework references (e.g. nist_ai_rmf: MANAGE 2.3; eu_ai_act: Art. 14) | `str` | no |

Row class `ControlsEvidenceRow` for `controls.evidence`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `title` | Evidence | `str` | yes |
| `type` | Type | `ControlsEvidenceType` | yes |
| `ref` | Where it is (path or URL) | `str` | yes |
| `produced_by` | Produced by | `str` | no |
| `generated` | Built by the pipeline | `ControlsEvidenceGenerated` | no |
| `frequency` | Refreshed | `ControlsEvidenceFrequency` | no |

## Human oversight · `OversightSection`

Section id `oversight`, gate G1, forms ml, genai. Event `rai.handover.oversight_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `oversight.mode` | Oversight mode | `OversightMode` | yes | AIA 14, MAP 3.5, ISO A.9.2 |
| `oversight.always_human` | Outputs / actions that always go to a human | `Markdown` | yes | MAP 3.5, ISO A.9.2 |
| `oversight.reviewer_sees` | What the reviewer sees (score, reasons, data-quality flags) | `Markdown` | no | MAP 3.5, ISO A.9.2 |
| `oversight.kill_switch` | Override / stop mechanism (per channel / tool for GenAI) | `str` | yes | AIA 14(4)(e), MANAGE 2.4, ISO A.9.2 |
| `oversight.oversight_measures` | What the oversight lets people do | `frozenset[OversightOversightMeasures]` | when `regulatory.risk_tier` is "high" | AIA 14(4)(a)-(e), MAP 3.5, ISO A.9.2 |
| `oversight.oversight_competence` | Training, competence and authority of the people assigned to oversight | `str` | when `regulatory.risk_tier` is "high" | AIA 14(1), AIA 26(2), MAP 3.4, GOVERN 2.2, ISO A.4.6 |
| `oversight.two_person_verification` | Each identification checked by two competent people? | `OversightTwoPersonVerification` | no | AIA 14(5), MAP 3.5, ISO A.9.2 |
| `oversight.sampling` | Conversation sampling for human review (% per day) | `str` | no | MEASURE 2.4, MAP 3.5, ISO A.9.2 |
| `oversight.roles` | Reviewer roles + AI-literacy training | `str` | no | AIA 4, GOVERN 2.2, MAP 3.4, ISO A.4.6 |
| `oversight.contest` | Contest / complaint channel for affected people | `str` | no | GDPR 22(3), MEASURE 3.3, GOVERN 5.1, ISO A.8.5 |

## G1 · Intake acceptance · `G1SignoffSection`

Section id `g1_signoff`, gate G1, forms ml, genai. Event `rai.handover.g1_signoff_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `g1_signoff.acceptance` | Engineering acceptance checks | `frozenset[G1SignoffAcceptance]` | yes | GOVERN 2.1, ISO A.6.2.4, BP dod |
| `g1_signoff.signoff` | Sign-off | `list[G1SignoffSignoffRow]` | yes | GOVERN 2.1, ISO A.3.2, BP four-eyes |

Row class `G1SignoffSignoffRow` for `g1_signoff.signoff`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `role` | Role | `str` | no |
| `name` | Name | `str` | yes |
| `decision` | Decision | `G1SignoffSignoffDecision` | yes |
| `date` | Date | `date` | yes |
| `evidence` | Evidence of the sign-off (link to the signed electronic version or approval record, or the path or reference of the email) | `str` | no |

## Runtime and service levels · `ArchitectureSection`

Section id `architecture`, gate G2, forms ml, genai. Event `rai.handover.architecture_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `architecture.serving` | Serving mode | `ArchitectureServing` | yes | MAP 2.2, ISO A.4.5, BP c4 |
| `architecture.components` | Components (gateway, orchestrator, RAG store, tools, guardrails, OPA, logging) | `Markdown` | yes | MAP 2.2, ISO A.4.5, BP c4 |
| `architecture.environments` | Environments (dev / test / prod) | `str` | yes | MAP 2.2, ISO A.6.2.5, BP c4 |
| `architecture.slas` | SLAs (p95 latency, throughput, availability, batch window) | `str` | yes | MEASURE 2.4, ISO A.4.5, BP sre-slo |
| `architecture.budgets` | Rate limits and token / cost budgets | `str` | no | MAP 3.2, ISO A.4.5, BP owasp-llm |
| `architecture.upstream` | Upstream sources / feature store | `str` | no | MAP 2.2, ISO A.7.5, BP c4 |
| `architecture.downstream` | Downstream consumers | `str` | no | MAP 2.2, MAP 4.1, ISO A.4.5, BP c4 |
| `architecture.fallback` | Fallback when the model is unavailable | `str` | yes | AIA 15(4), MANAGE 2.4, MEASURE 2.6, ISO A.4.5, BP c4 |
| `architecture.diagram_url` | Architecture diagram URL | `Url` | no | MAP 2.2, ISO A.4.5, BP c4 |

## Runtime control points · `RuntimeControlsSection`

Section id `runtime_controls`, gate G2, forms genai. Event `rai.handover.runtime_controls_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `runtime_controls.controls` | Implemented controls | `frozenset[RuntimeControlsControls]` | yes | MEASURE 2.7, MANAGE 2.4, ISO A.6.2.6, BP owasp-llm |

## Automation (pipelines and CI/CD) · `AutomationSection`

Section id `automation`, gate G2, forms ml, genai. Event `rai.handover.automation_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `automation.ml_items` | Done | `frozenset[AutomationMlItems]` | yes | GOVERN 4.3, ISO A.6.2.5, BP mlops |
| `automation.genai_items` | Done | `frozenset[AutomationGenaiItems]` | yes | GOVERN 4.3, ISO A.6.2.5, BP mlops |
| `automation.pipeline_url` | Pipeline / CI URL | `Url` | no | GOVERN 4.3, ISO A.6.2.5, BP mlops |

## Business approval of evaluation results · `MetricAcceptanceSection`

Section id `metric_acceptance`, gate G2, forms ml, genai. Event `rai.handover.metric_acceptance_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `metric_acceptance.decision` | Business decision on the evaluation results | `MetricAcceptanceDecision` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.approved_by` | Approved by (name and role) | `str` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.approved_on` | Decision date | `date` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.evidence_type` | Kind of evidence | `MetricAcceptanceEvidenceType \| str` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.evidence_ref` | Evidence reference (link, record ID, or the email's sender, date and subject) | `str` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.eval_run` | Evaluation run the approval covers | `Url` | yes | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |
| `metric_acceptance.conditions` | Conditions of the approval | `Markdown` | when `decision` is "Approved with conditions" | MANAGE 1.1, MEASURE 4.2, ISO A.6.2.4 |

## Governance gate · `GovernanceSection`

Section id `governance`, gate G2, forms ml, genai. Event `rai.handover.governance_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `governance.bundle_version` | Policy bundle version (if a policy engine is used) | `str` | no | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.decision_id` | Policy decision ID (if a policy engine is used) | `str` | no | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.gate_result` | Gate result | `GovernanceGateResult` | yes | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.manifest_hash` | Governance manifest hash | `str` | no | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.git_commit` | Git commit of the release | `str` | no | GOVERN 1.4, ISO A.6.2.7, BP vcs |
| `governance.manifest_environment` | Environment the check ran for | `GovernanceManifestEnvironment \| str` | yes | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.findings_errors` | Governance findings: errors | `Decimal` | yes | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.findings_warnings` | Governance findings: warnings | `Decimal` | no | GOVERN 1.4, ISO A.6.2.7, BP policy-as-code |
| `governance.open_items` | Open blocking items / advisories | `Markdown` | when `gate_result` is "blocked" | MANAGE 1.1, ISO A.6.2.7, BP policy-as-code |
| `governance.config_integrity` | Evaluated config hash = deployed config hash | `bool` | yes | MEASURE 2.9, ISO A.6.2.7, BP mlops |
| `governance.techdoc_url` | Technical documentation URL | `Url` | yes | AIA 11, MEASURE 2.9, ISO A.6.2.7 |
| `governance.transparency_url` | User-facing transparency information URL (what it can do, its limits, how to use it well) | `Url` | yes | MS T2, AIA 13, MEASURE 2.8, ISO A.8.2 |
| `governance.accessibility_ref` | Accessibility of the user interface (standard and result) | `str` | no | MS Inclusiveness, MEASURE 2.11, ISO A.8.2, BP wcag |
| `governance.ifu_url` | Instructions for use URL (high-risk) | `Url` | no | AIA 13, MEASURE 2.8, ISO A.8.2 |
| `governance.conformity` | Conformity / EU database registration (high-risk) | `str` | when `regulatory.risk_tier` is "high" | AIA 43, AIA 49, GOVERN 1.1, ISO A.6.2.7 |
| `governance.techdoc_retention_years` | Technical documentation kept for (years, high-risk) | `Decimal` | when `regulatory.risk_tier` is "high" | AIA 18(1), GOVERN 1.4, ISO 7.5 |
| `governance.provider_established` | Where the provider is established | `GovernanceProviderEstablished` | no | AIA 22, GOVERN 1.1, ISO A.6.2.7 |
| `governance.authorised_rep` | Authorised representative in the EU (name, address, mandate) | `str` | when `provider_established` is "Outside the EU" | AIA 22, GOVERN 1.1, ISO A.10.2 |
| `governance.qms_ref` | Quality management system procedures this system follows | `str` | no | AIA 17, GOVERN 1.4, ISO 4-10 |
| `governance.harmonised_standards` | Harmonised standards or other solutions applied | `Markdown` | no | AIA 40, AIA 41, AIA Annex IV 7, GOVERN 1.1, ISO A.6.2.7 |
| `governance.techdoc_items` | Technical documentation covers (Annex IV) | `frozenset[GovernanceTechdocItems]` | no | AIA 11, AIA Annex IV, MEASURE 2.9, ISO A.6.2.7 |
| `governance.ifu_items` | Instructions for use cover (Art. 13(3)) | `frozenset[GovernanceIfuItems]` | no | AIA 13(3), MEASURE 2.8, ISO A.8.2 |
| `governance.conformity_route` | Conformity assessment route | `GovernanceConformityRoute` | no | AIA 43, GOVERN 1.1, ISO A.6.2.7 |
| `governance.notified_body` | Notified body, certificate number and expiry | `str` | when `conformity_route` is "Notified body (Annex VII)" or "Under the Annex I product law" | AIA 44, AIA Annex V 7, AIA Annex VIII A 8, GOVERN 1.1, MEASURE 1.3, ISO A.6.2.7 |
| `governance.declaration_ref` | EU declaration of conformity: link, signer and date | `str` | no | AIA 47, AIA Annex V, GOVERN 1.1, ISO A.6.2.7 |
| `governance.ce_marking` | CE marking | `GovernanceCeMarking` | no | AIA 48, GOVERN 1.1, ISO A.6.2.7 |
| `governance.eu_db_registration` | EU database registration number | `str` | no | AIA 49, AIA 71, AIA Annex VIII, GOVERN 1.1, GOVERN 1.6, ISO A.6.2.7 |
| `governance.member_states` | EU Member States where it is placed on the market or used | `str` | no | AIA Annex VIII A 10, MAP 1.1, ISO A.6.2.7 |
| `governance.exceptions` | Exceptions (time-limited waivers of a control) | `list[GovernanceExceptionsRow]` | no | MANAGE 1.4, ISO 6.1.3, BP policy-as-code |
| `governance.approvals` | Approvals register | `list[GovernanceApprovalsRow]` | yes | GOVERN 2.1, MANAGE 1.1, ISO A.3.2, BP four-eyes |

Row class `GovernanceExceptionsRow` for `governance.exceptions`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `control` | Control | `str` | yes |
| `components` | Components | `str` | no |
| `reason` | Reason | `str` | yes |
| `compensating_controls` | Compensating controls | `str` | no |
| `approver` | Approver | `str` | yes |
| `granted` | Granted | `date` | yes |
| `expires` | Expires | `date` | yes |
| `ticket` | Ticket | `str` | no |
| `status` | Status | `GovernanceExceptionsStatus` | yes |

Row class `GovernanceApprovalsRow` for `governance.approvals`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `subject_type` | About | `GovernanceApprovalsSubjectType` | yes |
| `subject` | Subject (e.g. release:1.0.0, model:default) | `str` | yes |
| `decision` | Decision | `GovernanceApprovalsDecision` | yes |
| `approver` | Approver | `str` | yes |
| `role` | Role | `str` | no |
| `decided_on` | Decided on | `date` | yes |
| `expires` | Expires | `date` | no |
| `conditions` | Conditions | `str` | no |
| `ticket` | Ticket | `str` | no |
| `evidence` | Evidence (IDs) | `str` | no |

## Logging and retention · `LoggingSection`

Section id `logging`, gate G2, forms ml, genai. Event `rai.handover.logging_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `logging.log_fields` | Logged fields | `Markdown` | yes | AIA 12, MEASURE 2.8, ISO A.6.2.8, BP otel |
| `logging.log_store` | Log store | `str` | yes | MEASURE 2.8, ISO A.6.2.8, BP otel |
| `logging.retention_days` | Retention in days (183 or more for high-risk) | `Decimal` | yes | AIA 19, AIA 26(6), GDPR 5, MEASURE 2.8, ISO A.6.2.8, BP otel |
| `logging.masking` | PII masking applied | `bool` | yes | GDPR 25, MEASURE 2.10, ISO A.6.2.8, BP privacy-by-design |
| `logging.canary` | Logging canary in place | `bool` | no | MEASURE 2.4, ISO A.6.2.8, BP otel |

## Monitoring · `MonitoringSection`

Section id `monitoring`, gate G2, forms ml, genai. Event `rai.handover.monitoring_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `monitoring.signals` | Signals and thresholds | `list[MonitoringSignalsRow]` | yes | MEASURE 2.4, MANAGE 4.1, ISO A.6.2.6, BP golden-signals |
| `monitoring.dashboard_url` | Monitoring dashboard URL | `Url` | no | MEASURE 2.4, MANAGE 4.1, ISO A.6.2.6, BP golden-signals |

Row class `MonitoringSignalsRow` for `monitoring.signals`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `signal` | Signal | `str` | no |
| `method` | Method | `str` | no |
| `warning` | Warning | `str` | no |
| `critical` | Critical | `str` | yes |
| `action` | Action | `str` | yes |

## Security · `SecuritySection`

Section id `security`, gate G2, forms ml, genai. Event `rai.handover.security_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `security.ml_items` | Done | `frozenset[SecurityMlItems]` | no | MEASURE 2.7, BP owasp-llm, BP mitre-atlas |
| `security.genai_items` | Done | `frozenset[SecurityGenaiItems]` | no | MEASURE 2.7, BP owasp-llm, BP mitre-atlas |
| `security.threat_model_url` | AI threat model URL | `Url` | yes | SAIF, MEASURE 2.7, BP mitre-atlas |
| `security.security_frameworks` | Security frameworks the threat model follows | `frozenset[SecuritySecurityFrameworks]` | no | MEASURE 2.7, BP owasp-llm, BP mitre-atlas |
| `security.redteam_report_url` | Red-team / adversarial test report URL | `Url` | yes | SAIF, MS RS, MEASURE 2.7, MEASURE 1.3, BP owasp-llm, BP mitre-atlas |
| `security.redteam_date` | Red-team test date | `date` | yes | MEASURE 2.7, BP owasp-llm, BP mitre-atlas |
| `security.redteam_open_high` | Open high-severity red-team findings | `Decimal` | yes | MEASURE 2.7, MANAGE 1.3, BP owasp-llm, BP mitre-atlas |

## Release, rollback, kill switch · `ReleaseSection`

Section id `release`, gate G2, forms ml, genai. Event `rai.handover.release_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `release.strategy` | Release strategy | `ReleaseStrategy` | yes | MANAGE 1.1, ISO A.6.2.5, BP progressive |
| `release.deploy_script` | Deployment script (path in the repository, or its name) | `str` | no | MANAGE 1.1, ISO A.6.2.5, BP vcs |
| `release.rollback_script` | Rollback script (path in the repository, or its name) | `str` | no | MANAGE 2.4, ISO A.6.2.5, BP progressive |
| `release.rollback` | Rollback procedure and time to roll back | `str` | yes | MANAGE 2.4, ISO A.6.2.5, BP progressive |
| `release.kill_test_date` | Kill switch / fallback tested on | `date` | yes | AIA 14(4)(e), MANAGE 2.4, ISO A.6.2.5, BP progressive |
| `release.pilot` | Shadow / pilot results | `Markdown` | no | MEASURE 2.3, ISO A.6.2.5, BP progressive |
| `release.real_world_testing` | Tested with real users before go-live? | `ReleaseRealWorldTesting` | no | AIA 57, AIA 60, MEASURE 2.3, ISO A.6.2.5, BP progressive |

## Error catalogue · `ErrorCatalogueSection`

Section id `error_catalogue`, gate G2, forms ml, genai. Event `rai.handover.error_catalogue_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `error_catalogue.errors` | Error types: what each one means, what to do, and who acts at each escalation level | `list[ErrorCatalogueErrorsRow]` | yes | MANAGE 4.3, ISO A.8.2, BP error-codes |
| `error_catalogue.teams` | Teams, contacts and their acceptance | `list[ErrorCatalogueTeamsRow]` | yes | GOVERN 2.1, ISO A.3.2, BP raci |
| `error_catalogue.error_handling_ref` | Where the error handling lives in the code | `str` | no | MANAGE 4.3, ISO A.8.2, BP error-codes |

Row class `ErrorCatalogueErrorsRow` for `error_catalogue.errors`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `error_id` | Error ID | `UUID` | yes |
| `code` | Code | `str` | yes |
| `summary` | Short description | `str` | yes |
| `severity` | Severity | `ErrorCatalogueErrorsSeverity` | no |
| `description` | Full description | `Markdown` | yes |
| `detection` | How it is detected | `Markdown` | no |
| `user_message` | What the user or calling system sees | `str` | no |
| `redemption` | Redemption action | `Markdown` | yes |
| `path` | Escalation path | `list[ErrorCatalogueErrorsPathStep]` | yes |
| `escalation` | Escalation notes | `str` | no |
| `project_id` | Project ID | `SystemId` | no |

Row class `ErrorCatalogueTeamsRow` for `error_catalogue.teams`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `team` | Team | `str` | yes |
| `email` | Team email (shared mailbox or on-call address) | `Email` | yes |
| `responsibility` | What this team is responsible for | `Markdown` | no |
| `coverage` | Hours covered (e.g. 24x7, Sun-Thu 09:00-17:00) | `str` | no |
| `acceptance` | Acceptance of its part of the catalogue | `ErrorCatalogueTeamsAcceptance` | yes |
| `accepted_by` | Accepted by (name and role) | `str` | no |
| `accepted_on` | Accepted on | `date` | no |
| `evidence` | Acceptance evidence (approval record, email reference or file path) | `str` | no |

## G2 · Production sign-off · `G2SignoffSection`

Section id `g2_signoff`, gate G2, forms ml, genai. Event `rai.handover.g2_signoff_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `g2_signoff.signoff` | Sign-off | `list[G2SignoffSignoffRow]` | yes | GOVERN 2.1, MANAGE 1.1, ISO A.3.2, BP four-eyes |

Row class `G2SignoffSignoffRow` for `g2_signoff.signoff`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `role` | Role | `str` | no |
| `name` | Name | `str` | yes |
| `decision` | Decision | `G2SignoffSignoffDecision` | yes |
| `date` | Date | `date` | yes |
| `evidence` | Evidence of the sign-off (link to the signed electronic version or approval record, or the path or reference of the email) | `str` | yes |

## Service summary · `ServiceSection`

Section id `service`, gate G3, forms ml, genai. Event `rai.handover.service_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `service.summary` | What it does and must never do (non-technical) | `Markdown` | yes | MAP 3.3, ISO A.8.2, BP runbook |
| `service.endpoints` | Schedules / endpoints / channels | `str` | yes | MANAGE 4.1, ISO A.6.2.6, BP runbook |
| `service.dashboards` | Dashboards | `str` | yes | MANAGE 4.1, ISO A.6.2.6, BP runbook |
| `service.runbook_url` | Runbook URL | `Url` | yes | MANAGE 4.1, ISO A.6.2.6, BP runbook |
| `service.oncall` | On-call rota and hours | `str` | yes | MANAGE 4.1, ISO A.3.2, BP runbook |
| `service.provider_status` | Model provider status page / support contact | `str` | no | MANAGE 3.1, ISO A.10.3, BP runbook |

## Alert → action matrix · `AlertsSection`

Section id `alerts`, gate G3, forms ml, genai. Event `rai.handover.alerts_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `alerts.matrix` | Alerts | `list[AlertsMatrixRow]` | yes | MANAGE 4.1, ISO A.6.2.6, BP sre-slo |

Row class `AlertsMatrixRow` for `alerts.matrix`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `alert` | Alert | `str` | no |
| `severity` | Severity | `AlertsMatrixSeverity` | yes |
| `first_action` | First action (support) | `str` | yes |
| `escalate` | Escalate to | `str` | yes |
| `within` | Within | `str` | no |

## Incident handling · `IncidentSection`

Section id `incident`, gate G3, forms ml, genai. Event `rai.handover.incident_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `incident.procedure` | Procedure | `Markdown` | yes | AIA 73, GDPR 33, GOVERN 4.3, MANAGE 4.3, ISO A.8.4, BP itil-incident |
| `incident.legal_contact` | Legal contact | `str` | yes | AIA 73, GOVERN 4.3, MANAGE 4.3, ISO A.3.2, BP itil-incident |
| `incident.corrective_actions` | Corrective actions and who is told (high-risk) | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 20, GOVERN 4.3, MANAGE 4.3, ISO A.8.3, BP itil-incident |
| `incident.dpo_contact` | DPO contact | `str` | no | GDPR 33, GDPR 37, GOVERN 4.3, MANAGE 4.3, ISO A.3.2, BP itil-incident |
| `incident.incidents` | Incident register | `list[IncidentIncidentsRow]` | no | AIA 73, GOVERN 4.3, MANAGE 4.3, ISO A.8.4, ISO A.8.3, BP itil-incident |

Row class `IncidentIncidentsRow` for `incident.incidents`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `id` | ID | `str` | yes |
| `title` | Incident | `str` | yes |
| `severity` | Severity | `IncidentIncidentsSeverity` | yes |
| `status` | Status | `IncidentIncidentsStatus` | yes |
| `detected` | Detected | `date` | yes |
| `aware_on` | Aware on (starts the Art. 73 clock) | `date` | no |
| `closed` | Closed | `date` | no |
| `components` | Components | `str` | no |
| `trace_ids` | Trace IDs | `str` | no |
| `serious` | Serious incident (AI Act Art. 3(49))? | `IncidentIncidentsSerious` | no |
| `serious_kind` | Kind (sets the reporting clock) | `IncidentIncidentsSeriousKind` | no |
| `reported_to` | Reported to (market surveillance authority) | `str` | no |
| `reported_on` | Reported on | `date` | no |
| `summary` | Summary | `str` | yes |
| `root_cause` | Root cause | `str` | no |
| `remediation` | Remediation (separate with ;) | `str` | no |
| `eval_cases_added` | Evaluation cases added | `str` | no |

## Change management · `ChangesSection`

Section id `changes`, gate G3, forms ml, genai. Event `rai.handover.changes_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `changes.rules` | Change rules | `list[ChangesRulesRow]` | yes | AIA 43(4), MANAGE 4.2, ISO A.6.1.3, BP itil-change |
| `changes.predetermined_changes` | Changes pre-determined at the conformity assessment | `Markdown` | when `regulatory.risk_tier` is "high" | AIA 43(4), AIA Annex IV 2(f), MANAGE 4.2, ISO A.6.1.3 |
| `changes.known_issues` | Known issues and limitations | `Markdown` | no | MAP 2.2, ISO A.8.2 |

Row class `ChangesRulesRow` for `changes.rules`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `change` | Change | `str` | no |
| `approvers` | Who approves | `str` | yes |
| `regate` | Re-run gate? | `str` | yes |
| `substantial` | Substantial modification? | `ChangesRulesSubstantial` | no |

## Post-market monitoring · `PostMarketMonitoringSection`

Section id `post_market_monitoring`, gate G3, forms ml, genai. Event `rai.handover.post_market_monitoring_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `post_market_monitoring.pmm_owner` | Who reviews how the system performs in use | `str` | yes | AIA 72(1), GOVERN 2.1, MANAGE 4.1, ISO A.3.2 |
| `post_market_monitoring.pmm_cadence` | Review cadence | `PostMarketMonitoringPmmCadence` | yes | AIA 72(2), MANAGE 4.1, MEASURE 3.1, ISO A.6.2.6 |
| `post_market_monitoring.pmm_feedback` | How users and affected people can report problems | `str` | yes | AIA 72(2), MEASURE 3.3, GOVERN 5.1, ISO A.3.3 |
| `post_market_monitoring.pmm_plan_url` | Post-market monitoring plan (high-risk) | `Url` | when `regulatory.risk_tier` is "high" | AIA 72(3), MANAGE 4.1, MEASURE 3.1, ISO A.6.2.6 |

## Decommissioning · `DecommissionSection`

Section id `decommission`, gate G3, forms ml, genai. Event `rai.handover.decommission_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `decommission.plan` | How the system is switched off or replaced safely | `Markdown` | yes | GOVERN 1.7, MANAGE 2.4, ISO A.6.2.6 |
| `decommission.data_retention` | What happens to data, logs and models at retirement | `Markdown` | no | GDPR 5, GOVERN 1.7, MANAGE 2.4, ISO A.7.2 |
| `decommission.user_notice` | Who is told when it is retired | `str` | no | GOVERN 1.7, MANAGE 2.4, ISO A.8.5 |

## G3 · Support acceptance · `G3SignoffSection`

Section id `g3_signoff`, gate G3, forms ml, genai. Event `rai.handover.g3_signoff_declared`.

| Input path | Label | Python type | Required | Covers |
|---|---|---|---|---|
| `g3_signoff.acceptance` | Acceptance checks | `frozenset[G3SignoffAcceptance]` | yes | GOVERN 2.1, ISO A.6.2.6, BP dod |
| `g3_signoff.signoff` | Sign-off | `list[G3SignoffSignoffRow]` | yes | GOVERN 2.1, ISO A.3.2, BP four-eyes |

Row class `G3SignoffSignoffRow` for `g3_signoff.signoff`; every column inherits the table's cover list.

| Column | Label | Python type | Required |
|---|---|---|---|
| `role` | Role | `str` | no |
| `name` | Name | `str` | yes |
| `decision` | Decision | `G3SignoffSignoffDecision` | yes |
| `date` | Date | `date` | yes |
| `evidence` | Evidence of the sign-off (link to the signed electronic version or approval record, or the path or reference of the email) | `str` | no |

