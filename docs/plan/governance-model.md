# Governance model: risk-based approval, accountability, controls and evidence

This part of the plan describes how responsible AI (RAI) is run, from the first idea to retirement. The event system
records every step, but the steps themselves come first. Most of the records already exist in the RAI server
(`rai_registry` in `mdaoor/lightweight-RAI-server`): systems, risks, controls, policies, exceptions, approvals,
reviews, scans, incidents, vendors, value and evidence. This plan adds four things on top of them:

1. A **project approval** (gate G0) that is decided by risk, before any build starts.
2. A named **accountable person** for every risk, control, gate, condition and piece of evidence, tracked as events.
3. **Controls defined as data**, each with an expected value, an observed value and the evidence that proves it,
   checked automatically from events.
4. **Approval rules defined as data**, per gate and risk tier, so the approval that applies is always visible and
   versioned.

Everything below names what already exists (E) and what is new (N).

---

## 1. The RAI lifecycle

| # | Stage | What happens | Gate at the end | Accountable | Records it produces |
|---|---|---|---|---|---|
| 1 | Proposal | A business owner proposes an AI use case | none | Business owner | System (E), `usecase` events (N) |
| 2 | Screening | Legal and governance screen for prohibited practices, high-risk use (EU AI Act Annex III), personal data, AI Act role. The risk tier is set | none | Governance | Legal screen approval (E), risk tier (E) |
| 3 | Risk definition | Risks are identified and rated, each with an owner, linked controls and a treatment | **G0 Approval to build** (N) | Business owner, risk owners | Risks (E), controls (E), approval (E, new subject type `project`) |
| 4 | Exploration and build | Data science explores, builds and evaluates; the handover Part A is filled | **G1 Intake** (E) | DS / AI owner | Handover Part A (E), experiment, data, training and evaluation events (N) |
| 5 | Productionisation | Engineering builds the service and its runtime controls; Part B is filled | **G2 Production** (E) | Engineering owner | Handover Part B (E), release events (N), metric acceptance (E) |
| 6 | Support handover | Support takes over; Part C is filled | **G3 Support** (E) | Support owner | Handover Part C (E) |
| 7 | Operation | The system runs; monitoring, incidents, reviews, value tracking | none (continuous) | Business owner | Inference, monitoring, incident, review, value events |
| 8 | Change | A material change (retrain, model swap, new tool, new data) re-opens the gate it affects | the affected gate | Change requester, approvers | Change events (N), new approvals |
| 9 | Retirement | Decommissioning, data deletion, archiving, user notices | Retirement sign-off (N) | Business owner | Retirement events (N) |

The system's `lifecycle_stage` in the RAI server moves only by these events, so the board always matches what was
recorded.

---

## 2. Risk-based project approval (G0, new)

### 2.1 Why a gate before G1

Today the first gate is G1, when data science hands over to engineering. By then the money is spent and the data is
used. G0 asks the questions earlier, while saying no is still cheap: is this use allowed, what can go wrong, who
answers for each risk, and is the remaining risk acceptable for this tier?

### 2.2 Steps

1. **Propose.** The business owner registers the system (`rai.system.registered`, E) with purpose, users, data
   classes, expected value and form (`ml` or `genai`). This fills the handover `project`, `purpose` and
   `business_value` sections.
2. **Screen.** Privacy and governance record the legal screen (E, approval subject `system`, subject
   `legal_screen`). The outcome sets `risk_tier`: `minimal`, `limited`, `high` or `unacceptable`. An unacceptable use
   stops here (`rai.project.rejected`).
3. **Identify risks.** A risk workshop, plus risks proposed automatically from the handover answers, from scans and
   from vendor assessments (all of these exist today as "proposed" risks). Each risk is classified with the
   taxonomies the server already ships (NIST AI RMF function and characteristics, SAIF, harm types, categories).
4. **Assign owners.** Every risk gets one **risk owner** (accountable) and one **assessor** (risk function). A risk
   without an owner blocks G0.
5. **Rate and treat.** Inherent likelihood and impact, treatment (`mitigate`, `transfer`, `avoid`, `accept`),
   linked controls (each with its own owner), residual rating. The risk matrix and tolerance per tier stay in
   `config/risk_matrix.yaml`.
6. **Accept what is above tolerance.** A residual level above the tier's tolerance needs a `risk_acceptance`
   approval by `risk` or `governance`, never by the risk owner (separation of duties, E).
