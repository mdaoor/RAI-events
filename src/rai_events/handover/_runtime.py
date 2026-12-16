"""Runtime for the generated handover classes.

The classes in ``rai_events.handover.v3_10`` are generated from the handover design. This module gives them their
behaviour: loading a handover file into typed values, writing it back exactly as ai-handover writes it, addressing
inputs by path, the cover lists, and the section diff. Validation is not re-implemented: ``problems()`` calls
``ai_handover.core.validate`` so the CLI, the web form and these classes give the same answers.

Loading follows ai-handover's own rules (``state_from_doc``, ``default_for``, ``norm_value``) so a file read here and
written back gives the same ``sections`` as ``ai-handover upgrade`` would. Stored text that does not parse as its
type (a date written "20/11/2026", a number "abc", an option not in the list) is kept as it was, so nothing is lost and
``problems()`` still reports it.
"""
from __future__ import annotations

import copy
import dataclasses
import datetime as _dt
import enum
import json
import keyword
import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, ClassVar, Iterator

API = "ai-handover/v3"
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.I)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_INT_RE = re.compile(r"-?\d+")
_DEC_RE = re.compile(r"-?\d+\.\d+")
_PATH_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?")


class HandoverError(ValueError):
    """A handover file or path this model cannot read."""


# --------------------------------------------------------------------------- names (shared with codegen)
def camel(*ids: str) -> str:
    return "".join(p[:1].upper() + p[1:] for i in ids for p in re.split(r"[^A-Za-z0-9]+", i) if p)


def attr_name(input_id: str, taken: frozenset[str] = frozenset()) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", input_id)
    if not name or name[0].isdigit():
        name = "f_" + name
    while keyword.iskeyword(name) or name in taken:
        name += "_"
    return name


def member_name(option: str, used: set[str]) -> str:
    name = re.sub(r"[^A-Za-z0-9]+", "_", option).strip("_").upper() or "EMPTY"
    if name[0].isdigit():
        name = "V_" + name
    base, n = name, 2
    while name in used:
        name = f"{base}_{n}"
        n += 1
    used.add(name)
    return name


def section_class(section_id: str) -> str:
    return camel(section_id) + "Section"


def row_class(section_id: str, table_id: str) -> str:
    return camel(section_id, table_id) + "Row"


def step_class(owner: str, column_id: str) -> str:
    """owner is the row class name without "Row", e.g. ErrorCatalogueErrors."""
    return owner + camel(column_id) + "Step"


def enum_class(*ids: str) -> str:
    return camel(*ids)


# --------------------------------------------------------------------------- value types
class Markdown(str):
    """Free text that may hold Markdown (a textarea input)."""
    __slots__ = ()


class Url(str):
    """A link. Kept as written; ai-handover checks it is http(s)."""
    __slots__ = ()


class SystemId(str):
    """The handover's system id, a UUID."""
    __slots__ = ()


class JsonText(str):
    """A JSON cell, kept as text. ``.value`` parses it."""
    __slots__ = ()

    @property
    def value(self) -> Any:
        return json.loads(self) if self.strip() else None


