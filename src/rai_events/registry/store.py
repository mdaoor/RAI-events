"""The schema registry: event types, schema versions, mappings, routing, producers and their tokens (architecture.md 9).

Core `rai.*` schemas ship in the package (reviewed by pull request) and load as protected active versions. Company
types and new versions made in the admin page live here. Every edit is a draft; a change that breaks the type's
compatibility mode is refused unless it is saved as a new major version; activating a draft of a protected type or
a new major version needs a second person with `schema_approver`. Types are deprecated, then retired, never deleted
once a version has been active.

Storage is SQLAlchemy (SQLite for one machine, PostgreSQL for a team). Tables are created on start.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from sqlalchemy import JSON, Boolean, Integer, String, Text, UniqueConstraint, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..envelope import EVIDENCE_CLASSES, STAGES, store as package_store
from ..validate import SchemaError, Validator
from . import compat
from ..gateway.core import grants

ROLES = ("schema_admin", "schema_approver", "reader")
TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
STATUSES = ("draft", "active", "deprecated", "retired")
JSON_SCHEMA = "https://json-schema.org/draft/2020-12/schema"


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RegistryError(Exception):
    """A refusal. `status` is the HTTP status the API answers with; `problems` lists the reasons."""

    def __init__(self, status: int, detail: str, problems: Iterable[str] = (), kind: str = "") -> None:
        super().__init__(detail)
        self.status, self.detail, self.problems, self.kind = status, detail, [str(p) for p in problems], kind


# --------------------------------------------------------------------------- tables
class Base(DeclarativeBase):
    pass


class EventType(Base):
    __tablename__ = "event_type"
    type: Mapped[str] = mapped_column(String(200), primary_key=True)
    stage: Mapped[str] = mapped_column(String(40))
    evidenceclass: Mapped[str] = mapped_column(String(40))
    owner: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    protected: Mapped[bool] = mapped_column(Boolean, default=False)
    compat: Mapped[str] = mapped_column(String(20), default="backward")
    routing: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String(30), default=utcnow)
    updated_at: Mapped[str] = mapped_column(String(30), default=utcnow)


class SchemaVersion(Base):
    __tablename__ = "event_schema_version"
    __table_args__ = (UniqueConstraint("type", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(200), index=True)
    version: Mapped[str] = mapped_column(String(30))
    schema: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="draft")     # draft active superseded rejected
    breaking: Mapped[bool] = mapped_column(Boolean, default=False)
    changes: Mapped[list] = mapped_column(JSON, default=list)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[str] = mapped_column(String(30), default=utcnow)
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decided_at: Mapped[str] = mapped_column(String(30), default="")


class Mapping_(Base):
    __tablename__ = "event_mapping"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(200), index=True)
    field: Mapped[str] = mapped_column(String(300))
    handover: Mapped[str] = mapped_column(String(300), default="")
    control: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")


class Producer(Base):
    __tablename__ = "event_producer"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    token_hint: Mapped[str] = mapped_column(String(20))
    sources: Mapped[list] = mapped_column(JSON, default=list)
    types: Mapped[list] = mapped_column(JSON, default=list)
    systems: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[str] = mapped_column(String(30), default=utcnow)
    revoked_at: Mapped[str] = mapped_column(String(30), default="")


class History(Base):
    __tablename__ = "registry_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(String(30), default=utcnow)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(60))
    object: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class DailyCount(Base):
    __tablename__ = "event_daily_count"
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    type: Mapped[str] = mapped_column(String(200), primary_key=True)
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- people
@dataclass
class Person:
    name: str
    roles: set[str] = field(default_factory=set)

    def has(self, role: str) -> bool:
        return role in self.roles


DEFAULT_ROLE_MAP = {
    # RAI server roles -> registry roles, so one role model serves both
    "admin": ["schema_admin", "schema_approver"],
    "governance": ["schema_approver"],
    "platform": ["schema_admin"],
    "service": ["reader"],
}


class People:
    """Who may use the registry: tokens stored as SHA-256, roles from the registry or the RAI server's role model.

    Config (YAML or a dict): `people: [{name, token_sha256, roles}]` and optional `role_map: {server_role: [...]}`.
    """

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        config = dict(config or {})
        self.role_map = {**DEFAULT_ROLE_MAP, **(config.get("role_map") or {})}
        self._by_hash: dict[str, Person] = {}
        for p in config.get("people") or []:
            roles: set[str] = set()
            for r in p.get("roles") or []:
                roles.add(r) if r in ROLES else roles.update(self.role_map.get(r, []))
            self._by_hash[str(p["token_sha256"]).lower()] = Person(str(p["name"]), roles)

    @classmethod
    def from_file(cls, path: str) -> "People":
        import yaml  # the [registry] extra
        with open(path, encoding="utf-8") as fh:
            return cls(yaml.safe_load(fh) or {})

    def authenticate(self, token: str | None) -> Person | None:
        if not token:
            return None
        h = sha256(token)
        for known, person in self._by_hash.items():
            if hmac.compare_digest(known, h):
                return person
        return None


# --------------------------------------------------------------------------- templates per stage
_STAGE_EXAMPLES: dict[str, dict] = {
    "experiment": {"run_id": {"type": "string"}, "params": {"type": "object"}},
    "data": {"dataset": {"type": "string"}, "version": {"type": "string"}, "rows": {"type": "integer", "minimum": 0}},
    "training": {"run_id": {"type": "string"}, "model": {"type": "string"}},
    "evaluation": {"eval_id": {"type": "string"}, "metrics": {"type": "array", "items": {"type": "object"}}},
    "release": {"release": {"type": "string"}, "approved_by": {"type": "string"}},
    "inference": {"request_id": {"type": "string"}, "outcome_band": {"type": "string"}},
    "monitoring": {"metric": {"type": "string"}, "value": {"type": "number"}},
    "incident": {"incident_id": {"type": "string"}, "severity": {"type": "string"}},
}


def template(event_type: str, stage: str, evidenceclass: str, description: str = "") -> dict:
    props = _STAGE_EXAMPLES.get(stage, {"summary": {"type": "string"}})
    return {"$schema": JSON_SCHEMA, "$id": f"rai:schema:{event_type}:1.0.0", "title": f"{event_type} data",
            "description": description or f"A {stage} event", "type": "object", "required": [],
            "properties": json.loads(json.dumps(props)), "additionalProperties": True,
            "x-stage": stage, "x-evidenceclass": evidenceclass}


# --------------------------------------------------------------------------- the registry
def _ver(v: str) -> tuple[int, int, int]:
    a, b, c = (int(x) for x in v.split("."))
    return a, b, c


class Registry:
    def __init__(self, url: str = "sqlite:///rai-registry.db", *, seed: bool = True) -> None:
        kw: dict[str, Any] = {"future": True}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False}
        self.engine = create_engine(url, **kw)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(self.engine, expire_on_commit=False)
        pkg = package_store()
        self.blocks = pkg.blocks
        self._bundle_cache: tuple[str, dict] | None = None
        if seed:
            self.seed()

    # ---------------------------------------------------------------- helpers
    def _audit(self, s: Session, actor: str, action: str, obj: str, **detail: Any) -> None:
        s.add(History(actor=actor, action=action, object=obj, detail=detail))
        self._bundle_cache = None

    @staticmethod
    def _need(person: Person, *roles: str) -> None:
        if not any(person.has(r) for r in roles):
            raise RegistryError(403, f"needs the role {' or '.join(roles)}", kind="forbidden")

    def _type(self, s: Session, event_type: str) -> EventType:
        row = s.get(EventType, event_type)
        if row is None:
            raise RegistryError(404, f"unknown event type {event_type!r}", kind="not-found")
        return row

    @staticmethod
    def _active(s: Session, event_type: str) -> SchemaVersion | None:
        return s.execute(select(SchemaVersion).where(SchemaVersion.type == event_type,
                                                     SchemaVersion.status == "active")).scalar_one_or_none()

    @staticmethod
    def _versions(s: Session, event_type: str) -> list[SchemaVersion]:
        rows = s.execute(select(SchemaVersion).where(SchemaVersion.type == event_type)).scalars().all()
        return sorted(rows, key=lambda r: _ver(r.version))

    def compile(self, schema: Any) -> list[str]:
        """Problems that stop the schema being used (empty: it compiles)."""
        if not isinstance(schema, dict):
            return ["the schema must be a JSON object"]
        problems = []
        if schema.get("type") != "object":
            problems.append("an event's data schema must have type object")
        try:
            Validator(schema, {self.blocks["$id"]: self.blocks})
        except (SchemaError, Exception) as exc:  # noqa: BLE001 - a bad pattern raises re.error
            problems.append(f"schema does not compile: {exc}")
        return problems

    # ---------------------------------------------------------------- seeding from the package
    def seed(self) -> int:
        """Load the package's core schemas as protected active versions; a newer package version supersedes."""
        pkg = package_store()
        added = 0
        with self.Session.begin() as s:
            for t in pkg.types():
                info = pkg.info(t) or {}
                schema = pkg.schema(t)
                version = str(info.get("version", "1.0.0"))
                row = s.get(EventType, t)
                if row is None:
                    s.add(EventType(type=t, stage=info.get("stage") or "platform",
                                    evidenceclass=info.get("evidenceclass") or "operational", owner="rai-events",
                                    status="active", protected=t.startswith("rai."),
                                    description=str(schema.get("description") or "")))
                    s.flush()
                have = s.execute(select(SchemaVersion).where(SchemaVersion.type == t,
                                                             SchemaVersion.version == version)).scalar_one_or_none()
                if have is not None:
                    continue
                act = self._active(s, t)
                if act is not None and _ver(act.version) >= _ver(version):
                    continue
                if act is not None:
                    act.status = "superseded"
                s.add(SchemaVersion(type=t, version=version, schema=schema, sha256=sha256(canonical(schema)),
                                    status="active", created_by="package", decided_by="package",
                                    decided_at=utcnow(), comment="shipped with rai-events"))
                added += 1
            if added:
                self._audit(s, "package", "seed", "catalog", added=added)
        return added

    # ---------------------------------------------------------------- reading
    def type_view(self, s: Session, row: EventType, counts: Mapping[str, tuple[int, int]] | None = None) -> dict:
        act = self._active(s, row.type)
        drafts = [v.version for v in self._versions(s, row.type) if v.status == "draft"]
        acc, rej = (counts or {}).get(row.type, (0, 0))
        return {"type": row.type, "stage": row.stage, "evidenceclass": row.evidenceclass, "owner": row.owner,
                "description": row.description, "status": row.status, "protected": row.protected,
                "compat": row.compat, "routing": row.routing or {}, "version": act.version if act else None,
                "drafts": drafts, "last_7_days": {"accepted": acc, "rejected": rej}, "updated_at": row.updated_at}

    def counts(self, s: Session, days: int = 7) -> dict[str, tuple[int, int]]:
        since = (_dt.date.today() - _dt.timedelta(days=days - 1)).isoformat()
        rows = s.execute(select(DailyCount.type, func.sum(DailyCount.accepted), func.sum(DailyCount.rejected))
                         .where(DailyCount.day >= since).group_by(DailyCount.type)).all()
        return {t: (int(a or 0), int(r or 0)) for t, a, r in rows}

    def list_types(self, stage: str | None = None, status: str | None = None) -> list[dict]:
        with self.Session() as s:
            q = select(EventType).order_by(EventType.stage, EventType.type)
            if stage:
                q = q.where(EventType.stage == stage)
            if status:
                q = q.where(EventType.status == status)
            counts = self.counts(s)
            return [self.type_view(s, r, counts) for r in s.execute(q).scalars()]

    @staticmethod
    def version_view(v: SchemaVersion, with_schema: bool = True) -> dict:
        out = {"type": v.type, "version": v.version, "status": v.status, "sha256": v.sha256, "breaking": v.breaking,
               "changes": v.changes or [], "comment": v.comment, "created_by": v.created_by,
               "created_at": v.created_at, "decided_by": v.decided_by or None, "decided_at": v.decided_at or None}
        if with_schema:
            out["schema"] = v.schema
        return out

    def get_type(self, event_type: str) -> dict:
        with self.Session() as s:
            row = self._type(s, event_type)
            out = self.type_view(s, row, self.counts(s))
            out["versions"] = [self.version_view(v, with_schema=False) for v in reversed(self._versions(s, event_type))]
            act = self._active(s, event_type)
            out["schema"] = act.schema if act else None
            out["mappings"] = [{"id": m.id, "field": m.field, "handover": m.handover, "control": m.control,
                                "note": m.note} for m in s.execute(select(Mapping_).where(Mapping_.type == event_type)
                                                                    .order_by(Mapping_.id)).scalars()]
            out["history"] = self.history(s, event_type)
            return out

    def get_version(self, event_type: str, version: str) -> dict:
        with self.Session() as s:
            v = s.execute(select(SchemaVersion).where(SchemaVersion.type == event_type,
                                                      SchemaVersion.version == version)).scalar_one_or_none()
            if v is None:
                raise RegistryError(404, f"{event_type} has no version {version}", kind="not-found")
            return self.version_view(v)

    def history(self, s: Session, obj: str | None = None, limit: int = 50) -> list[dict]:
        q = select(History).order_by(History.id.desc()).limit(limit)
        if obj:
            q = q.where(History.object == obj)
        return [{"at": h.at, "actor": h.actor, "action": h.action, "object": h.object, "detail": h.detail}
                for h in s.execute(q).scalars()]

    # ---------------------------------------------------------------- types
    def create_type(self, person: Person, event_type: str, *, stage: str, evidenceclass: str, owner: str = "",
                    description: str = "", schema: dict | None = None) -> dict:
        self._need(person, "schema_admin")
        problems = []
        if not TYPE_RE.match(event_type):
            problems.append("type: lower case words joined by dots, with a company prefix, e.g. acme.loan.decided")
        if event_type.startswith("rai."):
            problems.append("the rai.* namespace is reserved for the types that ship with rai-events")
        if stage not in STAGES:
            problems.append(f"stage must be one of {', '.join(STAGES)}")
        if evidenceclass not in EVIDENCE_CLASSES:
            problems.append(f"evidenceclass must be one of {', '.join(EVIDENCE_CLASSES)}")
        if problems:
            raise RegistryError(422, "the event type is not valid", problems, kind="invalid")
        schema = dict(schema or template(event_type, stage, evidenceclass, description))
        schema.update({"$id": f"rai:schema:{event_type}:1.0.0", "x-stage": stage, "x-evidenceclass": evidenceclass})
        bad = self.compile(schema)
        if bad:
            raise RegistryError(422, "the schema is not valid", bad, kind="invalid")
        with self.Session.begin() as s:
            if s.get(EventType, event_type) is not None:
                raise RegistryError(409, f"{event_type} already exists", kind="exists")
            s.add(EventType(type=event_type, stage=stage, evidenceclass=evidenceclass, owner=owner or person.name,
                            description=description, status="draft"))
            s.add(SchemaVersion(type=event_type, version="1.0.0", schema=schema, sha256=sha256(canonical(schema)),
                                status="draft", created_by=person.name, comment="first version"))
            self._audit(s, person.name, "type.created", event_type, stage=stage)
        return self.get_type(event_type)

    def check_draft(self, event_type: str, schema: Any, major: bool = False) -> dict:
        """What saving this schema would do: compile problems, breaking changes, the version it would get."""
        with self.Session() as s:
            row = self._type(s, event_type)
            problems = self.compile(schema)
            base = self._active(s, event_type) or (self._versions(s, event_type) or [None])[-1]
            changes = [str(c) for c in compat.check(base.schema, schema, row.compat)] if base and not problems else []
            same = bool(base and not problems and base.sha256 == sha256(canonical(self._normal(schema, row, base.version))))
            breaking = bool(changes)
            if base is None:
                version = "1.0.0"
            else:
                top = max((v.version for v in self._versions(s, event_type)), key=_ver)
                version = compat.bump(top, breaking or major)
            refused = breaking and not major
            return {"type": event_type, "compat": row.compat, "problems": problems, "changes": changes,
                    "breaking": breaking, "unchanged": same, "version": version,
                    "refused": refused or bool(problems) or same,
                    "needs_second_person": row.protected or breaking or major}

    @staticmethod
    def _normal(schema: dict, row: EventType, version: str) -> dict:
        out = dict(schema)
        out["$id"] = f"rai:schema:{row.type}:{version}"
        out.setdefault("$schema", JSON_SCHEMA)
        out["x-stage"], out["x-evidenceclass"] = row.stage, row.evidenceclass
        return out

    def propose(self, person: Person, event_type: str, schema: Any, *, comment: str = "", major: bool = False) -> dict:
        """Save an edit as a draft. A breaking change is refused unless `major` (a new major version)."""
        self._need(person, "schema_admin")
        r = self.check_draft(event_type, schema, major)
        if r["problems"]:
            raise RegistryError(422, "the schema is not valid", r["problems"], kind="invalid")
        if r["unchanged"]:
            raise RegistryError(422, "nothing changed from the active version", kind="unchanged")
        if r["breaking"] and not major:
            raise RegistryError(422, f"this edit breaks {r['compat']} compatibility; save it as a new major version "
                                     "(it then needs a second person to activate)", r["changes"], kind="breaking")
        with self.Session.begin() as s:
            row = self._type(s, event_type)
            if row.status == "retired":
                raise RegistryError(422, f"{event_type} is retired", kind="retired")
            doc = self._normal(schema, row, r["version"])
            s.add(SchemaVersion(type=event_type, version=r["version"], schema=doc, sha256=sha256(canonical(doc)),
                                status="draft", breaking=r["breaking"] or major, changes=r["changes"],
                                comment=comment, created_by=person.name))
            row.updated_at = utcnow()
            self._audit(s, person.name, "version.proposed", event_type, version=r["version"],
                        breaking=r["breaking"] or major, changes=r["changes"])
        return self.get_version(event_type, r["version"])

    def decide(self, person: Person, event_type: str, version: str, decision: str = "activate",
               comment: str = "") -> dict:
        """Activate or reject a draft. Protected types and new major versions need a second person (approver)."""
        if decision not in ("activate", "reject"):
            raise RegistryError(400, "decision is activate or reject", kind="invalid")
        with self.Session.begin() as s:
            row = self._type(s, event_type)
            v = s.execute(select(SchemaVersion).where(SchemaVersion.type == event_type,
                                                      SchemaVersion.version == version)).scalar_one_or_none()
            if v is None or v.status != "draft":
                raise RegistryError(422, f"{event_type} {version} is not a draft", kind="not-draft")
            second = row.protected or v.breaking
            if second:
                self._need(person, "schema_approver")
                if person.name == v.created_by:
                    raise RegistryError(403, "a second person activates a protected type or a new major version; "
                                             "you wrote this draft", kind="separation-of-duties")
            else:
                self._need(person, "schema_admin", "schema_approver")
            v.decided_by, v.decided_at = person.name, utcnow()
            if comment:
                v.comment = (v.comment + "\n" if v.comment else "") + comment
            if decision == "reject":
                v.status = "rejected"
                self._audit(s, person.name, "version.rejected", event_type, version=version)
            else:
                old = self._active(s, event_type)
                if old is not None:
                    old.status = "superseded"
                v.status = "active"
                if row.status == "draft":
                    row.status = "active"
                row.updated_at = utcnow()
                self._audit(s, person.name, "version.activated", event_type, version=version,
                            previous=old.version if old else None)
        return self.get_version(event_type, version)

    def set_status(self, person: Person, event_type: str, status: str, reason: str = "") -> dict:
        """Deprecate or retire a type (a type that was ever active is never deleted)."""
        self._need(person, "schema_admin")
        with self.Session.begin() as s:
            row = self._type(s, event_type)
            allowed = {"deprecated": ("active",), "retired": ("deprecated",), "active": ("deprecated",)}
            if status not in allowed or row.status not in allowed[status]:
                raise RegistryError(422, f"{event_type} is {row.status}; it cannot become {status}", kind="status")
            if row.protected and status == "retired":
                self._need(person, "schema_approver")
            row.status, row.updated_at = status, utcnow()
            self._audit(s, person.name, f"type.{status}", event_type, reason=reason)
        return self.get_type(event_type)

    def delete_type(self, person: Person, event_type: str) -> None:
        self._need(person, "schema_admin")
        with self.Session.begin() as s:
            row = self._type(s, event_type)
            if row.protected or any(v.status in ("active", "superseded") for v in self._versions(s, event_type)):
                raise RegistryError(422, "a type that has been active is deprecated and retired, never deleted",
                                    kind="has-history")
            for v in self._versions(s, event_type):
                s.delete(v)
            s.delete(row)
            self._audit(s, person.name, "type.deleted", event_type)

    def set_settings(self, person: Person, event_type: str, *, owner: str | None = None, description: str | None = None,
                     compat_mode: str | None = None, routing: Mapping[str, Any] | None = None) -> dict:
        self._need(person, "schema_admin", "schema_approver")
        with self.Session.begin() as s:
            row = self._type(s, event_type)
            changed: dict[str, Any] = {}
            if compat_mode is not None and compat_mode != row.compat:
                if compat_mode not in compat.MODES:
                    raise RegistryError(422, f"compatibility must be one of {', '.join(compat.MODES)}", kind="invalid")
                self._need(person, "schema_approver")      # loosening the check is a governance decision
                changed["compat"], row.compat = [row.compat, compat_mode], compat_mode
            if routing is not None:
                problems = []
                r = {k: v for k, v in dict(routing).items() if v not in (None, "")}
                if "evidenceclass" in r and r["evidenceclass"] not in EVIDENCE_CLASSES:
                    problems.append(f"evidenceclass must be one of {', '.join(EVIDENCE_CLASSES)}")
                if "sampling" in r:
                    try:
                        r["sampling"] = float(r["sampling"])
                        if not 0 < r["sampling"] <= 1:
                            raise ValueError
                    except (TypeError, ValueError):
                        problems.append("sampling is a fraction above 0 and at most 1")
                    if row.evidenceclass != "inference_sample" and r.get("sampling", 1) != 1:
                        problems.append("only inference_sample events may be sampled; evidence is kept whole")
                if "topic" in r and not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", str(r["topic"])):
                    problems.append("topic: letters, digits, dot, dash or underscore")
                if problems:
                    raise RegistryError(422, "the routing is not valid", problems, kind="invalid")
                changed["routing"], row.routing = r, r
            if owner is not None:
                changed["owner"], row.owner = owner, owner
            if description is not None:
                row.description = description
            row.updated_at = utcnow()
            self._audit(s, person.name, "type.settings", event_type, **changed)
        return self.get_type(event_type)

    # ---------------------------------------------------------------- mappings
    def add_mapping(self, person: Person, event_type: str, field: str, handover: str = "", control: str = "",
                    note: str = "") -> dict:
        self._need(person, "schema_admin")
        if not field.strip() or not (handover.strip() or control.strip()):
            raise RegistryError(422, "a mapping names an event field and a handover input or a control", kind="invalid")
        with self.Session.begin() as s:
            self._type(s, event_type)
            m = Mapping_(type=event_type, field=field.strip(), handover=handover.strip(), control=control.strip(),
                         note=note)
            s.add(m)
            s.flush()
            self._audit(s, person.name, "mapping.added", event_type, field=m.field, handover=m.handover,
                        control=m.control)
            return {"id": m.id, "field": m.field, "handover": m.handover, "control": m.control, "note": m.note}

    def remove_mapping(self, person: Person, event_type: str, mapping_id: int) -> None:
        self._need(person, "schema_admin")
        with self.Session.begin() as s:
            m = s.get(Mapping_, mapping_id)
            if m is None or m.type != event_type:
                raise RegistryError(404, "no such mapping", kind="not-found")
            s.delete(m)
            self._audit(s, person.name, "mapping.removed", event_type, field=m.field)

    # ---------------------------------------------------------------- the bundle
    def bundle(self) -> dict:
        """Active schemas of every type that is not retired, for the SDKs, gateway, recorder and evaluator."""
        if self._bundle_cache is not None:
            return self._bundle_cache[1]
        with self.Session() as s:
            types: dict[str, dict] = {}
            rows = s.execute(select(EventType).where(EventType.status.in_(("active", "deprecated")))).scalars()
            for row in rows:
                act = self._active(s, row.type)
                if act is None:
                    continue
                types[row.type] = {"version": act.version, "stage": row.stage, "evidenceclass": row.evidenceclass,
                                   "status": row.status, "routing": row.routing or {}, "schema": act.schema}
        body = {"blocks": self.blocks, "types": dict(sorted(types.items()))}
        body = {"version": sha256(canonical(body))[:16], **body}
        self._bundle_cache = (body["version"], body)
        return body

    # ---------------------------------------------------------------- producers
    @staticmethod
    def producer_view(p: Producer) -> dict:
        return {"id": p.id, "name": p.name, "token_hint": p.token_hint, "sources": p.sources, "types": p.types,
                "systems": p.systems, "active": p.active, "created_by": p.created_by, "created_at": p.created_at,
                "revoked_at": p.revoked_at or None}

    def list_producers(self) -> list[dict]:
        with self.Session() as s:
            return [self.producer_view(p) for p in s.execute(select(Producer).order_by(Producer.id)).scalars()]

    def create_producer(self, person: Person, pid: str, *, name: str = "", sources: list[str], types: list[str],
                        systems: list[str]) -> tuple[dict, str]:
        """A producer and its token. The token is returned once; only its SHA-256 is kept."""
        self._need(person, "schema_admin")
        problems = []
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,79}", pid or ""):
            problems.append("id: lower case letters, digits, dot, dash or underscore")
        for label, vals in (("sources", sources), ("types", types), ("systems", systems)):
            if not vals or not all(isinstance(v, str) and v.strip() for v in vals):
                problems.append(f"{label}: name at least one (use * for any)")
        if problems:
            raise RegistryError(422, "the producer is not valid", problems, kind="invalid")
        raw = "rep_" + secrets.token_urlsafe(32)
        with self.Session.begin() as s:
            if s.get(Producer, pid) is not None:
                raise RegistryError(409, f"producer {pid} already exists", kind="exists")
            p = Producer(id=pid, name=name or pid, token_sha256=sha256(raw), token_hint=raw[:8] + "…",
                         sources=[v.strip() for v in sources], types=[v.strip() for v in types],
                         systems=[v.strip().lower() for v in systems], created_by=person.name)
            s.add(p)
            self._audit(s, person.name, "producer.created", f"producer:{pid}", sources=p.sources, types=p.types,
                        systems=p.systems)
            view = self.producer_view(p)
        return view, raw

    def revoke_producer(self, person: Person, pid: str) -> dict:
        self._need(person, "schema_admin")
        with self.Session.begin() as s:
            p = s.get(Producer, pid)
            if p is None:
                raise RegistryError(404, f"no producer {pid}", kind="not-found")
            p.active, p.revoked_at = False, utcnow()
            self._audit(s, person.name, "producer.revoked", f"producer:{pid}")
            return self.producer_view(p)

    def producers_bundle(self) -> dict:
        """Hashes and grants of active producers, for a gateway that runs apart from the registry."""
        with self.Session() as s:
            items = [{"id": p.id, "token_sha256": p.token_sha256, "sources": p.sources, "types": p.types,
                      "systems": p.systems} for p in s.execute(select(Producer).where(Producer.active.is_(True))
                                                                .order_by(Producer.id)).scalars()]
        return {"version": sha256(canonical(items))[:16], "producers": items}

    # ---------------------------------------------------------------- counts from the gateway
    def count(self, accepted: Mapping[str, int], rejected: Mapping[str, int]) -> None:
        day = _dt.date.today().isoformat()
        with self.Session.begin() as s:
            for t in set(accepted) | set(rejected):
                row = s.get(DailyCount, (day, t)) or DailyCount(day=day, type=t, accepted=0, rejected=0)
                row.accepted = (row.accepted or 0) + int(accepted.get(t, 0))
                row.rejected = (row.rejected or 0) + int(rejected.get(t, 0))
                s.merge(row)

    # ---------------------------------------------------------------- recent changes
    def recent(self, limit: int = 50) -> list[dict]:
        with self.Session() as s:
            return self.history(s, None, limit)


__all__ = ["ROLES", "Registry", "RegistryError", "People", "Person", "template", "grants", "utcnow", "sha256",
           "canonical"]
