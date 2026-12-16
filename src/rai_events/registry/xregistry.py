"""Import and export: a folder of `*.schema.json` files, and CloudEvents xRegistry JSON (CNCF xRegistry schema and
message registries), so Apicurio, Karapace or another registry can take over later.

Export: one schema group per stage; each type is a schema whose versions carry the JSON Schema inline
(`format: JsonSchema/draft/2020-12`), and a message group per stage whose messages bind the CloudEvents `type` to
that schema. xRegistry version ids are counters (1, 2, ...); our semantic version travels in `labels.semver`.

Import never activates anything: each new or changed schema becomes a draft, checked like an edit in the admin page.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..envelope import EVIDENCE_CLASSES, STAGES
from .store import EventType, Person, Registry, RegistryError, SchemaVersion, _ver

FORMAT = "JsonSchema/draft/2020-12"
SPEC = "1.0-rc1"


def export_xregistry(reg: Registry, *, include_inactive: bool = False) -> dict:
    groups: dict[str, dict] = {}
    messages: dict[str, dict] = {}
    with reg.Session() as s:
        for row in s.execute(select(EventType).order_by(EventType.type)).scalars():
            if row.status == "draft" and not include_inactive:
                continue
            versions = [v for v in reg._versions(s, row.type)
                        if include_inactive or v.status in ("active", "superseded")]
            if not versions:
                continue
            g = groups.setdefault(row.stage, {"schemagroupid": row.stage, "schemas": {}})
            vmap = {}
            for n, v in enumerate(versions, start=1):
                vmap[str(n)] = {"versionid": str(n), "format": FORMAT, "schema": v.schema,
                                "labels": {"semver": v.version, "status": v.status},
                                "createdat": v.created_at, "description": v.comment or None}
            latest = max(vmap, key=int)
            g["schemas"][row.type] = {
                "schemaid": row.type, "name": row.type, "description": row.description or None,
                "labels": {"stage": row.stage, "evidenceclass": row.evidenceclass, "status": row.status,
                           "protected": str(row.protected).lower(), "compat": row.compat, "owner": row.owner},
                "versionid": latest, "format": FORMAT, "schema": vmap[latest]["schema"],
                "versionscount": len(vmap), "versions": vmap}
            mg = messages.setdefault(row.stage, {"messagegroupid": row.stage, "envelope": "CloudEvents/1.0",
                                                 "messages": {}})
            mg["messages"][row.type] = {
                "messageid": row.type, "envelope": "CloudEvents/1.0",
                "envelopemetadata": {"type": {"value": row.type}, "specversion": {"value": "1.0"}},
                "dataschemaformat": FORMAT, "dataschemauri": f"#/schemagroups/{row.stage}/schemas/{row.type}"}
    clean = json.loads(json.dumps({"specversion": SPEC, "registryid": "rai-events",
                                   "schemagroups": dict(sorted(groups.items())),
                                   "messagegroups": dict(sorted(messages.items()))}))
    return _drop_none(clean)


def _drop_none(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _drop_none(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_drop_none(v) for v in obj]
    return obj


def import_xregistry(reg: Registry, person: Person, doc: dict) -> dict:
    """Make drafts from an xRegistry document. Returns what was created, unchanged and refused."""
    if not isinstance(doc, dict) or not isinstance(doc.get("schemagroups"), dict):
        raise RegistryError(422, "not an xRegistry schema registry document (no schemagroups)", kind="invalid")
    report: dict[str, list] = {"types_created": [], "drafts": [], "unchanged": [], "refused": []}
    for gid, group in doc["schemagroups"].items():
        for sid, res in (group.get("schemas") or {}).items():
            labels = res.get("labels") or {}
            versions = res.get("versions") or {res.get("versionid", "1"): res}
            ordered = sorted(versions.values(), key=lambda v: _key(v))
            for v in ordered:
                if v.get("format", FORMAT) not in (FORMAT, "JsonSchema/draft-2020-12", "JsonSchema"):
                    report["refused"].append({"type": sid, "reason": f"format {v.get('format')} is not JSON Schema"})
                    continue
                _import_one(reg, person, sid, v.get("schema"), stage=labels.get("stage") or gid,
                            evidenceclass=labels.get("evidenceclass") or "operational", owner=labels.get("owner", ""),
                            description=res.get("description") or "", report=report)
    return report


def _key(v: dict) -> tuple:
    semver = (v.get("labels") or {}).get("semver")
    if semver:
        try:
            return (0, _ver(semver))
        except ValueError:
            pass
    vid = str(v.get("versionid", "0"))
    return (1, (int(vid) if vid.isdigit() else 0, 0, 0))


def _import_one(reg: Registry, person: Person, event_type: str, schema: Any, *, stage: str, evidenceclass: str,
                owner: str, description: str, report: dict[str, list]) -> None:
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except ValueError:
            report["refused"].append({"type": event_type, "reason": "schema is not JSON"})
            return
    with reg.Session() as s:
        exists = s.get(EventType, event_type) is not None
        same = exists and any(v.schema == schema or _strip(v.schema) == _strip(schema)
                              for v in s.execute(select(SchemaVersion).where(SchemaVersion.type == event_type)).scalars())
    if same:
        report["unchanged"].append(event_type)
        return
    try:
        if not exists:
            if stage not in STAGES or evidenceclass not in EVIDENCE_CLASSES:
                raise RegistryError(422, f"stage {stage!r} or evidence class {evidenceclass!r} is not known")
            reg.create_type(person, event_type, stage=stage, evidenceclass=evidenceclass, owner=owner,
                            description=description, schema=schema)
            report["types_created"].append(event_type)
        else:
            try:
                v = reg.propose(person, event_type, schema, comment="imported from xRegistry")
            except RegistryError as exc:
                if exc.kind != "breaking":
                    raise
                v = reg.propose(person, event_type, schema, comment="imported from xRegistry (breaking: new major)",
                                major=True)
            report["drafts"].append({"type": event_type, "version": v["version"], "breaking": v["breaking"]})
    except RegistryError as exc:
        report["refused"].append({"type": event_type, "reason": exc.detail, "problems": exc.problems})


def _strip(schema: Any) -> Any:
    if not isinstance(schema, dict):
        return schema
    return {k: v for k, v in schema.items() if k not in ("$id", "$schema")}


def export_folder(reg: Registry, path: str | Path) -> int:
    """Write each active schema as `<type>.schema.json` (the layout the package ships)."""
    out = Path(path)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for t, info in reg.bundle()["types"].items():
        (out / f"{t}.schema.json").write_text(json.dumps(info["schema"], indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
        n += 1
    return n


def import_folder(reg: Registry, person: Person, path: str | Path) -> dict:
    """Drafts from a folder of `*.schema.json` files; each schema names its type in `$id` and its stage in x-stage."""
    report: dict[str, list] = {"types_created": [], "drafts": [], "unchanged": [], "refused": []}
    for f in sorted(Path(path).glob("*.schema.json")):
        try:
            schema = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            report["refused"].append({"type": f.name, "reason": "not JSON"})
            continue
        sid = str(schema.get("$id", ""))
        parts = sid.split(":")
        event_type = parts[2] if len(parts) == 4 and parts[:2] == ["rai", "schema"] else f.name[:-len(".schema.json")]
        _import_one(reg, person, event_type, schema, stage=str(schema.get("x-stage", "")),
                    evidenceclass=str(schema.get("x-evidenceclass", "")), owner="",
                    description=str(schema.get("description", "")), report=report)
    return report


__all__ = ["export_xregistry", "import_xregistry", "export_folder", "import_folder", "FORMAT"]
