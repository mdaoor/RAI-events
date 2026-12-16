"""Which events give evidence for which handover section.

A handover section says what a system will do (``rai.handover.<section>_declared``). The events here show that it
was done: the data quality checks that back the data section, the training run behind the model section, the kill
switch test behind the release section. :data:`SECTION_EVIDENCE` lists them for all 38 sections of the design,
and :func:`linked_evidence` files a stream of recorded events under the sections they back, for one system.

    from rai_events.links import linked_evidence
    links = linked_evidence(events, system_id="b8636...")
    links["data"]          # ids of the events that back the data governance section
    missing_links(links, form="ml")   # sections of the form that nothing backs yet

An entry is an event type, or an event type with data fields it must match, such as a sign-off section that only
counts approvals for its own gate. A control verdict (``rai.control.evaluated``) also counts for every section its
rule reads (``expected: handover:evaluation.fairness...``), when the rules are given.

The recorder files each segment under the same sections (``evidence_sections`` in its index record), so the RAI
server can list the evidence for a section without reading the events.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

__all__ = ["SECTION_EVIDENCE", "linked_evidence", "missing_links", "sections_for_type", "rule_sections"]

Entry = "str | tuple[str, dict]"


def _gate(gate: str) -> list:
    return [("rai.handover.signed_off", {"gate": gate}), ("rai.approval.recorded", {"subject": gate}),
            ("rai.handover.gate_ready", {"gate": gate})]


SECTION_EVIDENCE: dict[str, list] = {
    # G1, Part A
    "project": ["rai.system.registered", "rai.release.created", "rai.review.completed"],
    "purpose": ["rai.usecase.screened", "rai.inference.served", "rai.users.notified"],
    "business_value": ["rai.value.snapshot_recorded", "rai.value.actual_reported"],
    "regulatory": ["rai.usecase.screened", "rai.conformity.declared", "rai.registration.recorded"],
    "solution_architecture": ["rai.build.completed", "rai.release.created"],
    "contracts": ["rai.contract.published", "rai.data_quality.checked"],
    "low_level_design": ["rai.step.completed", "rai.step.failed"],
    "provider": ["rai.vendor.use_recorded", "rai.config.hashed", "rai.evaluation.completed"],
    "config": ["rai.config.hashed", "rai.config.integrity_checked", "rai.prompt.released"],
    "agents": ["rai.tool.invoked", "rai.step.completed"],
    "data": ["rai.dataset.registered", "rai.data_quality.checked", "rai.data_pii.scanned", "rai.data_bias.examined",
             "rai.dataset.accessed"],
    "knowledge": ["rai.knowledge.indexed"],
    "model": ["rai.training.completed", "rai.model.registered", "rai.experiment.completed"],
    "tools": ["rai.tool.invoked", ("rai.policy.decided", {"package": "rai.tools"})],
    "third_party": ["rai.vendor.use_recorded", "rai.vendor.assessment_completed"],
    "evaluation": ["rai.evaluation.completed", "rai.redteam.completed", "rai.robustness.tested",
                   "rai.evaluation.judge_calibrated"],
    "risks": ["rai.risk.assessed", "rai.risk.created", "rai.risk.accepted"],
    "controls": ["rai.control.evaluated", "rai.evidence.external_recorded"],
    "oversight": ["rai.human.reviewed", "rai.oversight.trained"],
    "g1_signoff": _gate("G1"),
    # G2, Part B
    "architecture": ["rai.deployment.completed", "rai.inference.window_summary"],
    "runtime_controls": ["rai.guardrail.triggered", "rai.policy.decided"],
    "automation": ["rai.build.completed", "rai.gate.checked", "rai.handover.validated"],
    "metric_acceptance": ["rai.evaluation.accepted"],
    "governance": ["rai.approval.recorded", "rai.exception.granted", "rai.conformity.declared",
                   "rai.handover.validated"],
    "logging": ["rai.retention.observed", "rai.audit.chain_verified"],
    "monitoring": ["rai.monitor.reported", "rai.monitor.breached", "rai.model.drift_detected"],
    "security": ["rai.build.completed", "rai.scan.completed", "rai.redteam.completed"],
    "release": ["rai.deployment.completed", "rai.killswitch.tested", "rai.deployment.rolled_back"],
    "error_catalogue": ["rai.error.occurred"],
    "g2_signoff": _gate("G2"),
    # G3, Part C
    "service": ["rai.inference.window_summary", "rai.monitor.reported"],
    "alerts": ["rai.alert.fired"],
    "incident": ["rai.incident.reported", "rai.incident.opened", "rai.incident.closed"],
    "changes": ["rai.change.requested", "rai.change.approved"],
    "post_market_monitoring": ["rai.feedback.received", "rai.feedback.actioned", "rai.corrective_action.taken"],
    "decommission": ["rai.retirement.started", "rai.retirement.completed", "rai.killswitch.tested"],
    "g3_signoff": _gate("G3"),
}


def _entry(e: Any) -> tuple[str, dict]:
    return (e, {}) if isinstance(e, str) else (e[0], dict(e[1]))


def sections_for_type(event_type: str) -> list[str]:
    """Sections an event of this type can back (ignoring the data each entry must match), in design order."""
    return [s for s, entries in SECTION_EVIDENCE.items() if any(_entry(e)[0] == event_type for e in entries)]


def rule_sections(rule: Any) -> set[str]:
    """Handover sections a control rule reads: from ``handover:<section>...`` in its expected or observed value."""
    out: set[str] = set()

    def walk(v: Any) -> None:
        if isinstance(v, str) and v.startswith("handover:"):
            out.add(v[len("handover:"):].split(".", 1)[0].split("[", 1)[0])
        elif isinstance(v, Mapping):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)

    raw = getattr(rule, "raw", None) or (rule if isinstance(rule, Mapping) else {})
    walk(raw.get("expected"))
    walk(raw.get("observed"))
    return out


def _matches(event: Mapping[str, Any], wanted: dict) -> bool:
    data = event.get("data") or {}
    return all(data.get(k) == v for k, v in wanted.items())


def linked_evidence(events: Iterable[Mapping[str, Any]], system_id: str | None = None,
                    rules: Iterable[Any] = ()) -> dict[str, list[str]]:
    """``{section: [event ids]}``: the recorded events that back each section, for one system (or all of them).

    Handover declarations and row events are left out: they say what was planned, not that it happened."""
    by_rule = {getattr(r, "id", None) or r.get("id"): rule_sections(r) for r in rules}
    out: dict[str, list[str]] = {}
    for ev in events:
        etype = str(ev.get("type", ""))
        if etype.startswith("rai.handover.") and (etype.endswith("_declared") or ".row_" in etype):
            continue
        data = ev.get("data") or {}
        sid = ev.get("systemid") or data.get("system_id")
        if system_id is not None and sid != system_id:
            continue
        hits: list[str] = []
        for section, entries in SECTION_EVIDENCE.items():
            for e in entries:
                t, wanted = _entry(e)
                if t == etype and _matches(ev, wanted):
                    hits.append(section)
                    break
        if etype == "rai.control.evaluated":
            hits += sorted(by_rule.get(data.get("control_id"), set()) - set(hits))
        for section in hits:
            out.setdefault(section, []).append(str(ev.get("id")))
    return out


def missing_links(links: Mapping[str, list], form: str | None = None, sections: Iterable[str] | None = None) -> list[str]:
    """Sections (of the form, or the ones given) that no event backs yet, in design order."""
    if sections is None:
        from .handover import Handover
        sections = [s.id for s in Handover.SECTIONS if form is None or s.applies(form)]
    return [s for s in sections if not links.get(s)]
