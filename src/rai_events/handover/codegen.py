"""Generate the handover classes from a handover design.

    rai-events codegen handover --design path/to/handover.design.json --out src/rai_events/handover/v3_10
    rai-events codegen handover --design src/rai_events/handover/v3_10/design.json --out src/rai_events/handover/v3_10 --check

The generator keeps only what the classes need from the design (ids, labels, types, options, defaults, forms,
owners, gates, required flags, patterns and cover codes) in ``design.json`` next to the classes. Help texts, how-to
notes, references, starters and the validation rules stay in ai-handover, which ``problems()`` calls. Because the
kept design is enough to generate again, ``--check`` can run on it in CI.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._runtime import RESERVED, HandoverBase, _stored, attr_name, enum_class, member_name, row_class, section_class, step_class

KEEP_DESIGN = ("id", "name", "version", "updated")
KEEP_SECTION = ("id", "part", "gate", "title", "forms", "owner", "disabled")
KEEP_FIELD = ("id", "label", "type", "req", "req_if", "forms", "owner", "options", "allow_other", "default", "pattern",
              "cover", "hidden", "disabled", "unique", "refs")
KEEP_COLUMN = ("id", "label", "type", "options", "allow_other", "pattern", "unique", "refs", "req_if", "max_steps",
               "min_steps", "from_columns", "from_after", "json_object", "cover")
TOP_FIELDS = ("form", "extras", "inactive", "metadata")

_SCALAR = {
    "text": ("str", '""'), "email": ("str", '""'), "uuid": ("str", '""'),
    "textarea": ("Markdown", 'Markdown("")'), "url": ("Url", 'Url("")'), "auto_id": ("SystemId", 'SystemId("")'),
    "json": ("JsonText", 'JsonText("")'), "date": ("date | str | None", "None"), "number": ("int | Decimal | str | None", "None"),
    "bool": ("bool", "False"),
}


class CodegenError(ValueError):
    pass


def _keep(obj: dict, keys: tuple[str, ...]) -> dict:
    return {k: obj[k] for k in keys if k in obj}


def _column(c: dict) -> dict:
    out = _keep(c, KEEP_COLUMN)
    if c.get("type") == "chain":
        out["step_columns"] = [_column(x) for x in c.get("step_columns", [])]
    return out


def _field(f: dict) -> dict:
    out = _keep(f, KEEP_FIELD)
    if "columns" in f:
        out["columns"] = [_column(c) for c in f["columns"]]
    return out


def trim(design: dict) -> dict:
    """The part of a design the classes need. Trimming a trimmed design gives the same design."""
    if "design" not in design or "forms" not in design or "sections" not in design:
        raise CodegenError("not a 3.x handover design (needs design, forms and sections)")
    return {
        "design": _keep(design["design"], KEEP_DESIGN),
        "forms": design["forms"],
        "roles": design.get("roles", {}),
        "gates": {g: _keep(v, ("name",)) for g, v in design.get("gates", {}).items()},
        "contract": {"fields": [_field(f) for f in design["contract"]["fields"]],
                     "schema_columns": [_column(c) for c in design["contract"]["schema_columns"]]},
        "sections": [dict(_keep(s, KEEP_SECTION), fields=[_field(f) for f in s["fields"]]) for s in design["sections"]],
    }


def package_name(version: str) -> str:
    major, minor = version.split(".")[:2]
    return f"v{major}_{minor}"


# --------------------------------------------------------------------------- writing
def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _doc(text: str) -> str:
    return '"""' + text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"').strip() + '"""'


def _comment(text: str) -> str:
    return " ".join(str(text).split())


