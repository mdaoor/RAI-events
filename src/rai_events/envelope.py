"""The CloudEvents 1.0 envelope for RAI events, the schema store, and event building and checking.

An event is a plain dict in CloudEvents structured JSON mode. `make_event` builds one, `complete` fills the attributes
the SDK owns, and `check` validates the envelope and the `data` against their schemas.
"""
from __future__ import annotations

import datetime as _dt
import json
from functools import lru_cache
from importlib import resources
from typing import Any, Iterable, Mapping

from .ids import uuid7
from .validate import Problem, Validator

__all__ = [
    "SPECVERSION", "STAGES", "ENVS", "SENSITIVITIES", "EVIDENCE_CLASSES", "EventError", "SchemaStore", "store",
    "make_event", "complete", "check", "validate_event", "now",
]

SPECVERSION = "1.0"
CONTENT_TYPE = "application/json"
STAGES = ("usecase", "handover", "experiment", "data", "training", "evaluation", "governance", "release", "inference",
          "monitoring", "incident", "change", "retirement", "security", "platform")
ENVS = ("dev", "test", "staging", "prod")
SENSITIVITIES = ("public", "internal", "confidential", "restricted")
EVIDENCE_CLASSES = ("governance", "security", "operational", "inference_sample")
CORE = ("specversion", "id", "source", "type", "time", "subject", "datacontenttype", "dataschema", "data")


class EventError(ValueError):
    """An event failed its envelope or data schema. `problems` lists each failure."""

    def __init__(self, problems: list[Problem], event_type: str | None = None):
        self.problems = problems
        self.event_type = event_type
        head = f"{event_type}: " if event_type else ""
        super().__init__(head + "; ".join(str(p) for p in problems[:5])
                         + (f" (+{len(problems) - 5} more)" if len(problems) > 5 else ""))


def now() -> str:
    """The current UTC time as RFC 3339 with millisecond precision and a Z suffix."""
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class SchemaStore:
    """Every schema the package ships: the envelope, the shared blocks and one data schema per event type.

    Company types (a prefix such as `acme.`) are added with `register`. Types in the `rai.` namespace cannot be
    registered or replaced at run time: they change only through a new package release.
    """

    def __init__(self) -> None:
        pkg = resources.files("rai_events") / "schemas"
        self._load = lambda name: json.loads((pkg / name).read_text(encoding="utf-8"))
        self.envelope = self._load("envelope.schema.json")
        self.blocks = self._load("blocks.schema.json")
        self.catalog: dict[str, dict] = self._load("catalog.json")["types"]
        self._by_id: dict[str, dict] = {self.envelope["$id"]: self.envelope, self.blocks["$id"]: self.blocks}
        self._extra: dict[str, dict] = {}
        self._validators: dict[str, Validator] = {}
        self._pkg = pkg

    def types(self) -> list[str]:
        return sorted({*self.catalog, *self._extra})

    def info(self, event_type: str) -> dict | None:
        if event_type in self._extra:
            s = self._extra[event_type]
            return {"version": s["$id"].rsplit(":", 1)[1], "stage": s.get("x-stage"),
                    "evidenceclass": s.get("x-evidenceclass"), "status": "custom"}
        return self.catalog.get(event_type)

    def schema(self, event_type: str) -> dict:
        if event_type in self._extra:
            return self._extra[event_type]
        if event_type not in self.catalog:
            raise KeyError(f"unknown event type {event_type!r}")
        sid = f"rai:schema:{event_type}:{self.catalog[event_type]['version']}"
        if sid not in self._by_id:
            self._by_id[sid] = self._load(f"types/{event_type}.schema.json")
        return self._by_id[sid]

    def register(self, schema: Mapping[str, Any]) -> str:
        """Add a company event type. The schema's $id must be `rai:schema:<type>:<semver>`."""
        sid = str(schema.get("$id", ""))
        parts = sid.split(":")
        if len(parts) != 4 or parts[:2] != ["rai", "schema"]:
            raise ValueError("a custom schema needs $id rai:schema:<type>:<semver>")
        event_type = parts[2]
        if event_type.startswith("rai."):
            raise ValueError("the rai.* namespace is reserved; use a company prefix such as acme.")
        if schema.get("x-stage") not in STAGES or schema.get("x-evidenceclass") not in EVIDENCE_CLASSES:
            raise ValueError("a custom schema needs x-stage and x-evidenceclass")
        Validator(dict(schema), self._by_id)   # compile now, so a bad schema fails here and not on first use
        self._extra[event_type] = dict(schema)
        self._by_id[sid] = self._extra[event_type]
        self._validators.pop(sid, None)
        return event_type

    def validator(self, schema_id: str) -> Validator:
        if schema_id not in self._validators:
            if schema_id not in self._by_id:
                event_type = schema_id.split(":")[2]
                self.schema(event_type)
            if schema_id not in self._by_id:
                raise KeyError(f"unknown schema {schema_id!r}")
            self._validators[schema_id] = Validator(self._by_id[schema_id], self._by_id)
        return self._validators[schema_id]


