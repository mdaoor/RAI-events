# Architecture

How `rai-events` is built: the packages in this repository, how they connect to `ai-handover` and the RAI server
(`rai_registry`) in `mdaoor/lightweight-RAI-server`, the backends behind a strategy interface, the object model for
handover inputs, the SDKs for notebooks and live systems, the evidence recorder and the schema admin.

## 1. Where this repository sits

```mermaid
flowchart LR
  subgraph Producers
    NB[Notebooks: decorators and %%rai magic] ; SVC[Live services: in-process SDK]
    CI[CI and pipelines: CLI] ; OTH[Other languages: HTTP SDK or CloudEvents SDK]
    HO[ai-handover client and CI] ; REG1[RAI server outbox]
  end
  GW[Ingest gateway\nHTTP, auth, validation]
  BUS[(Backend\nKafka or Valkey\nor any plug-in)]
  REC[Evidence recorder\nconsumer group]
  S3[(Evidence bucket\nSeaweedFS or MinIO\nObject Lock)]
  CTRL[Control evaluator\nexpected vs observed]
  REG[RAI server\nsystems, risks, controls,\nevidence rows, audit chain]
  SR[Schema registry\nand admin page]
  SVC --> BUS
  NB --> GW
  CI --> GW
  OTH --> GW
  HO --> GW
  REG1 --> BUS
  GW --> BUS
  BUS --> REC --> S3
  REC -- segment registered --> REG
  BUS --> CTRL -- rai.control.evaluated --> BUS
  CTRL -- verdicts --> REG
  SR -- schema bundle --> GW & REC & SVC & CTRL
  BUS --> MORE[Other consumers: monitoring, SIEM, data lake]
```

- **This repository** holds the event envelope, the catalog, the object model generator, the SDKs, the backends, the
  gateway, the recorder, the control evaluator and the schema registry with its admin page.
- **ai-handover** keeps the form, its design and its rules. `rai-events` reads the design file; it never copies the rules.
- **The RAI server** keeps the governance records (systems, risks, controls, approvals, evidence rows, the hash-chained
  audit log). It publishes its own events through the same backends and receives verdicts and evidence links.
- As built in phase 9: `src/rai_events/handover/events.py` turns a handover version (and the one before it) into
  section, row and gate events with derived ids, so a rerun of CI sends the same events; the CLI `handover events`
  and the composite GitHub Action in `integrations/github-action` run it, reading the version before from git.
  `src/rai_events/integrations/` holds the MLflow, Airflow, OPA, LangGraph and FastAPI adapters; they take the
  tools' objects duck-typed and import none of the tools. `src/rai_events/links.py` lists the event types that back
  each of the 38 handover sections; the recorder adds them to each segment's index record as `evidence_sections`
  (the RAI server does not read that field yet). Gate results need ai-handover installed; nothing from it is copied.

Design rules:

- **Apps never wait for governance.** The SDK publishes in the background with a bounded queue and a disk spool.
  Inference is never blocked by the evidence path; governance events can be set to block or raise instead (6.4).
- **One copy of the truth.** The bucket holds the events exactly as received (canonical JSON). The RAI server holds
  indexes, links, observed values and verdicts, all of which can be rebuilt from the bucket.
- **Other consumers are welcome.** Monitoring, SIEM or the data lake can read the same topics without touching evidence.

## 2. Repository layout

```
rai-events/
  src/rai_events/
    envelope.py        CloudEvents 1.0 envelope, extensions, UUID v7 ids, RFC 8785 canonical JSON
    catalog/           generated event classes, one per type, from the active schemas
    schemas/           core JSON Schemas shipped in the wheel (rai.*), shared blocks
    validate.py        JSON Schema 2020-12 subset validator, stdlib only
    handover/          object model generator, generated packages per design version, section diff
    sdk/               RaiEvents (in-process), RaiEventsClient (HTTP), decorators, Jupyter magics, context
    backends/          Backend protocol, registry, memory, file, http, kafka, valkey
    gateway/           HTTP ingest (FastAPI), producer tokens, sidecar mode
    recorder/          segments, manifests, hash chains, anchors, verify
    controls/          control rules as data, evaluator, verdict events
    registry/          schema registry tables, API, admin pages, compatibility checker, xRegistry import/export
    cli.py             rai-events emit | verify | codegen | gateway | recorder | evaluator | registry
  tests/               unit, contract (every example validates), backend suite run against each backend
  deploy/              systemd units, compose file for local Kafka, Valkey, MinIO, SeaweedFS
  docs/                this plan, then user docs
```