class _Gen:
    def __init__(self, design: dict) -> None:
        self.design = design
        self.version = design["design"]["version"]
        self.enums: dict[str, tuple[str, list[str]]] = {}      # name -> (where, options)
        self.rows: list[str] = []
        self.sections: list[str] = []
        self.names: dict[str, str] = {}

    def claim(self, name: str, where: str) -> str:
        if name in self.names and self.names[name] != where:
            raise CodegenError(f"class name {name} is used by both {self.names[name]} and {where}")
        self.names[name] = where
        return name

    def enum(self, name: str, where: str, options: list[str]) -> str:
        self.claim(name, where)
        self.enums[name] = (where, list(options))
        return name

    def annotation(self, spec: dict, where: str, enum_ids: tuple[str, ...], model: str = "") -> tuple[str, str]:
        t = spec.get("type", "text")
        if t in ("select", "checks"):
            name = self.enum(enum_class(*enum_ids), where, spec.get("options", []))
            return (f"{name} | None", "None") if t == "select" else (f"tuple[{name}, ...]", "()")
        if t in ("table", "chain", "contracts"):
            return f"tuple[{model}, ...]", "()"
        if t == "contract":
            return "Contract", "field(default_factory=Contract)"
        if t not in _SCALAR:
            raise CodegenError(f"{where}: unknown input type {t!r}")
        return _SCALAR[t]

    def attrs(self, specs: list[dict], where: str, line: Any) -> list[str]:
        out, seen = [], set()
        for spec in specs:
            attr = attr_name(spec["id"], RESERVED)
            if attr in seen:
                raise CodegenError(f"{where}: two inputs map to the attribute {attr}")
            seen.add(attr)
            ann, default = line(spec)
            label = _comment(spec.get("label", spec["id"]))
            cover = ", ".join(spec.get("cover") or [])
            out.append(f"    #: {label}" + (f" [{cover}]" if cover else ""))
            out.append(f"    {attr}: {ann} = {default}")
        return out

    def model_class(self, name: str, base: str, doc: str, body: list[str], extras: bool = False) -> str:
        lines = ["@dataclass(slots=True, kw_only=True)", f"class {name}({base}):", f"    {_doc(doc)}", *body]
        if extras:
            lines.append("    #: Inputs this design does not know (kept, written back under unmapped)")
            lines.append("    extras: dict[str, Any] = field(default_factory=dict)")
        return "\n".join(lines)

    def table(self, owner: str, columns: list[dict], where: str, cover: list[str]) -> str:
        """Row class (and its chain step classes) for a table or the contract schema; returns the row class name."""
        row = self.claim(owner + "Row", where)
        stem = owner
        body_specs = []
        for c in _stored(columns):
            c = dict(c, cover=c.get("cover", cover))
            if c.get("type") == "chain":
                step = self.claim(step_class(stem, c["id"]), f"{where}.{c['id']}")
                steps = [dict(x, cover=x.get("cover", cover)) for x in c.get("step_columns", [])]
                body = self.attrs(steps, f"{where}.{c['id']}",
                                  lambda x, c=c: self.annotation(x, f"{where}.{c['id']}.{x['id']}", (stem, c["id"], x["id"])))
                self.rows.append(self.model_class(step, "Step", f"A step of {where}.{c['id']}: {_comment(c.get('label', ''))}.", body))
                body_specs.append((c, step))
            else:
                body_specs.append((c, ""))
        body = self.attrs([c for c, _ in body_specs], where,
                          lambda c: self.annotation(c, f"{where}.{c['id']}", (stem, c["id"]), dict((x["id"], m) for x, m in body_specs)[c["id"]]))
        self.rows.append(self.model_class(row, "Row", f"A row of {where}.", body))
        return row

    def run(self) -> dict[str, str]:
        d = self.design
        contract = d["contract"]
        cfields = self.attrs(contract["fields"], "contract",
                             lambda f: self.annotation(f, f"contract.{f['id']}", ("contract", f["id"])))
        self.table("ContractSchema", contract["schema_columns"], "contract.schema", [])
        self.claim("Contract", "contract")
        contract_cls = self.model_class("Contract", "ContractBase", "A data contract: where the data is, who owns it, and its schema.",
                                        cfields + ["    #: Schema (one row per column)", "    schema: tuple[ContractSchemaRow, ...] = ()"])

        section_attrs = []
        for s in d["sections"]:
            name = self.claim(section_class(s["id"]), s["id"])
            models: dict[str, str] = {}
            for f in s["fields"]:
                if f.get("type") == "table":
                    models[f["id"]] = self.table(row_class(s["id"], f["id"])[:-3], f["columns"], f"{s['id']}.{f['id']}", f.get("cover") or [])
                elif f.get("type") in ("contract", "contracts"):
                    models[f["id"]] = "Contract"
            body = self.attrs(s["fields"], s["id"],
                              lambda f, s=s, models=models: self.annotation(f, f"{s['id']}.{f['id']}", (s["id"], f["id"]), models.get(f["id"], "")))
            forms = ", ".join(s.get("forms") or d["forms"])
            doc = f"{s.get('title', s['id'])}. Section {s['id']}, gate {s.get('gate', '-')}, forms {forms}."
            self.sections.append(self.model_class(name, "Section", doc, body, extras=True))
            attr = attr_name(s["id"])
            if attr in TOP_FIELDS or hasattr(HandoverBase, attr):
                raise CodegenError(f"section id {s['id']} clashes with a Handover attribute")
            section_attrs.append(f"    #: {_comment(s.get('title', s['id']))}")
            section_attrs.append(f"    {attr}: {name} | None = None")

        top = [f"    form: str = {_q(next(iter(d['forms'])))}", *section_attrs,
               "    #: Sections this design does not know, and other unmapped values (written back under unmapped)",
               "    extras: dict[str, Any] = field(default_factory=dict)",
               "    #: Values for sections or inputs that do not apply to this form (kept, not written)",
               "    inactive: dict[str, Any] = field(default_factory=dict, compare=False)",
               "    #: What loading found: the file's format and design, inputs moved to unmapped",
               "    metadata: dict[str, Any] = field(default_factory=dict, compare=False)"]
        handover = self.model_class("Handover", "HandoverBase",
                                    f"{d['design'].get('name', 'Handover')}, design {self.version}. One attribute per section; "
                                    "a section that does not apply to the form is None.", top)
        return self.files(contract_cls, handover)

    def header(self, what: str) -> str:
        return (f'"""{what} of handover design {self.version}.\n\nGenerated by rai-events codegen from design.json. '
                'Do not edit: change the design and run the generator again."""\n')

    def files(self, contract_cls: str, handover: str) -> dict[str, str]:
        enums = [self.header("Options (select and checks inputs)"), "from __future__ import annotations\n",
                 "from .._runtime import OptionEnum\n", f"__all__ = {_list(self.enums)}\n"]
        for name, (where, options) in self.enums.items():
            used: set[str] = set()
            lines = [f"class {name}(OptionEnum):", f"    {_doc('Options of ' + where + '.')}"]
            lines += [f"    {member_name(o, used)} = {_q(o)}" for o in options]
            enums.append("\n" + "\n".join(lines) + "\n")
        imports = ("from __future__ import annotations\n\nfrom dataclasses import dataclass, field\nfrom datetime import date\n"
                   "from decimal import Decimal\nfrom typing import Any\n\n")
        row_names = [n for n, w in self.names.items() if n.endswith(("Row", "Step")) or n == "Contract"]
        rows = [self.header("Table rows, chain steps and the data contract"), imports,
                "from .._runtime import ContractBase, JsonText, Markdown, Row, Step, SystemId, Url\nfrom .enums import *  # noqa: F401,F403\n\n",
                f"__all__ = {_list(row_names)}\n"]
        rows += ["\n\n" + r + "\n" for r in self.rows] + ["\n\n" + contract_cls + "\n"]
        sec_names = [section_class(s["id"]) for s in self.design["sections"]] + ["Handover"]
        sections = [self.header("Sections and the handover"), imports,
                    "from .._runtime import HandoverBase, JsonText, Markdown, Section, SystemId, Url\n"
                    "from .enums import *  # noqa: F401,F403\nfrom .rows import *  # noqa: F401,F403\n\n",
                    f"__all__ = {_list(sec_names)}\n"]
        sections += ["\n\n" + s + "\n" for s in self.sections] + ["\n\n" + handover + "\n"]
        init = (self.header("Classes") + "\nfrom __future__ import annotations\n\nimport json\nfrom importlib import resources\n\n"
                "from .._runtime import FieldSpec, InputPath, Problem, bind, diff  # noqa: F401\n"
                "from .enums import *  # noqa: F401,F403\nfrom .rows import *  # noqa: F401,F403\n"
                "from .sections import *  # noqa: F401,F403\nfrom .sections import Handover\n\n"
                f"DESIGN_VERSION = {_q(self.version)}\n"
                'DESIGN = json.loads(resources.files(__package__).joinpath("design.json").read_text(encoding="utf-8"))\n'
                'if DESIGN["design"]["version"] != DESIGN_VERSION:\n'
                '    raise ImportError(f"design.json is {DESIGN[\'design\'][\'version\']}, the classes are {DESIGN_VERSION}: run rai-events codegen")\n'
                "bind(globals(), DESIGN)\n")
        return {
            "__init__.py": init,
            "enums.py": "".join(enums),
            "rows.py": "".join(rows),
            "sections.py": "".join(sections),
            "design.json": json.dumps(self.design, indent=1, ensure_ascii=False) + "\n",
        }


def _list(names: Any) -> str:
    items = sorted(names)
    return "[\n" + "".join(f"    {_q(n)},\n" for n in items) + "]"


def generate(design: dict) -> dict[str, str]:
    """{file name: text} for the package of this design."""
    return _Gen(trim(design)).run()


def write(design_path: str | Path, out: str | Path, check: bool = False) -> list[str]:
    """Write the package, or with ``check`` list the files that differ from what would be written."""
    design = json.loads(Path(design_path).read_text(encoding="utf-8"))
    files = generate(design)
    out = Path(out)
    stale = []
    for name, text in files.items():
        path = out / name
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current != text:
            stale.append(str(path))
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
    return stale