@lru_cache(maxsize=1)
def store() -> SchemaStore:
    return SchemaStore()


def make_event(event_type: str, data: Mapping[str, Any] | None = None, *, source: str, env: str,
               systemid: str | None = None, subject: str | None = None, sensitivity: str = "internal",
               time: str | None = None, id: str | None = None, **extensions: Any) -> dict:
    """Build a complete event. Extension attributes (release, correlationid, traceparent, authid, ...) go in
    `extensions`; stage, evidenceclass and dataschema come from the catalog unless given."""
    event: dict[str, Any] = {"id": id or uuid7(), "source": source, "type": event_type, "time": time or now(),
                             "env": env, "sensitivity": sensitivity}
    if systemid:
        event["systemid"] = systemid
    if subject:
        event["subject"] = subject
    event.update({k: v for k, v in extensions.items() if v is not None})
    event["data"] = dict(data or {})
    return complete(event)


def complete(event: Mapping[str, Any], schemas: SchemaStore | None = None) -> dict:
    """Return a copy with the attributes the SDK owns filled in where the caller left them out."""
    schemas = schemas or store()
    out = dict(event)
    out.setdefault("specversion", SPECVERSION)
    out.setdefault("id", uuid7())
    out.setdefault("time", now())
    if "data" in out:
        out.setdefault("datacontenttype", CONTENT_TYPE)
    info = schemas.info(str(out.get("type", ""))) or {}
    if info.get("stage"):
        out.setdefault("stage", info["stage"])
    if info.get("evidenceclass"):
        out.setdefault("evidenceclass", info["evidenceclass"])
    if info.get("version"):
        out.setdefault("dataschema", f"rai:schema:{out['type']}:{info['version']}")
    key = out.get("systemid") or out.get("source")
    if key:
        out.setdefault("partitionkey", str(key))
    # CloudEvents core attributes first, extensions next, data last: easier to read in a log or a bucket
    ordered = {k: out[k] for k in CORE if k in out and k != "data"}
    ordered.update({k: v for k, v in out.items() if k not in CORE})
    if "data" in out:
        ordered["data"] = out["data"]
    return ordered


def check(event: Mapping[str, Any], schemas: SchemaStore | None = None) -> list[Problem]:
    """Every problem with the event: envelope, data schema, and the rules a schema cannot say."""
    schemas = schemas or store()
    problems = list(schemas.validator(schemas.envelope["$id"]).iter_errors(event))
    if event.get("sensitivity") == "restricted":
        problems.append(Problem("/sensitivity", "restricted data is never sent as an event; send a dataref instead"))
    event_type = event.get("type")
    if isinstance(event_type, str):
        info = schemas.info(event_type)
        if info is None:
            problems.append(Problem("/type", f"unknown event type {event_type!r}"))
        else:
            expected = f"rai:schema:{event_type}:{info['version']}"
            schema_id = event.get("dataschema")
            if isinstance(schema_id, str) and schema_id.split(":")[:3] != expected.split(":")[:3]:
                problems.append(Problem("/dataschema", f"names another type; expected {expected}"))
            elif isinstance(schema_id, str) and schema_id.split(":")[3].split(".")[0] != info["version"].split(".")[0]:
                problems.append(Problem("/dataschema", f"major version differs from the catalog ({info['version']})"))
            if event.get("stage") not in (None, info.get("stage")) and info.get("status") != "custom":
                problems.append(Problem("/stage", f"{event_type} belongs to stage {info.get('stage')!r}"))
            if "data" in event:
                problems.extend(Problem("/data" + p.path, p.message)
                                for p in schemas.validator(expected).iter_errors(event["data"]))
    return problems


def validate_event(event: Mapping[str, Any], schemas: SchemaStore | None = None) -> None:
    problems = check(event, schemas)
    if problems:
        raise EventError(problems, str(event.get("type")))


def iter_ndjson(lines: Iterable[str]) -> Iterable[dict]:
    for line in lines:
        line = line.strip()
        if line:
            yield json.loads(line)