7. **Decide.** The approvers that the approval rules (section 5) name for this tier decide. The approval stores a
   snapshot of everything shown (risks, owners, controls, ratings, conditions), hashed and kept as evidence (E).
8. **Set conditions.** An approval can be conditional. Each condition becomes a tracked item with an owner and a due
   date (`rai.condition.set`, N). An open condition past its due date puts the approval at risk.

### 2.3 What makes G0 ready

The server computes readiness from data, and emits `rai.gate.readiness_changed` (N) every time it changes:

| Check | Source |
|---|---|
| Legal screen recorded, tier not `unacceptable` | approval `system/legal_screen` |
| At least one risk per required category for this tier and form | risk register, `approval_rules.yaml` |
| Every risk has an owner who is an active person | risk `owner`, person register |
| Every risk is assessed (inherent and residual) | risk ratings |
| Every `mitigate` risk has at least one control, and every control has an owner | risk-control links |
| Residual within tolerance, or a valid `risk_acceptance` approval | tolerance, approvals |
| DPIA started where personal data is used; FRIA where the AI Act requires it | registers (E) |
| Vendors used are approved or under assessment | vendor register (E) |

### 2.4 After approval

The approval is not a one-time stamp. These events turn it to **at risk**, notify the business owner and governance,
and can block the next gate:

- a risk rises above tolerance (`rai.risk.above_tolerance`, E)
- a risk or control owner leaves or is deactivated (`rai.ownership.vacated`, N)
- a control fails or its evidence goes stale (`rai.control.evaluated` with `fail` or `stale`, N)
- a condition is overdue (`rai.condition.overdue`, N)
- an exception expires (`rai.exception.expired`, N)
- a material change is requested (`rai.change.requested`, N)

---

## 3. Accountability

### 3.1 One accountable person per thing

| Thing | Accountable (exactly one) | Responsible (one or more) | Where it is stored |
|---|---|---|---|
| AI system | Business owner | DS owner, engineering owner, support owner | `system` (E) |
| Risk | Risk owner | Assessor, control owners | `risk.owner`, `risk.assessor` (E) |
| Control | Control owner | `implemented_by` team | `control.owner` (E) |
| Gate sign-off row | The role named in the design's sign-off table | Signer | handover sign-off tables, `signoff_roles` (E) |
| Approval condition | Condition owner | Named in the condition | new `condition` table (N) |
| Exception | Approver | Requester | `policy_exception` (E) |
| Evidence item | Producer (person or service) | | `evidence.produced_by` (E) |
| Dataset or data contract | Data owner | Data engineering | handover `contracts`, ContractRef (E) |
| Incident | Incident owner | Support, engineering | `incident.owner` (E) |
| Review | Review owner | Reviewer | `review_plan.owner` (E) |
| Vendor | Vendor owner | Assessor | `vendor.owner` (E) |

### 3.2 Ownership as events (new)

Ownership changes are recorded, not just overwritten:

- `rai.ownership.assigned`: who became accountable for what, assigned by whom.
- `rai.ownership.transferred`: from one person to another, with the reason. The new owner must accept
  (`accepted_by_new_owner: true`), so nobody becomes accountable without knowing.
- `rai.ownership.vacated`: the person left, was deactivated or lost the role. Every vacated item is listed on the
  governance board until it has a new owner.
- `rai.delegation.granted` and `rai.delegation.expired`: an owner lets someone act for them for a period. Delegation
  never transfers accountability, and approvals made under a delegation say so.

### 3.3 Separation of duties

Rules kept as data (`config/separation_of_duties.yaml`, N; one rule exists in code today):

- The risk owner cannot accept their own risk (E).
- The person who requests an approval cannot decide it (E for some subject types, made general).
- A control owner cannot be the only reviewer of that control's evidence.
- The person who deploys a release cannot sign its G2 governance row.
- An exception approver cannot be the owner of the control being waived.

A breach attempt is refused and recorded (`rai.access.denied`, N, security class).

### 3.4 RACI by stage