class OptionEnum(str, enum.Enum):
    """An option of a select or checks input. A value not in the list (an "other" answer, or a stale option)
    loads as a member that is not ``known``, keeps its text and is reported by ``problems()`` where not allowed."""

    def __str__(self) -> str:
        return self._value_

    def __format__(self, spec: str) -> str:
        return format(self._value_, spec)

    @property
    def known(self) -> bool:
        return not getattr(self, "_other_", False)

    @classmethod
    def _missing_(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return None
        member = str.__new__(cls, value)
        member._value_ = value
        member._name_ = "OTHER"
        member._other_ = True
        return member

    def __repr__(self) -> str:
        if self.known:
            return f"{type(self).__name__}.{self._name_}"
        return f"{type(self).__name__}({self._value_!r})"


# --------------------------------------------------------------------------- input paths
class InputPath:
    """The address of an input: ``section.field``, a table cell ``section.table[2].column`` or a chain step
    ``section.table[0].column[1].step_column``. Built from that text or from its parts."""

    __slots__ = ("section", "field", "row", "column", "step", "step_column")

    def __init__(self, path: str | None = None, *, section: str | None = None, field: str | None = None,
                 row: int | None = None, column: str | None = None, step: int | None = None,
                 step_column: str | None = None) -> None:
        if path is not None:
            parts = path.split(".")
            matched = [_PATH_RE.fullmatch(p) for p in parts]
            if len(parts) < 2 or len(parts) > 4 or not all(matched) or matched[0].group(2) or (len(parts) == 4 and matched[3].group(2)):
                raise HandoverError(f"not an input path: {path!r}")
            section, field = matched[0].group(1), matched[1].group(1)
            row = int(matched[1].group(2)) if matched[1].group(2) else None
            if len(parts) >= 3:
                column = matched[2].group(1)
                step = int(matched[2].group(2)) if matched[2].group(2) else None
                if row is None:
                    raise HandoverError(f"a column needs a row index: {path!r}")
            if len(parts) == 4:
                step_column = matched[3].group(1)
                if step is None:
                    raise HandoverError(f"a step column needs a step index: {path!r}")
        if not section or not field:
            raise HandoverError("an input path needs a section and a field")
        for name, value in (("section", section), ("field", field), ("row", row), ("column", column),
                            ("step", step), ("step_column", step_column)):
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("InputPath is immutable")

    def _key(self) -> tuple:
        return (self.section, self.field, self.row, self.column, self.step, self.step_column)

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, str):
            return str(self) == other
        return isinstance(other, InputPath) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(str(self))

    def __lt__(self, other: "InputPath") -> bool:
        return str(self) < str(other)

    def __str__(self) -> str:
        out = f"{self.section}.{self.field}"
        if self.row is not None:
            out += f"[{self.row}]"
        if self.column is not None:
            out += f".{self.column}"
        if self.step is not None:
            out += f"[{self.step}]"
        if self.step_column is not None:
            out += f".{self.step_column}"
        return out

    def __repr__(self) -> str:
        return f"InputPath({str(self)!r})"

    @property
    def field_path(self) -> "InputPath":
        return InputPath(section=self.section, field=self.field)


# --------------------------------------------------------------------------- specs
@dataclasses.dataclass(frozen=True)
class FieldSpec:
    """What the design says about one input (a section field, a table column or a chain step column)."""
    id: str
    attr: str
    label: str
    type: str
    section: str
    gate: str = ""
    table: str = ""                 # for a column: the table field it belongs to
    column: str = ""                # for a step column: the chain column it belongs to
    required: bool = False          # always required (`req: true`); rules that depend on other inputs live in ai-handover
    req_if: tuple = ()              # required when another input has one of these values
    forms: tuple[str, ...] = ()     # empty: every form
    owners: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    allow_other: bool = False
    pattern: str = ""
    unique: bool = False
    refs: tuple[str, ...] = ()
    hidden: bool = False
    cover: tuple[str, ...] = ()     # AI Act, GDPR, NIST AI RMF, ISO/IEC 42001 and best-practice codes
    enum: Any = None
    model: Any = None               # row, step or contract class
    columns: tuple["FieldSpec", ...] = ()
    raw: Any = dataclasses.field(default=None, repr=False, compare=False)

    @property
    def path(self) -> InputPath:
        return InputPath(section=self.section, field=self.table or self.id)

    def applies(self, form: str) -> bool:
        return not (self.raw or {}).get("disabled") and (not self.forms or form in self.forms)

    def default(self, form: str) -> Any:
        return default_for(self.raw or {}, form)

    def column_spec(self, name: str) -> "FieldSpec":
        for c in self.columns:
            if name in (c.id, c.attr):
                return c
        raise HandoverError(f"{self.section}.{self.id} has no column {name!r}")


@dataclasses.dataclass(frozen=True)
class SectionSpec:
    id: str
    attr: str
    title: str
    gate: str
    part: str
    forms: tuple[str, ...]
    owners: tuple[str, ...]
    cls: Any
    fields: tuple[FieldSpec, ...]
    raw: Any = dataclasses.field(default=None, repr=False, compare=False)

    def applies(self, form: str) -> bool:
        return not (self.raw or {}).get("disabled") and (not self.forms or form in self.forms)

    def field_spec(self, name: str) -> FieldSpec:
        for f in self.fields:
            if name in (f.id, f.attr):
                return f
        raise HandoverError(f"section {self.id} has no input {name!r}")


@dataclasses.dataclass(frozen=True)
class Problem:
    """One open item, as ai-handover validate reports it."""
    gate: str
    path: InputPath
    section_title: str
    label: str
    problem: str
    owners: tuple[str, ...]

    def __str__(self) -> str:
        return f"{self.gate} {self.section_title} › {self.label}: {self.problem}"


