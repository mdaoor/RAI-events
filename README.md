# rai-events

Universal responsible AI (RAI) events: every step of an AI system's life, from the first idea to retirement, recorded
as a standard CloudEvents event and kept as tamper-evident evidence.

**Status: plan approved; phases 1 to 5 (envelope and schemas, a class for every handover input, Kafka and Valkey,
decorators and Jupyter, the evidence recorder) merged here; phase 6 (governance) merged in the RAI server; phase 7
(control rules and the evaluator) in review.** One pull request per phase.

## Try phase 1

Python 3.10 or newer, no dependencies.

```bash
pip install .
export RAI_EVENTS_BACKEND=file RAI_EVENTS_SOURCE=/ci/credit-scoring RAI_EVENTS_SYSTEM_ID=3d4505eb-4bd6-44d3-9163-a729ff37f597
rai-events emit --type rai.killswitch.tested --env prod \
  --data '{"environment": "prod", "result": "stopped", "time_to_stop_s": 42, "witnesses": ["emp-10442"]}'
cat .rai-events/events/release.ndjson        # the event, as the file backend stored it
rai-events types --stage inference           # every type, its stage and evidence class
rai-events validate events.ndjson --complete # check events from anywhere
```

```python
from rai_events import RaiEvents
from rai_events.blocks import Metric, ModelRef

with RaiEvents.from_env() as rai:            # returns at once; sending runs on a background thread
    rai.emit("rai.training.completed", {"run_id": "r-812", "model": ModelRef("credit-gbm", "3.5.0"),
                                        "metrics": [Metric("auc", 0.823, threshold=0.8, direction="higher")],
                                        "duration_s": 1260, "compute": {"accelerator_hours": 0}})
```

A bad event raises `EventError` in `emit`. When the sink is down, governance events go to a local spool
(`.rai-events/spool`) and are sent once it answers again; inference samples are dropped and counted. The 239 type
schemas in `src/rai_events/schemas/types` are generated from docs/plan/events.md by `tools/gen_schemas.py`; edit the
plan, run the tool, and CI checks they agree. Settings: `RAI_EVENTS_BACKEND` (memory, file, http),
`RAI_EVENTS_FILE_PATH`, `RAI_EVENTS_HTTP_URL`, `RAI_EVENTS_HTTP_TOKEN`, `RAI_EVENTS_SOURCE`, `RAI_EVENTS_ENV`,
`RAI_EVENTS_SYSTEM_ID`, `RAI_EVENTS_RELEASE`, `RAI_EVENTS_SPOOL_DIR`, `RAI_EVENTS_GOVERNANCE_POLICY` (spool, block,
raise).

## Try phase 2: a class for every handover input

```python
from rai_events.handover import Handover, InputPath, diff

h = Handover.from_yaml("credit.handover.yaml")   # ai-handover or PyYAML reads the YAML; JSON needs neither
h.regulatory.risk_tier                          # RegulatoryRiskTier.HIGH
h.project.go_live                               # datetime.date(2027, 1, 2)
h.covering("AIA 27")                            # every input path that gives evidence for Art. 27
h.get(InputPath("risks.risks[0].owner"))        # read by path
h.problems(gate="G1")                           # ai-handover's own rules: needs ai-handover installed
h.to_doc()                                      # the same sections ai-handover writes
diff(old, h)                                    # changed inputs per section, as ai-handover changed_fields
```

The classes in `src/rai_events/handover/v3_10` are generated from the handover design 3.10.0 (38 sections, 31 table
rows, 5 chain steps, one enum per select or checks input) and are not edited by hand:

```bash
rai-events codegen handover --design path/to/handover.design.json --out src/rai_events/handover/v3_10
rai-events codegen handover --design src/rai_events/handover/v3_10/design.json --out src/rai_events/handover/v3_10 --check
```

`design.json` beside the classes keeps only what they need (ids, labels, types, options, defaults, forms, owners,
gates, required flags, patterns, cover codes). Help texts, references, starters and the validation rules stay in
ai-handover. Loading follows ai-handover's rules, so a file read here and written back gives exactly the sections
ai-handover writes; text that does not parse as its type (a date "20/11/2026", an option not in the list) is kept
as written and reported by `problems()`. Inputs the design does not know go to `extras` and are written back under
`unmapped`.

