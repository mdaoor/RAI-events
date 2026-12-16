"""Checks that control rules read real things, and what each rule gives evidence for.

`check_rule` refuses a rule that names an event type that is not in the catalog, a data field the type's schema does
not have, or a handover input the newest design does not have. CI runs it over the starter catalog
(tests/test_controls_coverage.py), so a renamed field breaks the build instead of a control quietly reading nothing.

`cover` gives a rule's framework references: its own `refs`, plus the cover list of the handover input it reads
(the same codes the form shows in the input's tooltip), so a verdict is filed under every requirement the input gives
evidence for without a second mapping to keep in step (governance-model.md 4.7).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from ..envelope import SchemaStore, store
from .rules import ControlRule, RuleSet
from .sources import Source

__all__ = ["check_rule", "check_rules", "cover", "handover_spec"]


def _props(schema: dict, schemas: SchemaStore, depth: int = 0) -> dict:
    """The properties a (data or block) schema allows, following $ref, allOf and anyOf."""
    if depth > 6 or not isinstance(schema, dict):
        return {}
    out: dict = {}
    ref = schema.get("$ref")
    if isinstance(ref, str):
        out.update(_props(_deref(ref, schemas), schemas, depth + 1))
    for key in ("allOf", "anyOf", "oneOf"):
        for sub in schema.get(key) or []:
            out.update(_props(sub, schemas, depth + 1))
    out.update(schema.get("properties") or {})
    return out


def _deref(ref: str, schemas: SchemaStore) -> dict:
    base, _, frag = ref.partition("#")
    # Event schemas point into the shared blocks by full id; the blocks point at each other with "#/$defs/...".
    doc = schemas.blocks if base in ("", schemas.blocks.get("$id")) or base.startswith("rai:schema:blocks") else {}
    for part in [p for p in frag.split("/") if p]:
        doc = doc.get(part, {}) if isinstance(doc, dict) else {}
    return doc if isinstance(doc, dict) else {}


def _walk(schema: dict, path: list, schemas: SchemaStore) -> str | None:
    """None when the path fits the schema, else the first part that does not."""
    cur = schema
    for part in path:
        if part == "*" or isinstance(part, int):
            items = cur.get("items") if isinstance(cur, dict) else None
            if items is None and isinstance(cur, dict) and "$ref" in cur:
                items = _deref(cur["$ref"], schemas).get("items")
            if not isinstance(items, dict):
                return f"{part!s} (not a list)"
            cur = items
            continue
        props = _props(cur, schemas)
        if part not in props:
            if isinstance(cur, dict) and cur.get("additionalProperties") is True and not props:
                return None
            return str(part)
        cur = props[part] if isinstance(props[part], dict) else {}
        if "$ref" in cur and not cur.get("properties"):
            cur = {**_deref(cur["$ref"], schemas), **{k: v for k, v in cur.items() if k != "$ref"}}
    return None


@lru_cache(maxsize=1)
def _handover():
    from ..handover.current import Handover
    return Handover


def handover_spec(path: list):
    """The FieldSpec of the input (or table column) a handover: source reads, or raise."""
    names = [p for p in path if p != "*" and not isinstance(p, int)]
    if len(names) < 2:
        raise ValueError("a handover input is section.field or section.table[*].column")
    spec = _handover().spec(f"{names[0]}.{names[1]}")
    if len(names) > 2:
        spec = spec.column_spec(str(names[2]))
    return spec


def _check_source(rule: ControlRule, name: str, src: Source, schemas: SchemaStore) -> list[str]:
    where = f"{rule.id}: {name}"
    if src.kind == "handover":
        try:
            handover_spec(src.path)
        except Exception as exc:  # noqa: BLE001 - HandoverError or a bad path
            return [f"{where}: {exc}"]
        return []
    if src.kind in ("event", "control"):
        info = schemas.info(src.ref)
        if info is None:
            return [f"{where}: unknown event type {src.ref}"]
        if src.path:
            bad = _walk(schemas.schema(src.ref), list(src.path), schemas)
            if bad is not None:
                return [f"{where}: {src.ref} data has no field {bad!r}"]
    return []


def check_rule(rule: ControlRule, schemas: SchemaStore | None = None) -> list[str]:
    schemas = schemas or store()
    problems = _check_source(rule, "expected", rule.expected, schemas)
    problems += _check_source(rule, "observed", rule.observed, schemas)
    for t in rule.evidence_events:
        if schemas.info(t) is None:
            problems.append(f"{rule.id}: evidence.events names unknown type {t}")
    if not rule.refs and not cover(rule):
        problems.append(f"{rule.id}: no framework reference (refs, or a handover input with a cover list)")
    return problems


def check_rules(rules: RuleSet, schemas: SchemaStore | None = None) -> list[str]:
    schemas = schemas or store()
    return [p for r in rules for p in check_rule(r, schemas)]


def cover(rule: ControlRule) -> list[str]:
    """Framework codes from the handover inputs the rule reads (e.g. 'AIA 10(2)(f)', 'NIST MEASURE 2.11')."""
    out: list[str] = []
    for src in (rule.expected, rule.observed):
        if src.kind == "handover":
            try:
                out.extend(c for c in handover_spec(src.path).cover if c not in out)
            except Exception:  # noqa: BLE001 - an unknown input has no cover; check_rule reports it
                pass
    return out


def summary(rules: RuleSet) -> list[dict[str, Any]]:
    """One row per rule for docs and the admin page: id, kind, gate it blocks, what it reads, its references."""
    return [{"id": r.id, "title": r.title, "kind": r.kind, "block_gate": r.block_gate, "severity": r.severity,
             "expected": r.expected.describe(), "observed": r.observed.describe(), "refs": r.refs, "cover": cover(r)}
            for r in rules]