The core (`envelope`, `catalog`, `schemas`, `validate`, `handover`, `sdk`, `backends.memory|file|http`) uses only the
standard library, so it installs into any Conda environment, notebook kernel or app image. Everything else is an extra.

## 3. Envelope and catalog

CloudEvents 1.0 (a CNCF graduated project) in structured JSON mode, the same envelope the RAI server already uses.
Extension attributes, stages, shared data blocks and every type are in events.md. Each type has a versioned JSON
Schema; `dataschema` names the exact version (`rai:schema:<type>:<semver>`). Event classes in `rai_events.catalog`
are generated from the active schemas, so editors autocomplete every field.

## 4. Backends: a strategy interface

### 4.1 The interface

Every transport implements one small protocol. The SDK, gateway, recorder and evaluator only talk to it.

```python
class Backend(Protocol):
    name: str
    def publish(self, events: Sequence[dict], key: str | None = None) -> None: ...   # at-least-once
    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float | None = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]: ...
    def ack(self, delivery: Delivery) -> None: ...                     # only after the work is durable
    def reject(self, delivery: Delivery, reason: str) -> None: ...     # to the dead-letter queue, then ack
    def health(self) -> Health: ...
    def close(self) -> None: ...
```

Backends are found by name through the `rai_events.backends` entry point group, so a new one (NATS JetStream,
Pulsar, Azure Event Hubs, Google Pub/Sub, a company bus) is a separate package that registers itself; nothing in
`rai-events` changes:

```toml
# pyproject.toml of a plug-in package
[project.entry-points."rai_events.backends"]
nats = "rai_events_nats:NatsBackend"
```

Choice by configuration: `RAI_EVENTS_BACKEND=kafka|valkey|http|file|memory|<plug-in>`, with backend options in
`RAI_EVENTS_<BACKEND>_<OPTION>` variables. A shared contract test suite (`rai_events.testing.BackendContract`, in
the package so plug-ins can run it) runs against every backend, plug-ins included: ordering per key, redelivery after
a crash before `ack`, out-of-order acks, duplicate handling, dead-letter routing, back-pressure.

### 4.2 Kafka

- Library `confluent-kafka` (Apache-2.0), extra `rai-events[kafka]`.
- One topic per stage, `rai.events.<stage>` (inference gets more partitions and shorter retention), plus
  `rai.events.dlq`. Partition key is the `partitionkey` attribute (the system id), so one system's events stay in order.
- CloudEvents Kafka binding, structured mode by default; binary mode (`ce_` headers) accepted on read.
- Idempotent producer, `acks=all`, `zstd`. Topic retention 7 days for replay; the bucket is the long-term store.
- SASL/SCRAM or mTLS; ACLs so a producer writes only its topics.

### 4.3 Valkey

- Library `valkey` (or `redis`, both MIT), extra `rai-events[valkey]`; works with Redis too.
- Streams `rai:events:<stage>`, consumer group per consumer (`evidence-recorder`, `control-evaluator`), `XACK` only
  after the work is durable, `MAXLEN ~` trimming as the retention limit, `XAUTOCLAIM` to take over a dead consumer's entries.
- CloudEvents has no official Redis or Valkey binding, so the plan defines one: one stream entry per event with field
  `ce` (structured JSON) and copies of `type`, `systemid` and `id` for filtering.
- Fits smaller sites, dev, edge and teams that already run Valkey. For many systems or high inference volume Kafka is
  the better fit (partitions, longer replay).

### 4.4 Common rules

- At-least-once everywhere; consumers drop duplicates on `source` + `id`.
- Invalid events go to the dead-letter topic or stream with the reason; they are never recorded as evidence.
- The RAI server's outbox gets the same backends, so its own events reach the bus.

## 5. Object model: a class for every handover input

The form changes through the admin tool, so hand-written classes would go stale. The classes are **generated** from
`handover.design.json` and committed for review:

```bash
rai-events codegen handover --design path/to/handover.design.json --out src/rai_events/handover/v3_10
```

- Every **section** is a class (38), every **table** a row class (31), every **chain** a step class, every
  **select** and **checks** input an `Enum` (an "other" value is accepted where the design allows it). Every other
  input is a typed attribute. The full list, with types and cover codes, is in handover-inputs.md.
