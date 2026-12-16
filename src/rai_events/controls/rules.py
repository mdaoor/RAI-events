"""Control rules as data (governance-model.md 4.4).

A rule says what must be true, where the expected and observed values come from, what counts as evidence and what
happens when it fails. Rules come as a list in YAML or JSON, or as a bundle from the RAI server:

    {"version": "config:3f1c...", "rules": [ {...}, ... ]}

Teams never write rules into their code: they emit facts, and the evaluator checks the facts against the rules.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..ids import sha256_hex
from . import expr
from .sources import Source, SourceError, parse_duration, parse_source

__all__ = ["ControlRule", "RuleSet", "RuleError", "load_rules", "KINDS", "GATES", "SEVERITIES"]

KINDS = ("event", "ci", "runtime", "attestation")
GATES = ("G0", "G1", "G2", "G3")
SEVERITIES = ("low", "medium", "high", "critical")
APPLIES = ("form", "risk_tier", "personal_data", "lifecycle_stage", "systems")
MATCH = ("group", "metric", "none")


class RuleError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _list(v: Any) -> list:
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


@dataclass
class ControlRule:
    id: str
    title: str
    expected: Source
    observed: Source
    rule: str
    kind: str = "event"
    owner: str = ""
    stage: str = ""
    applies: dict = field(default_factory=dict)
    mitigates: list = field(default_factory=list)
    refs: dict = field(default_factory=dict)
    match_by: list = field(default_factory=list)
    evidence_events: list = field(default_factory=list)
    evidence_files: list = field(default_factory=list)
    max_age: Any = None               # timedelta or None
    severity: str = "medium"
    block_gate: str | None = None
    open_risk: bool = False
    sensitive: bool = False           # expected and observed are sent as hashes only
    raw: dict = field(default_factory=dict)

    @property
    def event_types(self) -> set[str]:
        """Every event type whose arrival can change this rule's verdict."""
        out = {t for t in (self.expected.event_type, self.observed.event_type) if t}
        out.update(self.evidence_events)
        return out

    def applies_to(self, system: Mapping[str, Any]) -> tuple[bool, str]:
        """Whether the rule covers this system, and if not, why (shown with the not_applicable verdict)."""
        for key, allowed in self.applies.items():
            if key == "stage":
                continue
            vals = _list(allowed)
            have = system.get(key)
            if key == "systems":
                have = system.get("system_id")
            if key == "personal_data":
                if bool(have) not in [bool(v) for v in vals]:
                    return False, f"personal_data is {bool(have)}"
                continue
            if have is None:
                continue          # unknown counts as covered: an unknown tier never escapes a control
            if str(have) not in [str(v) for v in vals]:
                return False, f"{key} is {have}, the rule covers {', '.join(map(str, vals))}"
        return True, ""

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ControlRule":
        problems: list[str] = []
        rid = str(d.get("id") or "").strip()
        if not rid:
            problems.append("a rule needs an id")
        where = f"{rid or '?'}: "
        kind = d.get("kind", "event")
        if kind not in KINDS:
            problems.append(where + f"kind must be one of {', '.join(KINDS)}")
        srcs = {}
        for key in ("expected", "observed"):
            if key not in d:
                if key == "observed" and rid:
                    srcs[key] = parse_source(f"control:{rid}")       # the control's own observations
                    continue
                problems.append(where + f"{key} is required")
                continue
            try:
                srcs[key] = parse_source(d[key])
            except (SourceError, ValueError) as exc:
                problems.append(where + f"{key}: {exc}")
        text = str(d.get("rule") or "observed == expected")
        try:
            expr.compile_expr(text)
        except ValueError as exc:
            problems.append(where + f"rule: {exc}")
        applies = dict(d.get("applies") or {})
        for k in applies:
            if k not in APPLIES + ("stage",):
                problems.append(where + f"applies.{k} is not known; use {', '.join(APPLIES + ('stage',))}")
        match = _list(d.get("match_by"))
        for m in match:
            if m not in MATCH:
                problems.append(where + f"match_by {m!r}: use group, metric or none")
        ev = d.get("evidence") or {}
        try:
            max_age = parse_duration(ev.get("max_age"))
        except SourceError as exc:
            problems.append(where + f"evidence.max_age: {exc}")
            max_age = None
        fail = d.get("on_fail") or {}
        if fail.get("block_gate") not in (None,) + GATES:
            problems.append(where + f"on_fail.block_gate must be one of {', '.join(GATES)}")
        if fail.get("severity", "medium") not in SEVERITIES:
            problems.append(where + f"on_fail.severity must be one of {', '.join(SEVERITIES)}")
        refs = d.get("refs") or {}
        if not isinstance(refs, Mapping) or not all(isinstance(v, (list, tuple)) for v in refs.values()):
            problems.append(where + "refs must map a framework to a list of references")
        if problems:
            raise RuleError(problems)
        return cls(id=rid, title=str(d.get("title") or rid), expected=srcs["expected"], observed=srcs["observed"],
                   rule=text, kind=kind, owner=str(d.get("owner") or ""), stage=str(applies.get("stage") or ""),
                   applies=applies, mitigates=_list(d.get("mitigates")), refs={k: list(v) for k, v in refs.items()},
                   match_by=[m for m in match if m != "none"], evidence_events=[str(t) for t in _list(ev.get("events"))],
                   evidence_files=[str(f) for f in _list(ev.get("files"))], max_age=max_age,
                   severity=str(fail.get("severity", "medium")), block_gate=fail.get("block_gate"),
                   open_risk=bool(fail.get("open_risk")), sensitive=bool(d.get("sensitive")), raw=dict(d))