# --------------------------------------------------------------------------- normalisation (mirrors ai_handover.core)
def default_for(field: dict, form: str) -> Any:
    d = field.get("default")
    if isinstance(d, dict) and not (field.get("type") == "contract" and ("schema" in d or "name" in d)):
        d = d.get(form)
    return copy.deepcopy(d)


def _s(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.isoformat()[:10]
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return str(v)


def _stored(columns: list[dict]) -> list[dict]:
    return [c for c in columns if c.get("type") != "project_id"]


def _chain(r: dict, col: dict) -> list[dict]:
    sc = col.get("step_columns", [])
    if col["id"] in r:
        out = []
        for st in r[col["id"]] if isinstance(r[col["id"]], list) else []:
            if isinstance(st, dict):
                step = {c["id"]: _s(st.get(c["id"])) for c in sc}
                if any(v.strip() for v in step.values()):
                    out.append(step)
        return out
    out = [dict({c["id"]: "" for c in sc}, **{sc[0]["id"]: _s(r.get(k)).strip()})
           for k in col.get("from_columns", []) if sc and _s(r.get(k)).strip()]
    fa = col.get("from_after")
    if out and fa and _s(r.get(fa[0])).strip():
        out[0][fa[1]] = _s(r.get(fa[0])).strip()
    return out


def _json_cell(v: Any) -> str:
    return json.dumps(v, indent=2, ensure_ascii=False) if isinstance(v, (dict, list)) else _s(v)


def norm_rows(rows: Any, columns: list[dict]) -> list[dict]:
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        row = {c["id"]: (_chain(r, c) if c.get("type") == "chain" else _json_cell(r.get(c["id"])) if c.get("type") == "json"
                         else _s(r.get(c["id"]))) for c in _stored(columns)}
        if any(v if isinstance(v, list) else v.strip() for v in row.values()):
            out.append(row)
    return out


def norm_contract(obj: Any, contract: dict) -> dict:
    obj = obj if isinstance(obj, dict) else {}
    out = {f["id"]: _s(obj.get(f["id"])) for f in contract["fields"]}
    out["schema"] = norm_rows(obj.get("schema"), contract["schema_columns"])
    return out


def _contract_is_empty(c: dict) -> bool:
    return not c["schema"] and not any(v.strip() for k, v in c.items() if k != "schema")


def norm_value(field: dict, v: Any, contract: dict) -> Any:
    t = field.get("type", "text")
    if t == "table":
        return norm_rows(v, field["columns"])
    if t == "checks":
        return [_s(x) for x in (v if isinstance(v, list) else [])]
    if t == "bool":
        return v is True or _s(v).lower() in ("true", "yes")
    if t == "contract":
        return norm_contract(v, contract)
    if t == "contracts":
        cs = [norm_contract(c, contract) for c in (v if isinstance(v, list) else [])]
        return [c for c in cs if not _contract_is_empty(c)]
    return _s(v)


# --------------------------------------------------------------------------- typed values
_TEXT_TYPES = {"textarea": Markdown, "url": Url, "auto_id": SystemId, "json": JsonText}


def _scalar(spec: FieldSpec, s: str) -> Any:
    t = spec.type
    if t == "select":
        return spec.enum(s) if s != "" else None
    if t == "date":
        if s == "":
            return None
        if _DATE_RE.fullmatch(s):
            try:
                d = _dt.date.fromisoformat(s)
            except ValueError:
                return s
            return d if d.isoformat() == s else s
        return s
    if t == "number":
        if s == "":
            return None
        if _INT_RE.fullmatch(s) and str(int(s)) == s:
            return int(s)
        if _DEC_RE.fullmatch(s):
            try:
                d = Decimal(s)
            except InvalidOperation:
                return s
            return d if str(d) == s else s
        return s
    cls = _TEXT_TYPES.get(t)
    return cls(s) if cls else s


def to_model(spec: FieldSpec, v: Any) -> Any:
    """A normalised value (as ai-handover stores it) to its typed form."""
    t = spec.type
    if t == "table":
        return tuple(spec.model._from_norm(r) for r in v)
    if t == "chain":
        return tuple(spec.model._from_norm(x) for x in v)
    if t == "checks":
        return tuple(spec.enum(x) for x in v)
    if t == "bool":
        return bool(v)
    if t == "contract":
        return spec.model._from_norm(v)
    if t == "contracts":
        return tuple(spec.model._from_norm(c) for c in v)
    return _scalar(spec, v)


def to_raw(v: Any) -> Any:
    """A typed value back to the plain data ai-handover reads; normalising it gives the stored form."""
    if v is None:
        return None
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, Model):
        return v._raw()
    if isinstance(v, (list, tuple, set, frozenset)):
        return [to_raw(x) for x in v]
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (bool, int, float, _dt.date)):
        return v
    if isinstance(v, str):
        return str(v)
    if isinstance(v, dict):
        return {k: to_raw(x) for k, x in v.items()}
    return v


