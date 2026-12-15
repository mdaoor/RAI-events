# rai-events

Universal responsible AI (RAI) events: every step of an AI system's life, from the first idea to retirement, recorded
as a standard CloudEvents event and kept as tamper-evident evidence.

**Status: plan for review. No code yet.** Code starts once the plan is approved, one pull request per phase.

## What it will do

- **Every handover input and every RAI server action becomes an event.** The 38 sections and 31 tables of the
  ai-handover form, the form's own actions (validate, sign off, upgrade), and every action the RAI server records
  (approvals, risks, controls, incidents, evidence, reviews) each have an event type.
- **The whole AI lifecycle is covered,** for classical ML and for GenAI and agents: proposal, screening, G0 project
  approval, exploration in notebooks, data, training, evaluation, release, inference, monitoring, incidents, change
  and retirement.
- **Risk-based governance runs on the events.** A G0 approval before any build, decided by risk tier; one accountable
  owner for every risk, control, gate and condition; controls defined as data with an expected value, an observed
  value and the evidence that proves it, checked automatically.
- **Pluggable backends.** Kafka and Valkey ship first, behind one strategy interface; any other bus is a plug-in
  package that registers itself.
- **Easy for data science and engineering teams.** An in-process SDK, an HTTP SDK, decorators and Jupyter magics, so a
  notebook or a live service adds one line where the work already happens.
- **Evidence an auditor can verify.** A recorder writes events unchanged, hash-chained and anchored daily, into a
  write-once bucket on MinIO or SeaweedFS, and links them to the system, control and handover input they prove.
- **A schema admin page** to add, edit, version, deprecate and retire event schemas, with compatibility checks.
- **Coverage of the EU AI Act and NIST AI RMF** read straight from the handover design, where every input lists the
  articles, subcategories, ISO/IEC 42001 controls and best practices it covers.

## The plan

| File | What it covers |
|---|---|
| [docs/plan/governance-model.md](docs/plan/governance-model.md) | The RAI lifecycle, G0 risk-based approval, accountability and ownership, controls as expected, observed and evidence, approval rules as data |
| [docs/plan/events.md](docs/plan/events.md) | The envelope, stages and every event type (234), generated from the handover design and the RAI server source |
| [docs/plan/architecture.md](docs/plan/architecture.md) | Repository layout, backends, the handover object model, SDKs and decorators, gateway, recorder, schema admin, security, packaging |
| [docs/plan/coverage.md](docs/plan/coverage.md) | All 72 NIST AI RMF subcategories and every EU AI Act obligation, what the form covers today and what proves each one |
| [docs/plan/handover-inputs.md](docs/plan/handover-inputs.md) | Every handover input as a class attribute, with its type, required rule and cover codes |
| [docs/plan/decisions.md](docs/plan/decisions.md) | The open questions with options, pros, cons and recommendations |
| [docs/plan/event-examples.md](docs/plan/event-examples.md) | Example payloads, one per stage, for a credit-scoring model and a customer-care agent |

Generated from ai-handover design 3.10.0 (`mdaoor/lightweight-RAI-server`, field cover lists in pull request 8).

## Decided so far

- Its own repository (this one), separate from the RAI server.
- Kafka and Valkey as the first backends, behind a strategy pattern open to more.
- An HTTP SDK beside the in-process one, and decorators for notebooks and live systems.
- Full RAI governance, not only data science: risk-based approval, an owner for every risk, every handover and RAI
  server event translated.
- One class per handover section and table row, each input a typed attribute (open question 1, decided Dec 16).
- Coverage of the EU AI Act and the NIST AI RMF; the high-risk gaps went into ai-handover 3.9.0 and the cover lists
  into 3.10.0.

## Build order

Each phase is one pull request with tests. Nothing is merged, tagged or released without your yes.

| Phase | Delivers | Done when |
|---|---|---|
| 0 | This plan | You approve it and answer the open questions |
| 1 | Envelope, shared blocks, core schemas, subset validator, file, memory and HTTP backends, CLI `emit` | Every example in event-examples.md validates; the SDK never blocks a caller when the sink is down |
| 2 | Handover object model generator and the 3.10 package, section diff, `codegen --check` | Every test handover loads, round-trips and gives the same problems as `ai-handover validate` |
| 3 | Backend interface, Kafka and Valkey, plug-in loading, backend contract suite | The same suite passes on both; order per system kept; a crash before ack redelivers |
| 4 | SDK: decorators, `observe` and `guard`, Jupyter magics, HTTP SDK with spool | A notebook and a FastAPI demo emit their whole journey |
| 5 | Evidence recorder, manifests, chains, anchors, `verify` | Kill mid-segment and restart: no loss, no duplicate, chain verifies, on MinIO and SeaweedFS |
| 6 | Governance in the RAI server: G0, ownership and delegation, conditions, approval rules | G0 blocks on a risk without an owner; approvals store the rules version |
| 7 | Control rules and the evaluator, verdict events, coverage test in CI | A fairness gap over the declared limit fails the control and blocks G2 |
| 8 | Schema registry and admin page, gateway with producer tokens, xRegistry import and export | A breaking edit is refused; a token cannot emit for another system |
| 9 | Integrations (ai-handover CI, MLflow, LangGraph, OPA, FastAPI, Airflow) and two end-to-end demos | Every handover section has at least one linked evidence item in the demos |

## Open questions

Options, pros, cons and recommendations for each are in [docs/plan/decisions.md](docs/plan/decisions.md).


1. ~~**Class granularity.**~~ Decided: one class per section and per table row.
2. **Object store.** MinIO or SeaweedFS as the default, and are the retention defaults right (governance 10 years,
   security 3 years, operational 12 months, inference samples 6 months)?
3. **Custom event types.** Allow a company prefix (for example `acme.billing.reconciled`) beside `rai.*`?
4. **Inference sampling.** 1% of requests plus 5-minute summaries, and every guardrail, tool write, human review and
   error. Change any of these?
5. **Schema formats.** JSON Schema only (recommended), or Avro or Protobuf on Kafka as well?
6. **Where the schema registry and gateway run.** Their own small service from this repository (recommended), inside
   the RAI server, or both?
7. **Organisation records.** Add the quality management system, AI literacy, approval rules and feedback records to
   the RAI server in phase 6, which closes 11 NIST subcategories?
8. **Handover 3.11.** Add the 10 per-system items in coverage.md 3 to the form, which closes the rest?
9. **Rule language.** The RAI server's safe expressions only, or also CEL?
10. **Extra integrity.** RFC 3161 timestamps on daily anchors and producer signatures now, or later?