- Each attribute carries a `FieldSpec`: label, help, how to fill, required rule, gate, owners, forms, pattern and its
  **cover** list (AI Act and GDPR articles, NIST AI RMF subcategories, ISO/IEC 42001 controls, best practices), so an
  input is addressable by path (`InputPath("regulatory.fria_elements")`) and knows what it gives evidence for.
- One package per design version (`rai_events.handover.v3_10`); `current` points at the newest. Older records go
  through ai-handover's upgrade tools on load. A field added after the last codegen loads into `extras`, and
  `rai-events codegen --check` fails CI until the classes are regenerated.
- **One rule set.** `problems(gate)` calls `ai_handover.core.validate`; the generator does not re-implement rules, so
  the CLI, the web form and the classes agree.
- **Section events.** `rai_events.handover.diff(old, new)` gives the changed input paths per section; both
  `ai-handover events` in CI and the RAI server on ingest use it, and the event id is derived from system, version and
  section, so a change is never counted twice.

```python
@dataclass(slots=True, kw_only=True)
class RegulatorySection(Section):
    """Regulatory screening. Gate G1."""
    __section_id__ = "regulatory"
    fria_elements: frozenset[RegulatoryFriaElements] = field(default_factory=frozenset, metadata=spec(
        "fria_elements", req_if=["fria", "Yes"],
        cover=("AIA 27(1)(a)-(f)", "NIST MAP 5.1", "ISO 42001 A.5.4", "ISO 42001 A.5.5")))
    risk_tier: RegulatoryRiskTier | None = field(default=None, metadata=spec("risk_tier", req=True, cover=(...)))
    extras: dict[str, Any] = field(default_factory=dict)

h = Handover.from_yaml("credit.handover.yaml")
h.regulatory.risk_tier                     # RegulatoryRiskTier.HIGH
h.problems(gate="G1")                      # same answers as ai-handover validate
h.covering("AIA 27")                       # every input path that gives evidence for Art. 27
h.get(InputPath("model.artifact_sha256"))  # read by path, used by control rules
```

The generated code uses only the standard library (`dataclasses`, `enum`, `decimal`, `datetime`, `uuid`).

## 6. SDKs for data science and engineering

### 6.1 In-process SDK for services and pipelines

```python
from rai_events import RaiEvents
from rai_events.catalog import TrainingCompleted, ModelRef, ArtifactRef, Metric

rai = RaiEvents.from_env()   # backend, system id, env, release, source; or governance/system.yaml in the repo

rai.emit(TrainingCompleted(run_id="r-812", model=ModelRef(name="credit-gbm", version="3.5.0",
         artifact=ArtifactRef(uri="s3://models/credit-gbm/3.5.0/model.pkl", sha256=sha)),
         metrics=[Metric(name="auc", value=0.823, threshold=0.8, direction="higher")]))
rai.flush()
```

### 6.2 HTTP SDK

For notebooks, laptops, CI and anything that cannot reach Kafka or Valkey: `RaiEventsClient` posts to the gateway
with a producer token, batches, retries with back-off and spools to disk when the gateway is down. Same API as 6.1;
`RAI_EVENTS_BACKEND=http` picks it.

```python
from rai_events import RaiEventsClient
rai = RaiEventsClient(url="https://rai.example.internal/events", token=os.environ["RAI_EVENTS_TOKEN"], system_id=SYS)
```

### 6.3 Decorators and context managers

One line on the code teams already write; each decorator emits the started, completed or failed pair, with timing,
the code reference (git commit, notebook path) and the trace context.

```python
@rai.experiment(name="feature-selection")          # rai.experiment.started / completed / failed
def try_features(df): ...

@rai.dataset(name="loans_2026q4", contract="loans:2.1")   # rai.dataset.registered with version and sha256
def load(): ...

@rai.training(model="credit-gbm")                   # rai.training.completed with the returned model and metrics
def train(X, y): ...

@rai.evaluation(target="credit-gbm:3.5.0", slices=["age_band", "region"])   # rai.evaluation.completed with fairness[]
def evaluate(model, test): ...

@rai.inference(summary_every="5m")     # sampled rai.inference.served + window summaries; rate from the risk tier (1% default, 5% high risk)
def predict(features): ...

@rai.tool(name="refund", writes=True)               # rai.tool.invoked, never the arguments' content
def refund(order_id, amount): ...

with rai.step("redteam", suite="owasp-llm-top10") as s:   # any step without a decorator
    s.result(findings=findings, passed=not findings)
```