@dataclass
class RuleSet:
    version: str
    rules: list[ControlRule]

    def by_type(self, event_type: str) -> list[ControlRule]:
        return [r for r in self.rules if event_type in r.event_types]

    def get(self, rule_id: str) -> ControlRule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def bundle(self) -> dict:
        """The JSON form a server serves (GET /api/v1/control-rules/bundle); load_rules reads it back."""
        return {"version": self.version, "rules": [dict(r.raw) for r in self.rules]}

    def __iter__(self):
        return iter(self.rules)

    def __len__(self) -> int:
        return len(self.rules)


def _read(source: Any) -> Any:
    if isinstance(source, (str, Path)) and Path(source).exists():
        text = Path(source).read_text(encoding="utf-8")
        if str(source).endswith(".json"):
            return json.loads(text)
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - depends on the extra
            raise RuleError(["reading YAML rules needs PyYAML: pip install 'rai-events[evaluator]'"]) from exc
        return yaml.safe_load(text)
    return source


def load_rules(source: Any, version: str | None = None) -> RuleSet:
    """Rules from a file (YAML or JSON), a directory of such files, a list of rule dicts or a bundle dict.
    Every problem in every rule is reported at once. The version is the bundle's, else 'local:<sha12>' of the rules."""
    if isinstance(source, (str, Path)) and Path(source).is_dir():
        items: list = []
        for p in sorted(Path(source).glob("*.y*ml")) + sorted(Path(source).glob("*.json")):
            loaded = _read(p)
            items.extend(loaded.get("rules", []) if isinstance(loaded, Mapping) else loaded or [])
        data: Any = items
    else:
        data = _read(source)
    if isinstance(data, Mapping):
        version = version or data.get("version")
        items = data.get("rules") or []
    else:
        items = list(data or [])
    problems: list[str] = []
    rules: list[ControlRule] = []
    seen: set[str] = set()
    for d in items:
        try:
            r = ControlRule.from_dict(d)
        except RuleError as exc:
            problems.extend(exc.problems)
            continue
        if r.id in seen:
            problems.append(f"{r.id}: the id is used twice")
        seen.add(r.id)
        rules.append(r)
    if problems:
        raise RuleError(problems)
    return RuleSet(version or "local:" + sha256_hex(json.loads(json.dumps(items, default=str)))[:12], rules)


def bundle(rules: Iterable[Mapping[str, Any]], version: str | None = None) -> dict:
    """The JSON a server serves to evaluators: the rules and the version every verdict will name."""
    items = [dict(r) for r in rules]
    load_rules(items)          # refuse a bundle with a broken rule
    return {"version": version or "local:" + sha256_hex(json.loads(json.dumps(items, default=str)))[:12], "rules": items}
