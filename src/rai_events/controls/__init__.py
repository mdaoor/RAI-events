"""Control rules as data and the control evaluator (governance-model.md 4, architecture.md 6.4).

    from rai_events.controls import load_rules, evaluate_events, starter_rules

    rules = starter_rules()                      # or load_rules("controls.yaml"), or the RAI server's bundle
    for v in evaluate_events(rules, events, {system_id: context}):
        print(v.control_id, v.verdict, v.reason)

Run as a service with `rai-events evaluator` (consumer group control-evaluator).
"""
from __future__ import annotations

from pathlib import Path

from .context import ContextError, ServerContext, StaticContext
from .evaluator import VERDICTS, Evaluator, Verdict
from .facts import MemoryFacts, SqliteFacts
from .rules import ControlRule, RuleError, RuleSet, bundle, load_rules
from .service import ControlEvaluator, evaluate_events
from .sources import SourceError, parse_source

CATALOG = Path(__file__).parent / "catalog"

__all__ = ["ControlEvaluator", "ControlRule", "ContextError", "Evaluator", "MemoryFacts", "RuleError", "RuleSet",
           "ServerContext", "SourceError", "SqliteFacts", "StaticContext", "VERDICTS", "Verdict", "bundle",
           "evaluate_events", "load_rules", "parse_source", "starter_rules", "CATALOG"]


def starter_rules() -> RuleSet:
    """The starter catalog shipped with rai-events (needs PyYAML: the [evaluator] extra)."""
    return load_rules(CATALOG / "starter.yaml")