| Stage | Business owner | DS owner | Eng owner | Support owner | Risk | Privacy | Security | Governance |
|---|---|---|---|---|---|---|---|---|
| Proposal | A | C | C | | | | | I |
| Screening | C | C | | | C | R | | A |
| Risk definition | A | R | R | | R | C | C | C |
| G0 approval | A | I | I | | R | R (personal data) | R (high tier) | R |
| Build, G1 | I | A | R | | C | C | C | R |
| Productionise, G2 | R (metric acceptance) | C | A | C | C | R | R | R |
| Support, G3 | I | I | R | A | | | | C |
| Operation | A | C | R | R | C | C | C | C |
| Change | A | R | R | C | C | C | C | R |
| Retirement | A | C | R | R | | R (data deletion) | | R |

A = accountable, R = responsible, C = consulted, I = informed. The table is data (`config/raci.yaml`, N), shown on
each system's page, and used to route notifications.

---

## 4. Controls, their values and their evidence

### 4.1 The idea

A control is a rule that says what must be true, where the expected value comes from, where the observed value comes
from, and what counts as evidence. Teams never write controls into their code. They emit facts (events), and the
control engine checks the facts against the rules. Governance edits the rules on the admin page.

### 4.2 Four kinds of control

| Kind | Checked by | Example | Exists today as `enforcement` |
|---|---|---|---|
| `event` (N) | The control engine, from events | Fairness gap at evaluation is within the declared limit | new value |
| `ci` | A pipeline step that emits a result event | `ai-handover validate` passes for G2 | `ci` |
| `runtime` | A runtime policy (OPA) whose decisions are emitted as events | Agent tool writes need human approval | `runtime` |
| `attestation` | A named person confirms, with an uploaded document or a signed approval | Kill-switch drill done in the last 6 months | `attestation` |

All four end the same way: a `rai.control.evaluated` event with the verdict, and links to the evidence.

### 4.3 Where values come from

| Value | Sources |
|---|---|
| **Expected** (what was promised) | a handover input (`handover:evaluation.fairness[*].max_gap`), a policy parameter (`policy:POL-0007.max_latency_ms`), the risk tolerance for the tier (`tolerance:`), or a constant |
| **Observed** (what happened) | a field of an event (`event:rai.evaluation.completed.data.fairness[*].value`), an aggregate over a window (`max over 30d of rai.inference.window_summary.data.latency_p95_ms`), or the presence of an event (`exists rai.killswitch.tested within 180d`) |
| **Evidence** | the events used, which the recorder has already stored write-once, plus any files they point to (reports, SBOMs, signed documents) |

### 4.4 A control in YAML

```yaml
id: CTRL-FAIR-001
title: Fairness gap within the declared limit
owner: role:ds_owner                      # resolved per system to a person
kind: event
applies:
  form: [ml, genai]
  risk_tier: [limited, high]
  stage: evaluation
mitigates: [category:fairness]            # links to every risk in that category on the system
refs:                                     # added to the cover list of evaluation.fairness, not instead of it
  eu_ai_act: ["Art. 10(2)(f)", "Art. 15"]
  nist_ai_rmf: ["MEASURE 2.11"]
  iso_42001: ["A.7.4"]
expected: handover:evaluation.fairness[*].max_gap
observed: event:rai.evaluation.completed.data.fairness[*].value
match_by: group                           # pair expected and observed rows by their group label
rule: observed <= expected
evidence:
  events: [rai.evaluation.completed]
  max_age: P90D
  files: [report]                         # the event's report reference must exist and verify
on_fail:
  severity: high
  block_gate: G2
  open_risk: true                         # proposes a risk if none in this category is open
```

Expressions use the safe expression language the RAI server already uses for scan pass rules (comparisons,
`and`/`or`/`not`, dotted paths, no function calls), extended with `exists`, `count`, `max`, `min`, `avg` over a time
window. CEL is not used for now (decided Dec 16); it can be added later if a real control cannot be written.

### 4.5 Verdicts