# --------------------------------------------------------------------------- base classes
class Model:
    """Base of every generated section, row, step and contract class."""
    __slots__ = ()
    _FIELDS: ClassVar[tuple[FieldSpec, ...]] = ()

    @classmethod
    def specs(cls) -> tuple[FieldSpec, ...]:
        return cls._FIELDS

    @classmethod
    def spec(cls, name: str) -> FieldSpec:
        for f in cls._FIELDS:
            if name in (f.id, f.attr):
                return f
        raise HandoverError(f"{cls.__name__} has no input {name!r}")

    @classmethod
    def _from_norm(cls, data: dict) -> "Model":
        return cls(**{f.attr: to_model(f, data.get(f.id, "")) for f in cls._FIELDS})

    def _raw(self) -> dict:
        return {f.id: to_raw(getattr(self, f.attr)) for f in self._FIELDS}

    _CONTRACT: ClassVar[dict] = {}

    def to_dict(self) -> dict:
        """The stored form of these inputs, as ai-handover writes them."""
        return {f.id: _norm_one(f, to_raw(getattr(self, f.attr)), self._CONTRACT) for f in self._FIELDS}


def _norm_one(f: FieldSpec, raw: Any, contract: dict) -> Any:
    if f.type == "chain":
        return _chain({f.id: raw}, f.raw)
    if f.type == "json":
        return _json_cell(raw)
    if f.type in ("table", "checks", "bool", "contract", "contracts"):
        return norm_value(f.raw, raw, contract)
    return _s(raw)


class Row(Model):
    __slots__ = ()


class Step(Model):
    __slots__ = ()


class ContractBase(Model):
    __slots__ = ()


class Section(Model):
    __slots__ = ()
    _SPEC: ClassVar[SectionSpec | None] = None

    @classmethod
    def section_spec(cls) -> SectionSpec:
        return cls._SPEC


# --------------------------------------------------------------------------- the handover
def _ai_handover_core():
    try:
        from ai_handover import core
    except ImportError as exc:
        raise HandoverError("this needs ai-handover installed (pip install the ai-handover client)") from exc
    return core