## Try phase 3: Kafka and Valkey

```bash
pip install "rai-events[kafka]"     # or "rai-events[valkey]"; Valkey's client also talks to Redis
docker compose -f deploy/compose.yaml up -d      # a local Kafka and Valkey, no TLS, for trying it out
export RAI_EVENTS_BACKEND=kafka RAI_EVENTS_KAFKA_BOOTSTRAP_SERVERS=localhost:9092
# or: RAI_EVENTS_BACKEND=valkey RAI_EVENTS_VALKEY_URL=valkey://localhost:6379/0
rai-events emit --type rai.killswitch.tested --env prod \
  --data '{"environment": "prod", "result": "stopped", "time_to_stop_s": 42, "witnesses": ["emp-10442"]}'
```

```python
from rai_events.backends import get_backend, Dedupe

bus = get_backend("valkey", url="valkey://localhost:6379/0", consumer="recorder-1")
seen = Dedupe()
for d in bus.subscribe("evidence-recorder", timeout=None):   # its own unacked events first, then new ones
    if seen.seen(d.event):
        bus.ack(d)                                           # a repeat: already handled
    elif not looks_valid(d.event):
        bus.reject(d, "schema: /data/experiment_id missing")  # to the dead-letter queue, with the reason
    else:
        store(d.event)                                       # make it durable first ...
        bus.ack(d)                                           # ... then ack
```