| Verdict | Meaning | Effect |
|---|---|---|
| `pass` | Rule true, evidence present and fresh | none |
| `fail` | Rule false | on_fail actions, owner notified, approval at risk |
| `missing` | No observed value yet | blocks the gate the control applies to, once that gate is requested |
| `stale` | Last evidence older than `max_age` (or the control's review frequency, as the server does today) | owner notified, review opened |
| `waived` | An active exception covers it (E) | shows the exception and its expiry |
| `not_applicable` | `applies` excludes this system | shown greyed, with the reason |

Each evaluation emits `rai.control.evaluated` (N) with the control id and version, system, verdict, expected and
observed values (or their hashes when sensitive), and the ids and hashes of the evidence events. The verdict is itself
recorded as evidence, so an auditor can see what was checked, when, against which rule version, on which facts.

### 4.6 A notebook user's view

```python
from rai_events import rai

rai.init(system="credit-scoring")            # reads RAI_EVENTS_* settings; works offline in a notebook too

@rai.evaluation(suite="fairness-v3", dataset="loans_2026q3_test")
def evaluate(model, df):
    gaps = fairness_gaps(model, df)
    return {"fairness": [{"group": g, "value": v} for g, v in gaps.items()]}

evaluate(model, test_df)                     # emits rai.evaluation.started and rai.evaluation.completed
rai.controls()                               # shows this system's control verdicts in the notebook
```

The data scientist sees `CTRL-FAIR-001 pass` (or `fail` with the group and the gap) right after the run, before any
gate. That is the daily control the plan aims for: the same rule in the notebook, in CI and in production.

### 4.7 Control catalog and templates

- Organisation-level controls are templates (E: `scope: organisation`), applied to systems by `applies`.
- A starter catalog ships with the plan's phase 4, mapped to the frameworks the server already ships (EU AI Act,
  GDPR, NIST AI RMF, ISO 42001, Google SAIF and RAI, internal policy).
- Each handover section's controls (`controls` section, `controls` and `evidence` tables) are proposed into the
  register as system controls, as today, and can point at catalog rules.
- A rule that reads a handover input (`source: handover`, an input path) takes its framework references from that
  field's `cover` list in the design (AI Act and GDPR articles, NIST AI RMF, ISO/IEC 42001), the same list the form
  shows in its tooltip. So a verdict is filed under every requirement the input gives evidence for, without a second
  mapping to keep in step.

---

## 5. Approval rules as data

`config/approval_rules.yaml` (N) says, per gate and risk tier, who must approve and what must be true first. The
server already has `decide_roles` per subject type; this generalises it.

```yaml
G0:
  minimal:
    approvers: [business_owner, governance]
    requires:
      - legal_screen
      - risks.all_owned
      - risks.all_assessed
      - risks.residual_within_tolerance_or_accepted
  limited:
    inherit: minimal
    approvers_if:
      personal_data: [privacy]
  high:
    approvers: [business_owner, governance, risk, privacy, security]
    requires:
      - inherit: limited
      - registers.dpia: started
      - registers.fria: started_if_required
      - vendors.all_approved_or_assessing
      - risks.categories_covered: [fairness, privacy, security, safety, transparency, accountability]
    expires: P12M
  unacceptable:
    allowed: false
G2:
  high:
    approvers: [governance, business_owner, security, privacy]
    requires:
      - handover.gate_valid: G2
      - controls.all: [pass, waived]
      - conditions.none_overdue
      - metric_acceptance: approved
```

The rules file is versioned like a policy (draft, in review, approved). An approval records the rules version it
was decided under, so a later change to the rules never changes what an old approval meant.

---

## 6. New governance records in the RAI server

| Record | Fields | Why |
|---|---|---|
| `condition` | approval, owner, text, due, status, closed_by, evidence | conditional approvals become tracked work |
| `ownership_assignment` | object type and id, role (accountable or responsible), person, from, to, assigned_by, accepted_at | ownership history and vacated items |
| `delegation` | from person, to person, scope, from, to | acting for someone without moving accountability |
| `control_rule` | control, version, kind, applies, expected, observed, rule, evidence, on_fail, status | the YAML of 4.4, versioned |
| `control_verdict` | control, rule version, system, verdict, expected, observed, evidence event ids, evaluated_at | the latest verdict per control and system (history stays in the event store) |
| `approval_rules` | version, document, status, approval | section 5 |

Approval gets one new subject type, `project` (G0), and one new decision field, `rules_version`.

---

## 7. What a governance lead sees

For each system, one page:

- **Gate strip:** G0 to G3 and retirement, each ready, blocked (with the reasons) or signed (with who and when).
- **Risks:** heat map (E), each risk with its owner, residual level against tolerance, linked controls and their
  verdicts.
- **Controls:** verdict, last evidence time, owner, the rule in plain words, and a link to the events behind it.
- **Accountability:** every owner, vacated items first, delegations, open conditions.
- **Timeline:** every event for the system, filterable by stage, with the evidence hash chain checked.

Across systems, the board (E) gains columns for G0, controls failing, conditions overdue and vacated owners.