class HandoverBase:
    """Base of the generated ``Handover`` class of one design version."""
    __slots__ = ()
    DESIGN: ClassVar[dict] = {}
    SECTIONS: ClassVar[tuple[SectionSpec, ...]] = ()

    # ---- design
    @classmethod
    def design_ref(cls) -> dict:
        d = cls.DESIGN.get("design", {})
        return {"id": d.get("id", ""), "name": d.get("name", ""), "version": d.get("version", "")}

    @classmethod
    def section_spec(cls, section_id: str) -> SectionSpec:
        for s in cls.SECTIONS:
            if section_id in (s.id, s.attr):
                return s
        raise HandoverError(f"no section {section_id!r} in design {cls.design_ref()['version']}")

    @classmethod
    def spec(cls, path: str | InputPath) -> FieldSpec:
        """The FieldSpec of a section input, a table column or a chain step column."""
        p = path if isinstance(path, InputPath) else InputPath(path)
        f = cls.section_spec(p.section).field_spec(p.field)
        if p.column is not None:
            f = f.column_spec(p.column)
        if p.step_column is not None:
            f = f.column_spec(p.step_column)
        return f

    @classmethod
    def inputs(cls, form: str | None = None) -> Iterator[FieldSpec]:
        """Every section input (tables as one input) in design order, for one form or all."""
        for s in cls.SECTIONS:
            if form is None or s.applies(form):
                for f in s.fields:
                    if form is None or f.applies(form):
                        yield f

    @classmethod
    def covering_paths(cls, code: str, form: str | None = None) -> list[InputPath]:
        """Every input path whose cover list names this requirement. "AIA 27" matches "AIA 27(1)(a)-(f)";
        NIST and ISO codes may be given with or without their prefix ("MAP 5.1", "ISO A.5.4")."""
        wanted = {code.strip()}
        if not code.startswith(("NIST ", "AIA ", "GDPR ", "ISO ", "BP ", "MS ")):
            wanted.add("NIST " + code.strip())
        if code.startswith("ISO ") and not code.startswith("ISO 42001 "):
            wanted.add("ISO 42001 " + code[4:].strip())
        out = []
        for f in cls.inputs(form):
            if any(_cover_matches(c, w) for c in f.cover for w in wanted):
                out.append(f.path)
        return out

    # ---- construction
    @classmethod
    def blank(cls, form: str | None = None, system_id: str | None = None) -> "HandoverBase":
        """A new handover: the design's defaults for the form and a fresh system id."""
        form = form if form in cls.DESIGN["forms"] else next(iter(cls.DESIGN["forms"]))
        return cls._build(form, {"project": {"system_id": system_id or str(uuid.uuid4())}}, {}, {})

    @classmethod
    def from_doc(cls, doc: dict) -> "HandoverBase":
        """Load a handover file already parsed (a 3.x Handover or HandoverStarter document). Older files
        (2.x YAML or project JSON) are upgraded with ai-handover's state_from_doc when ai-handover is installed."""
        if not isinstance(doc, dict):
            raise HandoverError("not a handover file")
        if isinstance(doc.get("sections"), dict) and doc.get("kind") in ("Handover", "HandoverStarter"):
            md = doc.get("metadata") or {}
            form, secs = md.get("form", ""), doc["sections"]
            unmapped = copy.deepcopy(doc.get("unmapped")) if isinstance(doc.get("unmapped"), dict) else {}
            values, lost = cls._split(secs, unmapped)
            report = {"source": _s(doc.get("apiVersion")), "file_design": md.get("design") or {}, "unmapped": lost}
        else:
            core = _ai_handover_core()
            try:
                state, rep = core.state_from_doc(doc, core.load_design())
            except ValueError as exc:
                raise HandoverError(str(exc)) from exc
            form, values, unmapped = state["form"], state["values"], state.get("unmapped", {})
            report = {"source": rep["source"], "file_design": rep["file_design"], "unmapped": rep["unmapped"]}
        if form not in cls.DESIGN["forms"]:
            form = next(iter(cls.DESIGN["forms"]))
        sid = _s((values.get("project") or {}).get("system_id"))
        if not _UUID_RE.fullmatch(sid):
            values.setdefault("project", {})["system_id"] = str(uuid.uuid4())
            report["system_id_replaced"] = sid
        return cls._build(form, values, unmapped, report)

    @classmethod
    def from_json(cls, source: str | Path) -> "HandoverBase":
        return cls.from_doc(json.loads(_read(source)))

    @classmethod
    def from_yaml(cls, source: str | Path) -> "HandoverBase":
        """Read a handover YAML file (a path or the text). Uses ai-handover's own YAML reader when installed,
        else PyYAML; JSON text is read without either."""
        text = _read(source)
        if text.lstrip().startswith("{"):
            return cls.from_doc(json.loads(text))
        try:
            from ai_handover import core
            return cls.from_doc(core.load_yaml(text))
        except ImportError:
            pass
        try:
            import yaml
        except ImportError as exc:
            raise HandoverError("reading YAML needs ai-handover or PyYAML installed; JSON needs neither") from exc
        return cls.from_doc(yaml.safe_load(text))

    @classmethod
    def _split(cls, secs: dict, unmapped: dict) -> tuple[dict, list[str]]:
        """state_from_doc for a 3.x file: known inputs to values, the rest to unmapped (nothing is dropped)."""
        known = {s.id: {f.id for f in s.fields} for s in cls.SECTIONS}
        values: dict[str, dict] = {}
        lost: list[str] = []
        for sid, data in secs.items():
            if not isinstance(data, dict):
                continue
            if sid not in known:
                unmapped[sid] = data
                lost.append(sid)
                continue
            for fid, v in data.items():
                if fid in known[sid]:
                    values.setdefault(sid, {})[fid] = v
                else:
                    unmapped.setdefault(sid, {})[fid] = v
                    lost.append(f"{sid}.{fid}")
        return values, lost

    @classmethod
    def _build(cls, form: str, values: dict, unmapped: dict, metadata: dict) -> "HandoverBase":
        unmapped = dict(unmapped)
        kwargs: dict[str, Any] = {}
        inactive: dict[str, Any] = {}
        for s in cls.SECTIONS:
            data = values.get(s.id) or {}
            if not s.applies(form):
                if data:
                    inactive[s.id] = data
                continue
            fields = {}
            for f in s.fields:
                v = data.get(f.id)
                if not f.applies(form):
                    if v is not None:
                        inactive.setdefault(s.id, {})[f.id] = v
                    continue
                if v is None:
                    v = f.default(form)
                fields[f.attr] = to_model(f, norm_value(f.raw, v, cls.DESIGN["contract"]))
            extras = unmapped.pop(s.id, None)
            if extras is not None and not isinstance(extras, dict):
                unmapped[s.id] = extras
                extras = None
            kwargs[s.attr] = s.cls(**fields, extras=extras or {})
        return cls(form=form, **kwargs, extras=unmapped, inactive=inactive, metadata=metadata)

    # ---- reading
    @property
    def system_id(self) -> str:
        project = getattr(self, "project", None)
        return str(project.system_id) if project is not None else ""

    def section(self, section_id: str) -> Section | None:
        return getattr(self, self.section_spec(section_id).attr)

    def get(self, path: str | InputPath) -> Any:
        """The value at an input path. A section that does not apply to the form reads as None."""
        p = path if isinstance(path, InputPath) else InputPath(path)
        s = self.section_spec(p.section)
        sec = getattr(self, s.attr)
        if sec is None:
            return None
        f = s.field_spec(p.field)
        value = getattr(sec, f.attr, None)
        if p.row is None:
            return value
        row = _index(value, p.row, p)
        if p.column is None:
            return row
        col = f.column_spec(p.column)
        value = getattr(row, col.attr)
        if p.step is None:
            return value
        step = _index(value, p.step, p)
        return step if p.step_column is None else getattr(step, col.column_spec(p.step_column).attr)

    def covering(self, code: str) -> list[InputPath]:
        """Input paths of this handover's form that give evidence for a requirement ("AIA 27", "MAP 5.1")."""
        return self.covering_paths(code, self.form)

    def section_values(self, section_id: str) -> dict:
        """One section in its stored form, exactly as ai-handover writes it (project_id cells filled in)."""
        s = self.section_spec(section_id)
        sec = getattr(self, s.attr)
        if sec is None:
            return {}
        out = {}
        for f in s.fields:
            if not f.applies(self.form):
                continue
            v = norm_value(f.raw, to_raw(getattr(sec, f.attr)), self.DESIGN["contract"])
            if f.type == "table":
                pid = [c["id"] for c in f.raw["columns"] if c.get("type") == "project_id"]
                if pid:
                    v = [dict(r, **{k: self.system_id for k in pid}) for r in v]
            out[f.id] = v
        return out

    def unmapped(self) -> dict:
        out = copy.deepcopy(self.extras)
        for s in self.SECTIONS:
            sec = getattr(self, s.attr)
            if sec is not None and sec.extras:
                out[s.id] = copy.deepcopy(sec.extras)
        return out

    # ---- writing
    def to_doc(self, now: str | None = None, status: bool = False) -> dict:
        """The handover document ai-handover writes (``build_doc``). ``status`` adds the gate status, which needs
        ai-handover installed."""
        doc: dict[str, Any] = {
            "apiVersion": API,
            "kind": "Handover",
            "metadata": {
                "form": self.form,
                "form_title": self.DESIGN["forms"].get(self.form, self.form),
                "system_id": self.system_id,
                "design": self.design_ref(),
                "tool_version": f"rai-events {_version()}",
                "generated_at": now or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            "sections": {s.id: self.section_values(s.id) for s in self.SECTIONS if s.applies(self.form)},
        }
        if status:
            core = _ai_handover_core()
            doc["status"] = core.build_doc(self.state(), self._rule_design(core), now or doc["metadata"]["generated_at"])["status"]
        unmapped = self.unmapped()
        if unmapped:
            doc["unmapped"] = unmapped
        return doc

    def to_json(self, **kw: Any) -> str:
        return json.dumps(self.to_doc(**kw), indent=2, ensure_ascii=False) + "\n"

    def to_yaml(self, **kw: Any) -> str:
        doc = self.to_doc(**kw)
        try:
            from ai_handover import core
            return core.doc_to_yaml(doc)
        except ImportError:
            pass
        try:
            import yaml
        except ImportError as exc:
            raise HandoverError("writing YAML needs ai-handover or PyYAML installed; use to_json()") from exc
        return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)

    def state(self) -> dict:
        """The state ai-handover works on: {"form", "values", "unmapped"}."""
        st: dict[str, Any] = {"form": self.form, "values": {s.id: self.section_values(s.id) for s in self.SECTIONS if s.applies(self.form)}}
        unmapped = self.unmapped()
        if unmapped:
            st["unmapped"] = unmapped
        return st

    # ---- checking
    def _rule_design(self, core: Any) -> dict:
        design = core.load_design()
        have = design.get("design", {}).get("version")
        want = self.design_ref()["version"]
        if have != want:
            raise HandoverError(f"ai-handover has design {have}; these classes are for design {want}. "
                                "Install the matching ai-handover, or regenerate the classes with rai-events codegen.")
        return design

    def problems(self, gate: str | None = None, today: str | None = None) -> list[Problem]:
        """Open items as ai-handover validate reports them, using ai-handover's own rules. With a gate, the
        problems of that gate and the ones before it (as ``ai-handover validate --gate``); without, every gate."""
        core = _ai_handover_core()
        design = self._rule_design(core)
        status = core.validate(self.state(), design, today)
        gates = list(status)
        if gate is not None:
            if gate not in gates:
                raise HandoverError(f"gate must be one of {', '.join(gates)}")
            gates = gates[: gates.index(gate) + 1]
        return [Problem(gate=g, path=InputPath(section=m["section"], field=m["field"]), section_title=m["section_title"],
                        label=m["label"], problem=m["problem"], owners=tuple(m["owner"]))
                for g in gates for m in status[g]["missing"]]

    def passes(self, gate: str, today: str | None = None) -> bool:
        return not self.problems(gate, today)


