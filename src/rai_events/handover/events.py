"""Handover versions as events (events.md part 3).

    from rai_events.handover import Handover
    from rai_events.handover.events import handover_events

    old = Handover.from_yaml("credit.handover.yaml@main")      # the version before, or None for the first one
    new = Handover.from_yaml("credit.handover.yaml")
    for event in handover_events(new, old, handover_version="7", author="ci:credit-scoring"):
        rai.emit(event)

What comes out, in this order:

- ``rai.handover.created`` when there is no older version;
- one ``rai.handover.<section>_declared`` for every section that changed (every section of the form the first
  time), with the whole section, its sha256, the record's sha256 and the input paths that changed;
- ``rai.handover.row_added``, ``row_changed`` and ``row_removed`` for the rows of the 31 tables, keyed by the
  table's unique column (or its first column), so a consumer can follow one risk or one sign-off;
- ``rai.handover.validated`` (and ``rai.handover.gate_ready`` when a gate passes) for the gate results you pass in,
  or that ai-handover works out when it is installed and you ask for ``gates``.

Event ids are derived from the system, the handover version and what the event is about, so the CI job and the
RAI server can both send the same change and the recorder counts it once.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from ..envelope import make_event
from ..ids import derived_id, sha256_hex
from ._runtime import HandoverBase, HandoverError, InputPath, diff

__all__ = ["handover_events", "record_sha256", "row_key", "section_sha256", "gate_results", "SOURCE"]

SOURCE = "/ai-handover/ci"


def record_sha256(h: HandoverBase) -> str:
    """sha256 of every section of the form, in the stored form ai-handover writes (no timestamps)."""
    return sha256_hex({s.id: h.section_values(s.id) for s in h.SECTIONS if s.applies(h.form)})


def section_sha256(h: HandoverBase, section_id: str) -> str:
    return sha256_hex(h.section_values(section_id))


def _key_column(columns: list) -> str:
    for c in columns:
        if c.unique or c.type in ("auto_id", "uuid"):
            return c.id
    return columns[0].id


def row_key(columns: list, row: Mapping[str, Any], seen: dict[str, int] | None = None) -> str:
    """The key of one table row: its unique column, else its first column; repeats get ``#2``, ``#3``."""
    base = str(row.get(_key_column(columns)) or "").strip() or "row"
    if seen is None:
        return base
    seen[base] = seen.get(base, 0) + 1
    return base if seen[base] == 1 else f"{base}#{seen[base]}"


def _rows(h: HandoverBase | None, section_id: str, field) -> dict[str, dict]:
    if h is None or not h.section_spec(section_id).applies(h.form):
        return {}
    rows = h.section_values(section_id).get(field.id) or []
    seen: dict[str, int] = {}
    return {row_key(field.columns, r, seen): r for r in rows}


def gate_results(h: HandoverBase, gates: Iterable[str], today: str | None = None) -> dict[str, dict]:
    """``{gate: {"passed", "missing", "problems"}}`` from ai-handover's own rules (needs ai-handover installed)."""
    out = {}
    for gate in gates:
        problems = [p for p in h.problems(gate, today) if p.gate == gate]
        out[gate] = {"passed": not problems,
                     "missing": sorted({str(p.path) for p in problems}),
                     "problems": sorted({f"{p.path}: {p.problem}" for p in problems})}
    return out


def handover_events(new: HandoverBase, old: HandoverBase | None = None, *, handover_version: str, author: Any,
                    source: str = SOURCE, env: str = "dev", gates: Mapping[str, Mapping[str, Any]] | None = None,
                    tool_version: str | None = None, ci_run_url: str | None = None, starter: str | None = None,
                    time: str | None = None, sensitivity: str = "internal", **attributes: Any) -> list[dict]:
    """The events that tell the bus what changed from ``old`` to ``new`` (see the module docstring).

    ``gates`` is ``{gate: {"passed": bool, "missing": [...], "problems": [...]}}``, as :func:`gate_results` gives
    it; leave it out to send no gate results. Extra keyword arguments become envelope attributes (``release``,
    ``correlationid``, ...)."""
    if old is not None and type(old).DESIGN is not type(new).DESIGN:
        raise HandoverError("the older version is in another design: upgrade it first (rai.handover.upgraded)")
    if old is not None and old.system_id != new.system_id:
        raise HandoverError(f"the two versions are of different systems ({old.system_id} and {new.system_id})")
    sid = new.system_id
    if not sid:
        raise HandoverError("the handover has no project.system_id")
    version = str(handover_version)
    design_version = new.design_ref()["version"]
    record = record_sha256(new)
    out: list[dict] = []

    def add(event_type: str, data: dict, *key: str) -> None:
        out.append(make_event(event_type, data, source=source, env=env, systemid=sid, sensitivity=sensitivity,
                              time=time, id=derived_id(sid, version, event_type, *key), subject=sid,
                              **attributes))

    if old is None:
        add("rai.handover.created", {"system_id": sid, "form": new.form, "design_version": design_version,
                                     "starter": starter, "author": author})
        changed = {s.id: [InputPath(section=s.id, field=f.id) for f in s.fields if f.applies(new.form)]
                   for s in new.SECTIONS if s.applies(new.form)}
    else:
        changed = diff(old, new)

    for s in new.SECTIONS:
        if s.id not in changed:
            continue
        add(f"rai.handover.{s.id}_declared", {
            "system_id": sid, "handover_version": version, "design_version": design_version,
            "record_sha256": record, "section_sha256": section_sha256(new, s.id),
            "changed": [str(p) for p in changed[s.id]], "author": author, "gate": s.gate,
            "section": new.section_values(s.id)}, s.id)
        for f in s.fields:
            if f.type != "table" or not f.applies(new.form):
                continue
            before, after = _rows(old, s.id, f), _rows(new, s.id, f)
            for key, row in after.items():
                where = {"system_id": sid, "section": s.id, "table": f.id, "row_key": key, "author": author}
                if key not in before:
                    add("rai.handover.row_added", {**where, "row": row}, s.id, f.id, key)
                elif before[key] != row:
                    cells = [{"column": c.id, "old_sha256": sha256_hex(before[key].get(c.id)),
                              "new_sha256": sha256_hex(row.get(c.id)), "new": row.get(c.id)}
                             for c in f.columns if before[key].get(c.id) != row.get(c.id)]
                    add("rai.handover.row_changed", {**where, "changed": cells}, s.id, f.id, key)
            for key in before:
                if key not in after:
                    add("rai.handover.row_removed", {"system_id": sid, "section": s.id, "table": f.id,
                                                     "row_key": key, "author": author}, s.id, f.id, key)

    for gate, res in (gates or {}).items():
        add("rai.handover.validated", {
            "system_id": sid, "gate": gate, "passed": bool(res.get("passed")),
            "missing": list(res.get("missing") or []), "problems": list(res.get("problems") or []),
            "tool_version": tool_version or "", "ci_run_url": ci_run_url or ""}, "validated", gate)
        if res.get("passed"):
            add("rai.handover.gate_ready", {"system_id": sid, "gate": gate, "record_sha256": record},
                "gate_ready", gate)
    return out