A step named after a domain with typed events emits those, and `rai.step.started`, `.completed` or `.failed`
where the catalog has none. Required fields the SDK cannot know are never invented: where a value exists that never
overstates (an experiment not marked promoted is `dropped`, independence `self`, no explanation or AI notice unless
declared), the SDK uses it; otherwise the event is held back with a warning, or raises in strict mode, and the step
still records `rai.step.completed`.

### 6.4 Controls in code

A control (governance-model.md 4) has an **expected** value, an **observed** value and the **evidence** that proves
it. Teams state the observation where it happens; the expectation lives in the control rule, so nobody can pass a
check by changing the threshold in their own notebook.

```python
rai.observe("CTL-FAIR-01", value=0.91, evidence=report_ref)          # rai.control.observed
@rai.guard("CTL-AUC-MIN", metric="auc")                              # observes the returned metric for that control
def evaluate(...): ...
```

The control evaluator (a consumer, 1) reads observations and other events, applies the active rule version and emits
`rai.control.evaluated` with `expected`, `observed`, `verdict` and the evidence event ids. It keeps the last 500
events per system and type it needs, and the last verdict per control, in SQLite, so a restart neither forgets
evidence nor sends the same verdict twice. It takes the approved rules (`GET /api/v1/control-rules/bundle`, ETag) and
a system's context (`GET /api/v1/systems/{id}/control-context`: form, risk tier, stage, handover values, tolerances,
policies, exceptions) from the RAI server, and posts each verdict to `POST /api/v1/events`. It re-evaluates a system
when its context changes, every rule when `rai.control.rule_changed` arrives, and everything once an hour so evidence
can go stale. Delivery policy per event
class: inference events are sampled and dropped when the local queue is full (with a counter); governance events are
never dropped and can be set to `block` or `raise`.

### 6.5 Jupyter

```python
%load_ext rai_events                  # reads RAI_* settings; `%rai system <id>` sets the system id
%rai status                           # system, gate, controls still waiting for an observation
```

```python
%%rai step evaluation --target credit-gbm:3.5.0
metrics = evaluate(model, test)       # the cell runs as a step; its outputs are hashed, never stored
```

The extension shows, under the cell, which controls the step observed and their verdicts once the evaluator answers.

## 7. Ingest gateway and other languages

- `POST /v1/events` takes CloudEvents over HTTP in structured, batch (`application/cloudevents-batch+json`) and binary
  mode. It authenticates the producer token, checks that the token may use that `source`, `type` and `systemid`,
  validates against the schema bundle, sets `authtype` and `authid`, and publishes through the configured backend.
- Runs as its own service, inside the RAI server process, or as a sidecar on `127.0.0.1` with a disk spool.
- CLI for scripts and CI: `rai-events emit --type rai.killswitch.tested --data @drill.json`.
- Java, Go, JavaScript, C#, Rust use the official CloudEvents SDKs against the gateway, with types generated from the
  schema bundle.
- As built in phase 8: `src/rai_events/gateway/` (`core.py` has no web dependency; `app.py` is the FastAPI route).
  `authtype` is `api_key` and `authid` is `producer:<id>`. A batch is judged event by event: 202 when any event is
  accepted, with the refusals listed; 403 when every event was outside the token's grants. An event without
  `systemid` is refused unless the token's systems include `*`. Run inside the registry service
  (`rai-events registry serve --with-gateway`) or on its own (`rai-events gateway`, which reads the registry over
  HTTP with a `service` token).

## 8. Evidence recorder

Built in phase 5: `rai_events.recorder`, run as `rai-events recorder`.

1. Read through the backend (consumer group `evidence-recorder`).
2. Validate the envelope and `data` against the schema in `dataschema`; an invalid event, a `restricted` one or an
   unknown type goes to the dead letter.
3. Drop duplicates by `source` + `id`. The same bytes again are acked and counted; the same id with other bytes is an
   integrity alarm and goes to the dead letter. The memory of ids is rebuilt at start from the manifests written
   since the last anchor (up to 2,000 per chain), which covers every redelivery a backend can make.
4. Canonicalise (RFC 8785) and hash (sha256).
5. Append to the open segment of its chain; close after 5 minutes, 10,000 events, 8 MiB, or when the hour changes.
6. Write the segment, then its manifest, to the bucket with Object Lock retention per evidence class. Both writes
   refuse to overwrite. The manifest is the commit: a segment without one is an orphan that `verify` reports and the
   next run either reuses (same bytes, same name) or leaves aside.