def _index(seq: Any, i: int, p: InputPath) -> Any:
    try:
        return seq[i]
    except (IndexError, TypeError) as exc:
        raise HandoverError(f"{p}: no item {i}") from exc


def _cover_matches(code: str, wanted: str) -> bool:
    return code == wanted or (code.startswith(wanted) and not code[len(wanted)].isalnum())


def _read(source: str | Path) -> str:
    if isinstance(source, Path) or ("\n" not in str(source) and len(str(source)) < 4096 and Path(str(source)).is_file()):
        return Path(source).read_text(encoding="utf-8")
    return str(source)


def _version() -> str:
    from .. import __version__
    return __version__


# --------------------------------------------------------------------------- section diff
def diff(old: HandoverBase, new: HandoverBase, cells: bool = False) -> dict[str, list[InputPath]]:
    """Inputs that changed from ``old`` to ``new``, per section of ``new``'s form, in design order.

    Field level by default, the same set as ai-handover's ``changed_fields``. With ``cells``, a table also gives
    the rows added or removed (``table[3]``) and the cells changed (``table[1].column``)."""
    if type(old).DESIGN is not type(new).DESIGN:
        raise HandoverError("diff needs two handovers of the same design version")
    form = new.form
    out: dict[str, list[InputPath]] = {}
    for s in new.SECTIONS:
        if not s.applies(form):
            continue
        for f in s.fields:
            if not f.applies(form):
                continue
            a, b = _norm_for(old, s, f, form), _norm_for(new, s, f, form)
            if a == b:
                continue
            paths = out.setdefault(s.id, [])
            fp = InputPath(section=s.id, field=f.id)
            if not cells or f.type != "table":
                paths.append(fp)
                continue
            for i in range(max(len(a), len(b))):
                if i >= len(a) or i >= len(b):
                    paths.append(InputPath(section=s.id, field=f.id, row=i))
                    continue
                for c in f.columns:
                    if a[i].get(c.id) != b[i].get(c.id):
                        paths.append(InputPath(section=s.id, field=f.id, row=i, column=c.id))
    return out


