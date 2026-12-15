# Open questions: options, pros, cons and recommendations

Each question from the README, with the choices, what each one gets and costs, and the recommendation. All ten were
decided by Mahmoud on Dec 16, 2026: question 1 on its own, questions 2 to 10 by agreeing with every recommendation.

## 1. Class granularity

- **A. One class per section and per table row (69 classes; inputs are typed attributes).**
  Pros: one class per section event, so classes and events match; rules that read two inputs (high risk needs a
  FRIA) sit in one class; a section is readable at once. Cons: cover lists and help text are attribute metadata;
  a section event carries the whole section even if one input changed (it lists the changed inputs).
- **B. One class per input (about 525 classes).**
  Pros: per-input methods, checks and history; per-input events. Cons: 525 classes to generate and test; rules across
  inputs need another layer; 525 event types instead of 38; auditors read evidence by section.

Recommendation: A. **Decision: A (Mahmoud, Dec 16).**

## 2. Object store and retention

- **A. SeaweedFS as the default, MinIO supported through the same S3 code.**
  Pros: Apache 2.0 and actively developed; its S3 gateway supports Object Lock with GOVERNANCE and COMPLIANCE modes,
  default bucket retention and legal hold. Cons: Object Lock must be set when the bucket is made; fewer people know
  it; the start-up probe and contract suite must prove lock behaviour on each version.
- **B. MinIO as the default.**
  Pros: the most used S3-compatible store, well known Object Lock. Cons: the community edition went into maintenance
  mode in December 2025 (no new features, security fixes case by case, paid edition encouraged); AGPL licence.

Retention defaults: governance evidence 10 years (EU AI Act keeps technical documentation and QMS records 10 years),
security 3 years, operational 12 months, inference samples 6 months (logs of high-risk systems at least 6 months).
Pros: covers the AI Act periods; short inference retention keeps personal data low. Cons: 10 years of governance
evidence needs storage planning; legal must confirm local periods (Egypt, Saudi Arabia, UAE).

Recommendation: A, with these retention defaults set as config. **Decision: the recommendation (Mahmoud, Dec 16).**

## 3. Custom event types

- **A. Allow a company prefix (`acme.*`) next to `rai.*`, registered in the schema registry.**
  Pros: teams add their own events without a fork; the same envelope, recorder and chain. Cons: event sprawl; the
  evaluator ignores a custom type unless a control rule names it.
- **B. Only `rai.*`; new types go through a plan change.**
  Pros: one clean catalog. Cons: slow; teams send their events somewhere else.

Recommendation: A, with two rules: custom types can never use `rai.*`, and a custom type proves a control only when
a control rule names it. **Decision: the recommendation (Mahmoud, Dec 16).**

## 4. Inference sampling

- **A. 1% of requests plus 5-minute summaries; always record guardrail hits, tool writes, human reviews and errors.
  Per-system override.** Pros: low volume and cost; little personal data; the events that matter for risk are never
  sampled away. Cons: a rare bad answer can be missed unless a guardrail or error catches it.
- **B. Record every request.** Pros: full replay. Cons: large volume and storage; much more personal data to protect;
  Kafka and recorder load grows with traffic.

High-risk systems keep their full automatic logs (AI Act Article 12) in their own log store, named in the handover
(`logging.log_store`); events carry request ids and hashes that point to it.

Recommendation: A, with a higher default rate set by risk tier (for example 5% for high risk). **Decision: the recommendation (Mahmoud, Dec 16).**

## 5. Schema formats

- **A. JSON Schema only.** Pros: one source of truth; matches CloudEvents JSON, the admin page and the handover
  design; any language reads it. Cons: bigger messages than binary; no binary schema evolution on Kafka.
- **B. JSON Schema plus Avro or Protobuf on Kafka.** Pros: smaller, faster messages; Kafka tools understand Avro.
  Cons: two formats to keep in step; needs a second registry (Confluent, Karapace or Apicurio).

Recommendation: A now. Add generated Avro later only if Kafka volume needs it. **Decision: the recommendation (Mahmoud, Dec 16).**

## 6. Where the schema registry and gateway run

- **A. Their own small service from this repo.** Pros: deploys and scales apart from the RAI server; inference
  traffic never loads the governance server; the RAI server stays light. Cons: one more service to run and secure;
  shares auth with the RAI server.
- **B. Inside the RAI server.** Pros: one deployment, one database, one login. Cons: ties the two release cycles; a
  traffic spike on the gateway slows approvals; the server grows heavier.
- **C. Both (embedded for small installs, separate for large).** Pros: flexible. Cons: two ways to test and support.

Recommendation: A. **Decision: the recommendation (Mahmoud, Dec 16).**

## 7. Organisation records in the RAI server

Quality management system, AI literacy, approval rules and feedback records, added in phase 6.

- **A. Add them.** Pros: closes 11 NIST AI RMF subcategories; covers AI Act Article 17 (QMS) and Article 4 (AI
  literacy) with events. Cons: more server scope; each record needs an owner in the organisation, not a project team.
- **B. Leave them to other tools.** Pros: smaller server. Cons: those 11 subcategories have no evidence in the chain.

Recommendation: A. **Decision: the recommendation (Mahmoud, Dec 16).**

## 8. Handover 3.11

The 10 per-system items in coverage.md section 3 (MAP 1.2, 1.6, 4.2, 5.2, MEASURE 2.2, 2.12, 3.2, 4.1, MANAGE 2.1,
2.3).

- **A. Add them; required for high-risk systems, optional for others.** Pros: closes the rest of the NIST AI RMF
  per system; low-risk teams are not slowed. Cons: a longer form; the form, rules and tests change again.
- **B. Add them as required for all.** Pros: full coverage everywhere. Cons: more work for every low-risk project.
- **C. Leave them out.** Pros: no form change. Cons: 10 subcategories stay without evidence.

Recommendation: A. **Decision: the recommendation (Mahmoud, Dec 16).**

## 9. Rule language

- **A. The RAI server's safe expressions only.** Pros: one language that already exists and is tested; no new
  dependency. Cons: less expressive (no list macros, limited functions).
- **B. Also CEL.** Pros: a standard (used by Kubernetes and Envoy), richer expressions. Cons: two languages to teach
  and test; Python CEL libraries are less mature than Go's.

Recommendation: A now, CEL later only if a real control cannot be written. **Decision: the recommendation (Mahmoud, Dec 16).**

## 10. Extra integrity

- **A. Hash chain plus daily anchor in the RAI server audit log now; RFC 3161 timestamps and producer signatures
  later.** Pros: simple; no outside service or keys. Cons: an insider with access to both stores could in theory
  rewrite history.
- **B. Add RFC 3161 timestamps and signatures now.** Pros: proof an outside party can check; stronger for audits.
  Cons: depends on a timestamp authority (outside service, maybe paid); key management for signatures.

Recommendation: A, and add the timestamps in a later phase or when an auditor asks. **Decision: the recommendation (Mahmoud, Dec 16).**