7. Store every schema version it used, once.
8. Register the segment in the RAI server (`POST /api/v1/evidence/segments`, a 409 counts as done). A failed
   registration is kept and retried; it never holds back the ack. The server side comes in phase 6.
9. Ack.

A crash before 9 replays the same events: segment bytes and names are deterministic, so the replay finds its own
objects, and events already in a manifest are dropped as duplicates. A store outage keeps the segment open and
unacked until the store is back. CI kills the recorder with `SIGKILL` mid-segment and checks that every event is
recorded exactly once and the chain verifies, on a folder, moto, MinIO and SeaweedFS.

A **chain** is `<stage>.<evidenceclass>.<shard>`: the shard is the Kafka partition (`p3`), otherwise the recorder's
instance name (`r0`, or `RAI_EVENTS_RECORDER_INSTANCE`). One writer per chain; two recorders on the same chain are
caught by the manifest's put-if-absent and the loser reloads the head and retries.

```
rai-evidence/                                                    # bucket with Object Lock and versioning
  v1/events/date=2026-12-11/hour=12/chain=evaluation.governance.p3/000000000042-<sha16>.ndjson.zst
  v1/chains/evaluation.governance.p3/000000000042.manifest.json  # seq, prev, segment sha, Merkle root, events
  v1/systems/<system_id>/date=2026-12-11/digest.json             # that system's events that day: id, type, sha256, segment, line
  v1/anchors/date=2026-12-11/anchor.json                         # previous anchor, chain heads, Merkle root of the day
  v1/schemas/<type>/<version>.schema.json                        # every schema version ever used, stored once
```

- **Hash chain per chain id**: each manifest carries the sha256 of the previous one and of its segment, so a removed
  or altered segment breaks the chain. A Merkle root (RFC 6962) per segment proves one event without the whole
  segment: `rai-events prove --system SYS-0042 --date 2026-12-11 --event <id>`.
- **Daily anchor** of all chain heads and the day's manifests, linked to the previous anchor, written 15 minutes after
  midnight UTC, with the per-system digests. Anchors are deterministic (no timestamps inside), so a rerun writes the
  same bytes. It is sent to the RAI server (`POST /api/v1/evidence/anchors`) for its hash-chained audit log. Optional
  RFC 3161 timestamp (decided: later, or when an auditor asks).
- **Verify**: `rai-events verify --from 2026-12-01 --to 2026-12-11 [--system <id>] [--json]` checks every chain link,
  segment hash, line, Merkle root, lock mode and retain-until date, every anchor and digest, gaps between anchors, and
  orphans.
- **Immutability**: the recorder refuses a bucket without Object Lock (`--allow-unlocked` is for a development folder
  only); its credentials need put, get, head and list only. `--init-bucket` makes the bucket with Object Lock on.
- **SeaweedFS by default, MinIO also supported**, through the S3 API with the same code
  (`RAI_EVENTS_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY`, `_SECRET_KEY`). Segments are zstd when `zstandard` is
  installed, else gzip; the manifest names the codec.

| Evidence class | Default retention | Lock mode | Reason |
|---|---|---|---|
| `governance` | 10 years (phase 6 extends it to 10 years after the system is retired) | COMPLIANCE | AI Act Art. 18 |
| `security` | 3 years | COMPLIANCE | incident and audit look-back |
| `operational` | 12 months | GOVERNANCE | at least 6 months for logs, Art. 19(1) and 26(6) |
| `inference_sample` | 6 months | GOVERNANCE | the minimum, kept short for data minimisation |

Retention runs from when the segment closes. Each stored section event carries its fields' `x-cover` codes, so the
daily digest can answer "every record that gives evidence for AI Act Art. 27 for this system" without a separate index.

## 9. Schema registry and admin page

- Core schemas are files in `src/rai_events/schemas/` (reviewed by pull request) and load as protected versions.
  Custom types and new versions made in the admin page are stored in the registry database (`event_type`,
  `event_schema_version`, `event_mapping`, `event_producer`).
- JSON Schema 2020-12 subset with `x-rai-sensitivity` per property and `x-cover` per handover-derived property.
  Compatibility modes `backward` (default), `forward`, `full`, `none`; a change that fails becomes a new major version.