def _norm_for(h: HandoverBase, s: SectionSpec, f: FieldSpec, form: str) -> Any:
    """changed_fields reads the old handover with the new one's form: its stored value, else the default."""
    sec = getattr(h, s.attr)
    raw = None
    if sec is not None and f.applies(h.form):
        raw = to_raw(getattr(sec, f.attr))
    elif f.id in (h.inactive.get(s.id) or {}):
        raw = h.inactive[s.id][f.id]
    if raw is None:
        raw = f.default(form)
    return norm_value(f.raw, raw, h.DESIGN["contract"])


# --------------------------------------------------------------------------- binding generated classes to the design
def _spec(raw: dict, section: str, gate: str, ns: dict, taken: frozenset[str], *, table: str = "",
          column: str = "", section_owners: tuple = (), roles: tuple = (), enum_ids: tuple = (), model_name: str = "") -> FieldSpec:
    t = raw.get("type", "text")
    enum_cls = ns[enum_class(*enum_ids)] if t in ("select", "checks") else None
    model = ns[model_name] if model_name else None
    return FieldSpec(
        id=raw["id"], attr=attr_name(raw["id"], taken), label=raw.get("label", raw["id"]), type=t, section=section, gate=gate,
        table=table, column=column, required=raw.get("req") is True, req_if=tuple(raw.get("req_if") or ()),
        forms=tuple(raw.get("forms") or ()), owners=tuple(raw.get("owner") or section_owners or roles),
        options=tuple(raw.get("options") or ()), allow_other=bool(raw.get("allow_other")), pattern=raw.get("pattern", ""),
        unique=bool(raw.get("unique")), refs=tuple(raw.get("refs") or ()), hidden=bool(raw.get("hidden")),
        cover=tuple(raw.get("cover") or ()), enum=enum_cls, model=model, raw=raw)