| | Kafka | Valkey |
|---|---|---|
| Layout | topic per stage `rai.events.<stage>`, plus `rai.events.dlq` | stream per stage `rai:events:<stage>`, plus `rai:events:dlq` |
| Order | per system id (record key) | per stage stream |
| Format | CloudEvents Kafka binding, structured; binary mode read too | field `ce` holds the event, with id, source, type, systemid and partitionkey beside it |
| Retention | 7 days on the topic | `MAXLEN ~ 1,000,000` per stream |
| Settings | `RAI_EVENTS_KAFKA_*`: bootstrap_servers, prefix, partitions, any librdkafka setting (`SECURITY_PROTOCOL`, `SASL_USERNAME`, ...) | `RAI_EVENTS_VALKEY_*`: url (valkeys:// for TLS), prefix, maxlen, consumer, claim_idle_ms |

Both are at least once: an event is acked only after the consumer says its work is durable, acks may come out of
order without losing an open event, a consumer that dies before its ack gets the events back after a restart (on
Valkey, another consumer takes them over after `claim_idle_ms`), and repeats keep their id so `Dedupe` can drop them.
A publish to a sink that is down raises a retryable error within the timeout, so the SDK's spool takes over.

A new backend is a package with a `rai_events.backends` entry point. It proves it behaves the same by running the
shared contract:

```python
from rai_events.testing import BackendContract

class TestMyBusContract(BackendContract):
    @pytest.fixture
    def make_backend(self):
        return lambda: MyBusBackend(url="...", prefix="test.")
```

CI runs the contract on memory, file, a real Kafka 4.1 in KRaft mode, Valkey 8.1, and librdkafka's built-in test
cluster.

## Try phase 4: decorators, steps, controls and Jupyter

```bash
pip install "rai-events[jupyter]"      # IPython, for the notebook magics; the decorators need nothing extra
export RAI_EVENTS_SYSTEM_ID=SYS-0042 RAI_EVENTS_BACKEND=file
```

```python
from rai_events import RaiEvents
from rai_events.blocks import DatasetRef, GroupMetric, Metric, ModelRef

rai = RaiEvents.from_env()

@rai.dataset("customers", role="training", licence="internal", contract="customers:1.0")
def load(): ...                                 # rai.dataset.registered: rows and sha256, never the rows

@rai.training("churn-model", datasets=[DatasetRef("customers")])
def train(rows, lr=0.1):                        # started (code, params_sha256), then completed or failed
    return ModelRef("churn-model", "1.0"), {"auc": 0.82}

@rai.guard("CTL-AUC-MIN", metric="auc")         # rai.control.observed for the returned auc
@rai.evaluation("churn-model:1.0", slices=["region"])
def evaluate(model, test):
    write_report("report.html")
    rai.current().result(report=rai.evidence("report.html"))   # the file's sha256 and location, not its content
    return [Metric("auc", 0.82, threshold=0.8, passed=True), GroupMetric("tpr_gap", "region", 0.03, passed=True)]

@rai.inference("churn-model:1.0", summary_every="5m", ai_disclosed=True)   # sampled, plus window summaries
def predict(features, request_id=None): ...

@rai.tool("refund", writes=True)                # rai.tool.invoked, never the arguments
def refund(order_id, amount): ...

with rai.step("redteam", suite="owasp-llm-top10", target="assistant:2.0") as s:
    s.result(findings_by_severity={"high": 0}, open_high=0, report=rai.evidence("redteam.html"))

rai.observe("CTL-FAIR-01", value=0.91, unit="ratio")   # evidence: the step that just finished
```

In a notebook: `%load_ext rai_events`, `%rai status`, and a cell that starts with
`%%rai step evaluation --target churn-model:1.0` runs as a step; its last value is read like a function's return, and
the cell and its output are hashed, never sent. [examples/notebook_journey.ipynb](examples/notebook_journey.ipynb) and
[examples/fastapi_service.py](examples/fastapi_service.py) send a whole journey each; CI runs both.

How it decides what to send:

- A step named after a domain with typed events (`experiment`, `training`, `evaluation`, `redteam`, ...) emits those;
  any other name emits `rai.step.started`, `.completed` and `.failed`.
- The SDK fills in ids, timing, the code reference (git repo and commit, file or notebook path, the CI run) and the
  trace context; one journey shares a `correlationid`.
- Where a required field has a value that never overstates, the SDK uses it: an experiment that does not say
  `promoted` is `dropped`, an evaluation's independence is `self`, an inference response has no explanation, no AI
  notice and no human review unless the decorator says so.
- Anything else a schema requires and nobody gave is not made up: that event is held back with a `RaiEventsWarning`
  naming the fields (a step still records `rai.step.completed`, so the journey has no hole). `strict=True` or
  `RAI_EVENTS_STRICT=1` raises instead; the demos run that way.
- A decorated function keeps its return value and its exceptions. Inference samples 1% of calls (5% when
  `RAI_EVENTS_RISK_TIER=high`); window summaries count every call.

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
  write-once bucket on SeaweedFS (MinIO also works), and links them to the system, control and handover input they prove.
- **A schema admin page** to add, edit, version, deprecate and retire event schemas, with compatibility checks.
- **Coverage of the EU AI Act and NIST AI RMF** read straight from the handover design, where every input lists the
  articles, subcategories, ISO/IEC 42001 controls and best practices it covers.

## The plan

| File | What it covers |
|---|---|
| [docs/plan/governance-model.md](docs/plan/governance-model.md) | The RAI lifecycle, G0 risk-based approval, accountability and ownership, controls as expected, observed and evidence, approval rules as data |
| [docs/plan/events.md](docs/plan/events.md) | The envelope, stages and every event type (239), generated from the handover design and the RAI server source |
| [docs/plan/architecture.md](docs/plan/architecture.md) | Repository layout, backends, the handover object model, SDKs and decorators, gateway, recorder, schema admin, security, packaging |
| [docs/plan/coverage.md](docs/plan/coverage.md) | All 72 NIST AI RMF subcategories and every EU AI Act obligation, what the form covers today and what proves each one |
| [docs/plan/handover-inputs.md](docs/plan/handover-inputs.md) | Every handover input as a class attribute, with its type, required rule and cover codes |
| [docs/plan/decisions.md](docs/plan/decisions.md) | The ten design questions: options, pros, cons and decisions |
| [docs/plan/event-examples.md](docs/plan/event-examples.md) | Example payloads, one per stage, for a credit-scoring model and a customer-care agent |

Generated from ai-handover design 3.10.0 (`mdaoor/lightweight-RAI-server`, field cover lists in pull request 8).

## Decided so far

- Its own repository (this one), separate from the RAI server.
- Kafka and Valkey as the first backends, behind a strategy pattern open to more.
- An HTTP SDK beside the in-process one, and decorators for notebooks and live systems.
- Full RAI governance, not only data science: risk-based approval, an owner for every risk, every handover and RAI
  server event translated.
- One class per handover section and table row, each input a typed attribute.
- SeaweedFS as the default evidence store, MinIO through the same S3 code; retention: governance 10 years, security
  3 years, operational 12 months, inference samples 6 months (legal confirms the periods).
- Company event types allowed under their own prefix, never inside `rai.*`; they prove a control only when a rule
  names them.
- Inference sampling 1% plus 5-minute summaries by default, higher by risk tier (5% for high risk); guardrail hits,
  tool writes, human reviews and errors always recorded; high-risk full logs stay in the system's own log store.
- JSON Schema only; Avro later only if Kafka volume needs it.
- Schema registry and gateway run as their own small service from this repository.
- Organisation records (QMS, AI literacy, approval rules, feedback) added to the RAI server in phase 6.
- Handover 3.11 adds the 10 per-system items, required for high-risk systems and optional for others.
- Control rules use the RAI server's safe expressions only; CEL later only if a real control needs it.
- Hash chain plus daily anchor now; RFC 3161 timestamps and producer signatures later or when an auditor asks.
- Coverage of the EU AI Act and the NIST AI RMF; the high-risk gaps went into ai-handover 3.9.0 and the cover lists
  into 3.10.0.

## Try phase 5: the evidence recorder

```bash
pip install "rai-events[recorder,kafka]"
docker compose -f deploy/compose.yaml up -d seaweedfs kafka     # or MinIO on :9000
export RAI_EVENTS_BACKEND=kafka RAI_EVENTS_KAFKA_BOOTSTRAP_SERVERS=localhost:9092
export RAI_EVENTS_EVIDENCE_STORE=s3 RAI_EVENTS_S3_ENDPOINT=http://localhost:8333 RAI_EVENTS_S3_BUCKET=rai-evidence
export RAI_EVENTS_S3_ACCESS_KEY=raitest RAI_EVENTS_S3_SECRET_KEY=raitest-secret

rai-events recorder --init-bucket          # makes the bucket with Object Lock on
rai-events recorder                        # records until stopped
rai-events verify --from 2026-12-01 --to 2026-12-16 --system SYS-0042
rai-events prove --system SYS-0042 --date 2026-12-16 --event <event id>
```

The recorder writes each event once into a locked, hash-chained segment, with a manifest per segment, a digest per
system per day and a daily anchor of every chain. `verify` reports a changed byte, a missing segment or manifest, a
broken link, a wrong lock or an orphan. Without a bucket, `RAI_EVENTS_EVIDENCE_STORE=dir
RAI_EVENTS_EVIDENCE_PATH=./evidence rai-events recorder --allow-unlocked` writes to a folder for development. The
layout and the crash rules are in [docs/plan/architecture.md](docs/plan/architecture.md#8-evidence-recorder).

CI kills the recorder with `SIGKILL` in the middle of a segment and restarts it, on a folder, moto, MinIO and SeaweedFS 4.57,
over the file bus, Valkey and Kafka: every event is recorded exactly once and the chain verifies. MinIO no longer
publishes community images or binaries, so CI and the compose file build its last open-source commit (Feb 2026).

## Try phase 7: control rules and the evaluator

```bash
pip install "rai-events[evaluator]"
rai-events controls check                       # the starter rules, and that every field they read exists
rai-events controls eval --events run.ndjson --context context.json --fail-on fail
rai-events evaluator                            # a consumer: reads the bus, sends rai.control.evaluated
```

A control rule says where the expected value comes from (usually the handover), where the observed value comes from
(an event field, an aggregate over a window, or a `rai.control.observed` value) and the comparison, in the RAI server's
safe expression language:

```yaml
- id: CTRL-FAIR-001
  expected: handover:evaluation.fairness[*].threshold          # the limit the team declared, per group
  observed: event:rai.evaluation.completed.data.fairness[*].value
  match_by: group
  rule: observed <= expected
  evidence: {events: [rai.evaluation.completed], max_age: P90D, files: [report]}
  on_fail: {severity: high, block_gate: G2, open_risk: true}
```

Each verdict is `pass`, `fail`, `missing` (no evidence, or a limit that is not a number), `stale` (evidence older than
`max_age`), `waived` (an approved exception, with the verdict underneath kept) or `not_applicable` (the rule's
`applies` does not cover the system). The evaluator sends a new `rai.control.evaluated` only when the verdict, its
inputs or its evidence change, and keeps its state in SQLite so a restart does not repeat itself. With
`RAI_EVENTS_CONTROLS_URL` and `RAI_EVENTS_CONTROLS_TOKEN` it takes the approved rule set and each system's context
(form, risk tier, handover values, exceptions) from the RAI server and posts the verdicts back; the server refuses to
sign G2 while a rule that blocks G2 is failing or has no evidence. Without them it uses the starter catalog in
`src/rai_events/controls/catalog/starter.yaml`.

In a notebook, `rai.controls(context=...)` evaluates the events the session just sent and shows the verdicts as a table.

CI runs `rai-events controls check` and `tests/test_controls_coverage.py`: a rule that names an event type, an event
field or a handover input that does not exist fails the build.

## Try phase 8: the schema registry, its admin page and the gateway

```bash
pip install "rai-events[registry]"
rai-events registry hash-token                  # asks for a token, prints its SHA-256 for the people file
rai-events registry serve --db sqlite:///registry.db --people people.yaml --with-gateway
# admin page on http://127.0.0.1:8090/admin, API on /api/v1/event-schemas, events on POST /v1/events
rai-events registry producer credit-api --types 'rai.inference.*' --systems "$SYSTEM_ID" --sources '/apps/credit/*'
rai-events registry export --format xregistry --out schemas.xregistry.json
rai-events gateway --registry https://registry.internal --spool /var/spool/rai-events   # a gateway on its own
```

`people.yaml` lists who may use the registry, by the SHA-256 of their token, with registry roles (`schema_admin`,
`schema_approver`, `reader`) or the RAI server's roles (`admin`, `governance`, `platform`, `service`):

```yaml
people:
  - {name: Dana, token_sha256: 3f1c..., roles: [platform]}      # writes schemas and producers
  - {name: Omar, token_sha256: 9ab2..., roles: [governance]}    # second person for core types and major versions
  - {name: gateway-eu, token_sha256: 77de..., roles: [service]} # reads the schema and producer bundles
```

The core types that ship with the package load as protected versions. Custom types (outside `rai.*`) start as a draft
from a template for their stage. Every edit is saved as a draft and checked against the active version under the
type's compatibility mode (`backward` by default): a change that would make old events or old consumers fail, such as a
new required field, a tighter limit, a removed enum value or a changed type, is refused unless it is saved as a new
major version. Activating a new major version, or any new version of a core type, needs a second person with
`schema_approver`; the person who wrote the draft cannot activate it. A type that was ever active is deprecated, then
retired, never deleted.

A producer token is created once and shown once; the registry keeps only its SHA-256. Each token names the sources,
types and systems it may emit for (`*` matches anything). The gateway refuses any event outside those grants with 403,
checks the rest against the active schema, overwrites `authtype` and `authid` with the producer's identity, and
publishes to the configured backend. With `--spool` it keeps accepted events on disk while the bus is down and sends
them first when it is back. Schemas and producers come from `GET /api/v1/event-schemas/bundle` and
`GET /api/v1/producers/bundle`, both with ETags, and a gateway keeps working on its last copy if the registry is down.

Import and export use the CloudEvents [xRegistry](https://github.com/xregistry/spec) format (schema groups and message
groups per stage) or a folder of `*.schema.json`. An import never activates anything: each new or changed schema becomes
a draft that goes through the same checks.

## Try phase 9: integrations and two end-to-end demos

```bash
pip install "rai-events[fastapi]" httpx
python examples/e2e_credit_scoring.py      # high-risk credit scoring model (ml form)
python examples/e2e_support_agent.py       # customer support agent on a vendor model (genai form)
```

Each demo runs a system from intake to production through the integration for each tool, records every event in an
evidence folder, runs the starter controls over it, and prints, for every handover section, how many recorded events
back it. Together they back all 38 sections, and `tests/test_e2e.py` fails if any section has no evidence.
The RAI server, the release pipeline and the operations tools are stand-ins in the demos that send the events
those tools send; MLflow runs and Airflow task instances are small stand-in objects with the same attributes.

| Tool | Integration | What it sends |
|---|---|---|
| ai-handover CI | `rai-events handover events FILE --old-git REF`, or the GitHub Action in `integrations/github-action` | `rai.handover.created`, one `<section>_declared` per changed section, row added, changed and removed, and gate results |
| MLflow | `rai_events.integrations.mlflow.MlflowEvents` | experiment, training, model registry and evaluation events from runs |
| Airflow | `rai_events.integrations.airflow.AirflowEvents` (task callbacks) | steps per task, datasets, quality checks, PII scans, bias reviews, data contracts |
| OPA | `rai_events.integrations.opa.add_routes` (a decision log endpoint) | `rai.policy.decided`, with the input's hash only; a deny is governance evidence |
| LangGraph / LangChain | `rai_events.integrations.langgraph.RaiCallbackHandler` | `rai.tool.invoked` with mode, approval and outcome (blocked without an approver), guardrail and human review events |
| FastAPI | `rai_events.integrations.fastapi.RaiEventsMiddleware` | the caller's `X-Request-ID` on every inference and tool event, and failures counted into `rai.error.occurred` |

The GitHub Action, run after `ai-handover validate`:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 2                     # the previous commit, to see what changed
- uses: mdaoor/RAI-events/integrations/github-action@main
  with:
    file: handover.yaml
    gates: G1,G2                       # needs ai-handover installed in the job
  env:
    RAI_EVENTS_BACKEND: http
    RAI_EVENTS_HTTP_URL: ${{ vars.RAI_GATEWAY_URL }}
    RAI_EVENTS_HTTP_TOKEN: ${{ secrets.RAI_PRODUCER_TOKEN }}
```

`rai_events.links.SECTION_EVIDENCE` says which event types back each section (a sign-off section counts only its own
gate), and `linked_evidence(events, system_id, rules)` files recorded events under them; a control verdict also counts
for the sections its rule reads. The recorder adds `evidence_sections` to each segment's index record.

## Build order

Each phase is one pull request with tests, merged once CI passes. Nothing is tagged or released without your yes.

| Phase | Delivers | Done when |
|---|---|---|
| 0 | This plan | You approve it (the design questions are answered) |
| 1 | Envelope, shared blocks, core schemas, subset validator, file, memory and HTTP backends, CLI `emit` | Every example in event-examples.md validates; the SDK never blocks a caller when the sink is down |
| 2 | Handover object model generator and the 3.10 package, section diff, `codegen --check` | Every test handover loads, round-trips and gives the same problems as `ai-handover validate` |
| 3 | Backend interface, Kafka and Valkey, plug-in loading, backend contract suite | The same suite passes on both; order per system kept; a crash before ack redelivers |
| 4 | SDK: decorators, `observe` and `guard`, Jupyter magics, HTTP SDK with spool | A notebook and a FastAPI demo emit their whole journey |
| 5 | Evidence recorder, manifests, chains, anchors, `verify` | Kill mid-segment and restart: no loss, no duplicate, chain verifies, on SeaweedFS and MinIO |
| 6 | Governance in the RAI server: G0, ownership and delegation, conditions, approval rules, organisation records (QMS, AI literacy, feedback); ai-handover 3.11 with the 10 per-system items, in its own repository | G0 blocks on a risk without an owner; approvals store the rules version |
| 7 | Control rules and the evaluator, verdict events, coverage test in CI | A fairness gap over the declared limit fails the control and blocks G2 |
| 8 | Schema registry and admin page, gateway with producer tokens, xRegistry import and export | A breaking edit is refused; a token cannot emit for another system |
| 9 | Integrations (ai-handover CI, MLflow, LangGraph, OPA, FastAPI, Airflow) and two end-to-end demos | Every handover section has at least one linked evidence item in the demos |

## Design questions

All ten are decided (Dec 16, 2026). The options, pros, cons and the reasons are in
[docs/plan/decisions.md](docs/plan/decisions.md).