- **Admin page**: catalog by stage with status, version, owner, last 7 days and dead-letter count; type page with
  version diff, JSON editor with live validation, sample tester, routing (topic, evidence class, sampling), mappings
  (event field to handover input path and control), history. Add from a template per stage; edit always creates a
  draft; activation needs a second person for protected types and breaking changes; types with recorded events are
  deprecated, then retired, never deleted.
- Import and export as a folder of `*.schema.json` and as CloudEvents xRegistry JSON (Apicurio, Karapace or another
  registry can take over later).
- `GET /api/v1/event-schemas/bundle` (ETag) feeds the SDKs, gateway, recorder and evaluator.
- Roles `schema_admin` and `schema_approver`, mapped to the RAI server's role model.
- As built in phase 8: `src/rai_events/registry/` (`store.py` with SQLAlchemy, so SQLite or PostgreSQL; `compat.py`,
  the compatibility check; `xregistry.py`; `app.py` and `admin.py`, the API and the server-rendered admin page). The
  check treats a schema as accepting a set of events and refuses an edit that accepts fewer (backward), more
  (forward) or either (full); adding an optional property is allowed under `backward` even when
  `additionalProperties` is false, because old events never carry it. The catalog's last-7-days column counts what
  the gateway accepted and refused per type. The admin page signs people in with their registry token and keeps an
  HMAC-signed, `SameSite=Strict` cookie for eight hours; every form and the page's own API calls carry a CSRF token.
  `x-rai-sensitivity` and `x-cover` pass through as annotations; they are not enforced yet.

## 10. Security and privacy

- **No personal data or content in evidence.** Prompts, outputs and customer data stay in the masked log store named
  in the handover (`logging.log_store`); events carry request ids, hashes and outcome bands. The SDK, gateway and
  recorder refuse `restricted` data and free text over a size limit in properties the schema does not allow.
- **Producer identity.** Tokens bound to sources, types and systems; Kafka ACLs and Valkey ACL users on the bus;
  `authid` set by the gateway or SDK, never by the caller.
- **Integrity.** Canonical hashing, chained manifests, Merkle roots, daily anchors, scheduled verify, Object Lock
  COMPLIANCE for governance evidence. Optional producer signatures (detached JWS) later.
- **Transport.** TLS everywhere; SASL/SCRAM or mTLS to Kafka; TLS and ACL users on Valkey; SSE on the bucket.
- **Limits.** 256 KiB per event (larger payloads by `dataref`); clock-skew flag; duplicates dropped.

## 11. Packaging and deployment

| Wheel | Contents | Dependencies |
|---|---|---|
| `rai_events` | envelope, catalog, schemas, validator, object model, SDKs, file/memory/http backends, CLI | none |
| extras `[kafka]`, `[valkey]` | the two backends | `confluent-kafka`, `valkey` |
| extras `[gateway]`, `[registry]` | HTTP gateway, schema registry and admin page | FastAPI, uvicorn, SQLAlchemy |
| extra `[recorder]` | evidence recorder on S3 (SeaweedFS, MinIO, AWS) | `boto3`, `zstandard` |
| extra `[evaluator]` | control evaluator (phase 7) | PyYAML (rules are YAML; state is SQLite from the standard library) |
| extras `[ci]`, `[opa]` | the handover CLI for YAML handovers, the OPA decision log route | PyYAML, FastAPI |
| extra `[otel]`, `[jupyter]` | trace context, notebook magics | OpenTelemetry API, IPython |

- Versioned on its own (starting at 0.1.0), with a pin on the handover design versions it can generate classes for.
- Bare metal first: wheels into a Conda environment, systemd units for gateway, recorder, evaluator and registry.
- The compose file (Kafka in KRaft mode, Valkey, MinIO, SeaweedFS) is for local tests and the backend contract suite.

## 12. Standards

- CloudEvents 1.0 core, JSON format, HTTP and Kafka bindings, partitioning, distributed tracing, authcontext and
  dataref extensions; xRegistry for schema export (CNCF).
- OpenTelemetry trace context (W3C `traceparent`) and GenAI semantic conventions.
- JSON Schema 2020-12 (subset), RFC 8785, RFC 3339, UUID v7 (RFC 9562), optional RFC 3161.
- S3 Object Lock semantics as in MinIO and SeaweedFS.
- EU AI Act, GDPR, NIST AI RMF 1.0, ISO/IEC 42001 through the handover's cover codes (coverage.md).