RESERVED = frozenset({"extras", "specs", "spec", "to_dict", "section_spec"})


def bind(ns: dict, design: dict) -> None:
    """Attach FieldSpecs to the generated classes in namespace ``ns`` (a module's globals)."""
    roles = tuple(design.get("roles", {}))
    contract = design["contract"]

    def columns(cols: list[dict], section: str, gate: str, table: str, row: str, cover: tuple, owners: tuple) -> tuple[FieldSpec, ...]:
        out = []
        stem = row[:-3]
        for c in _stored(cols):
            raw = dict(c)
            raw.setdefault("cover", list(cover))
            if c.get("type") == "chain":
                step = step_class(stem, c["id"])
                steps = tuple(_spec(dict(x, cover=x.get("cover", list(cover))), section, gate, ns, RESERVED, table=table,
                                    column=c["id"], section_owners=owners, roles=roles, enum_ids=(stem, c["id"], x["id"]))
                              for x in c.get("step_columns", []))
                ns[step]._FIELDS = steps
                spec = _spec(raw, section, gate, ns, RESERVED, table=table, section_owners=owners, roles=roles,
                             model_name=step)
                spec = dataclasses.replace(spec, columns=steps)
            else:
                spec = _spec(raw, section, gate, ns, RESERVED, table=table, section_owners=owners, roles=roles,
                             enum_ids=(stem, c["id"]))
            out.append(spec)
        return tuple(out)

    cfields = tuple(_spec(f, "", "", ns, RESERVED, roles=roles, enum_ids=("contract", f["id"]))
                    for f in contract["fields"])
    schema = columns(contract["schema_columns"], "", "", "schema", "ContractSchemaRow", (), roles)
    ns["ContractSchemaRow"]._FIELDS = schema
    contract_schema = FieldSpec(id="schema", attr="schema", label="Schema", type="table", section="", model=ns["ContractSchemaRow"],
                                columns=schema, raw={"id": "schema", "type": "table", "columns": contract["schema_columns"]})
    ns["Contract"]._FIELDS = cfields + (contract_schema,)
    for name in ("Contract", "ContractSchemaRow"):
        ns[name]._CONTRACT = contract

    sections = []
    for s in design["sections"]:
        sec_owners = tuple(s.get("owner") or ())
        specs = []
        for f in s["fields"]:
            t = f.get("type", "text")
            if t == "table":
                row = row_class(s["id"], f["id"])
                cols = columns(f["columns"], s["id"], s.get("gate", ""), f["id"], row, tuple(f.get("cover") or ()),
                               tuple(f.get("owner") or sec_owners))
                ns[row]._FIELDS = cols
                spec = dataclasses.replace(_spec(f, s["id"], s.get("gate", ""), ns, RESERVED, section_owners=sec_owners,
                                                 roles=roles, model_name=row), columns=cols)
            elif t in ("contract", "contracts"):
                spec = dataclasses.replace(_spec(f, s["id"], s.get("gate", ""), ns, RESERVED, section_owners=sec_owners,
                                                 roles=roles, model_name="Contract"), columns=ns["Contract"]._FIELDS)
            else:
                spec = _spec(f, s["id"], s.get("gate", ""), ns, RESERVED, section_owners=sec_owners, roles=roles,
                             enum_ids=(s["id"], f["id"]))
            specs.append(spec)
        cls = ns[section_class(s["id"])]
        cls._FIELDS = tuple(specs)
        sspec = SectionSpec(id=s["id"], attr=attr_name(s["id"]), title=s.get("title", s["id"]), gate=s.get("gate", ""),
                            part=s.get("part", ""), forms=tuple(s.get("forms") or ()), owners=sec_owners or roles, cls=cls,
                            fields=tuple(specs), raw=s)
        cls._SPEC = sspec
        cls._CONTRACT = contract
        sections.append(sspec)
    ns["Handover"].DESIGN = design
    ns["Handover"].SECTIONS = tuple(sections)
