"""Every control rule in the starter catalog reads things that exist (governance-model.md 4.7).

A renamed event field or handover input must break the build, not leave a control quietly reading nothing.
"""
import pytest

from rai_events.controls import ControlRule, starter_rules
from rai_events.controls.coverage import check_rule, check_rules, cover, handover_spec
from rai_events.envelope import store

RULES = list(starter_rules())


def test_the_starter_catalog_has_no_problems():
    assert check_rules(starter_rules()) == []


@pytest.mark.parametrize("rule", RULES, ids=[r.id for r in RULES])
def test_each_rule_reads_known_types_and_names_its_frameworks(rule):
    for t in rule.event_types:
        assert store().info(t) is not None, t
    assert rule.refs, f"{rule.id} has no refs"
    assert {"eu_ai_act", "nist_ai_rmf"} <= set(rule.refs), f"{rule.id} should name the AI Act and the NIST AI RMF"


@pytest.mark.parametrize("rule", [r for r in RULES if r.block_gate], ids=lambda r: r.id)
def test_a_blocking_rule_says_what_it_blocks(rule):
    assert rule.block_gate in ("G0", "G1", "G2", "G3") and rule.severity in ("medium", "high", "critical")


def test_handover_inputs_resolve_with_their_cover_lists():
    spec = handover_spec(["evaluation", "fairness", "*", "threshold"])
    assert spec.cover
    fair = next(r for r in RULES if r.id == "CTRL-FAIR-001")
    assert "AIA 10(2)(f)" in cover(fair)


def _rule(**kw):
    base = {"id": "X-1", "title": "t", "kind": "event", "refs": {"nist_ai_rmf": ["MEASURE 2.11"]},
            "expected": 0.1, "observed": "event:rai.evaluation.completed.data.passed"}
    return ControlRule.from_dict({**base, **kw})


@pytest.mark.parametrize("change,needle", [
    ({"observed": "event:rai.evaluation.complete.data.passed"}, "unknown event type"),
    ({"observed": "event:rai.evaluation.completed.data.fairness[*].vaule"}, "vaule"),
    ({"observed": "event:rai.evaluation.completed.data.passed[*]"}, "not a list"),
    ({"expected": "handover:evaluation.fairness[*].thresh"}, "thresh"),
    ({"expected": "handover:evaluaton.fairness[*].threshold"}, "evaluaton"),
    ({"evidence": {"events": ["rai.nothing.here"]}}, "rai.nothing.here"),
    ({"refs": {}}, "no framework reference"),
])
def test_broken_rules_are_refused(change, needle):
    problems = check_rule(_rule(**change))
    assert any(needle in p for p in problems), problems


def test_block_refs_are_followed():
    """fairness items are GroupMetric, which extends Metric through allOf: both sets of fields resolve."""
    assert check_rule(_rule(observed="event:rai.evaluation.completed.data.fairness[*].group")) == []
    assert check_rule(_rule(observed="event:rai.evaluation.completed.data.fairness[*].threshold")) == []
