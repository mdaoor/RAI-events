"""Generate the core event schemas from docs/plan/events.md.

    python tools/gen_schemas.py            # write src/rai_events/schemas/types/*.schema.json and catalog.json
    python tools/gen_schemas.py --check    # fail if the committed schemas differ from events.md (used in CI)

events.md is the source: every `rai.*` type in its tables gets a JSON Schema for its `data`, with the fields listed in
its "Required data" column. Types the RAI server already emits ("E", "as today") take the server's own schema, copied
into tools/server_schemas/ from mdaoor/lightweight-RAI-server src/server/docs/events.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVENTS_MD = ROOT / "docs" / "plan" / "events.md"
SERVER = ROOT / "tools" / "server_schemas"
OUT = ROOT / "src" / "rai_events" / "schemas"
SCHEMA_VERSION = "1.0.0"
BLOCKS = "rai:schema:blocks:1.0.0#/$defs/"
BLOCK_NAMES = ["GroupMetric", "ArtifactRef", "DatasetRef", "ModelRef", "ConfigRef", "CodeRef", "Metric", "Finding",
               "Actor", "EvidenceRef", "InputPathRef", "ContractRef"]
CLASSES = ["inference_sample", "governance", "security", "operational"]

# defaults by field name, used when the catalog does not name a block
NAME_BLOCK = {"dataset": "DatasetRef", "report": "EvidenceRef", "code": "CodeRef", "config": "ConfigRef",
              "model": "ModelRef", "actor": "Actor"}
ARRAY_BLOCK = {"metrics": "Metric", "fairness": "GroupMetric", "datasets": "DatasetRef", "findings": "Finding"}
BOOLEAN = {"passed", "match", "breaking", "ready", "explanation_given", "ai_disclosed", "approval_required"}
COUNT = {"rows", "documents", "checks_total", "count", "requests", "errors", "events", "sample_size", "chain_seq",
         "audit_seq", "open_high", "scenarios", "failures"}
AMOUNT = {"latency_ms", "duration_s", "traffic_percent", "time_to_stop_s", "seconds_spent", "retention_days",
          "latency_p50_ms", "latency_p95_ms", "tokens_in", "tokens_out"}
OBJECT_FIELDS = {"scan"}   # a parenthesis of backticked names that lists sub-fields, not allowed values
SECTION_COMMON = ("`system_id`, `handover_version`, `design_version`, `record_sha256`, `section_sha256`, "
                  "`changed[]` (input paths), `author`, `gate`, `section` (the typed section)")
# stage priority: later parts of events.md describe a type more precisely than the audit list in part 4
PRIORITY = {"3": 2, "4": 1, "5": 3, "6": 4}


def split_top(text: str, sep: str = ",") -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def ref(block: str) -> dict:
    return {"$ref": BLOCKS + block}


def field_schema(name: str, array: bool, paren: str | None) -> dict:
    blocks = [b for b in BLOCK_NAMES if paren and re.search(rf"\b{b}\b", paren)]
    enum = None
    if paren and name not in OBJECT_FIELDS:
        parts = [p.strip() for p in re.split(r",|/", paren)]
        if parts and all(re.fullmatch(r"`[a-z0-9_]+`", p) for p in parts):
            enum = [p.strip("`") for p in parts]
    if blocks:
        item = ref(blocks[0]) if len(blocks) == 1 else {"anyOf": [ref(b) for b in blocks]}
    elif array and name in ARRAY_BLOCK:
        item = ref(ARRAY_BLOCK[name])
    elif not array and name in NAME_BLOCK:
        item = ref(NAME_BLOCK[name])
    elif name == "target":
        item = {"anyOf": [ref("ModelRef"), ref("ConfigRef")]}
    elif enum:
        item = {"enum": enum}
    elif name in OBJECT_FIELDS:
        item = {"type": "object"}
    elif name == "sha256" or name.endswith("_sha256"):
        item = ref("Sha256")
    elif name == "system_id":
        item = {"type": "string", "minLength": 1}
    elif name == "gate":
        item = {"type": "string", "pattern": "^G[0-3]$"}
    elif name in BOOLEAN:
        item = {"type": "boolean"}
    elif name in COUNT:
        item = {"type": "integer", "minimum": 0}
    elif name in AMOUNT:
        item = {"type": "number", "minimum": 0}
    elif name.endswith("_on"):
        item = {"type": "string", "anyOf": [{"format": "date"}, {"format": "date-time"}]}
    else:
        item = {}
    if paren and not blocks and not enum:
        item = {**item, "description": paren}
    return {"type": "array", "items": item} if array else item


def data_schema(cell: str) -> tuple[dict, list[str], list[list[str]]]:
    props: dict[str, dict] = {}
    required: list[str] = []
    one_of_required: list[list[str]] = []
    for item in split_top(cell):
        optional = "(optional)" in item
        item = item.replace("(optional)", "").strip()
        head, _, rest = item.partition("(")
        paren = rest.rsplit(")", 1)[0].strip() if rest else None
        names = re.findall(r"`([a-z_][a-z0-9_]*)(\[\])?`", head)
        if not names:
            continue
        for name, arr in names:
            props[name] = field_schema(name, bool(arr), paren)
        if optional:
            continue
        if len(names) == 1:
            required.append(names[0][0])
        else:   # "`a` or `b`": one of them
            one_of_required.append([n for n, _ in names])
    return props, required, one_of_required


def expand_types(cell: str) -> list[str]:
    out: list[str] = []
    for token in re.findall(r"`(rai\.[a-z0-9_.]+|\.[a-z0-9_]+)`", cell):
        if token.startswith("."):
            domain = out[-1].rsplit(".", 1)[0]
            out.append(domain + token)
        else:
            out.append(token)
    return out


def norm_class(cell: str) -> str:
    c = cell.strip().lower().replace("inference sample", "inference_sample")
    for name in CLASSES:
        if c.startswith(name):
            return name
    raise ValueError(f"unknown evidence class {cell!r}")


def parse(md: str) -> dict[str, dict]:
    types: dict[str, dict] = {}
    part = sub = ""
    sub_part = ""

    def add(t: str, *, stage: str, cls: str, status: str, fields: str | None, where: str, note: str = "") -> None:
        prio = PRIORITY[where.split(".")[0]]
        entry = {"stage": stage, "evidenceclass": cls, "status": status, "fields": fields, "where": where,
                 "prio": prio, "class_note": note}
        old = types.get(t)
        if old is None:
            types[t] = entry
            return
        if prio > old["prio"]:
            entry["status"] = "E" if "E" in (old["status"], status) else "N"
            if entry["fields"] is None or entry["fields"].strip() == "as today":
                entry["fields"] = old["fields"] if old["fields"] and old["fields"] != "as today" else entry["fields"]
            types[t] = entry
        else:
            if "E" == status:
                old["status"] = "E"
            if old["fields"] is None and fields:
                old["fields"] = fields

    for line in md.splitlines():
        if line.startswith("## "):
            part = line[3:].split(".")[0].strip()
            sub_part, sub = part, ""
            continue
        if line.startswith("### "):
            sub_part = line[4:].split(" ")[0].strip()
            continue
        m = re.fullmatch(r"\*\*(.+?)\*\*", line.strip())
        if m:
            sub = m.group(1)
            continue
        if part == "4" and line.startswith("Types the server emits today without an audit action"):
            for t in expand_types(line):   # kept as they are, outside the audit table
                add(t, stage="governance", cls="governance", status="E", fields=None, where="4")
            continue
        if not line.startswith("|") or set(line.replace("|", "").strip()) <= {"-", " "}:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if part == "3" and sub_part == "3.1":
            for t in expand_types(cells[0]):
                add(t, stage="handover", cls="governance", status="N", fields=SECTION_COMMON, where="3.1")
        elif part == "3" and sub_part == "3.2":
            for t in expand_types(cells[0]):
                add(t, stage="handover", cls="governance", status="N", fields=cells[1], where="3.2")
        elif part == "3" and sub_part == "3.3":
            for t in expand_types(cells[0]):
                add(t, stage="handover", cls="governance", status=cells[1], fields=cells[3], where="3.3")
        elif part == "4":
            if len(cells) == 4:
                for t in expand_types(cells[1]):
                    cls = norm_class(cells[3])
                    add(t, stage="security" if cls == "security" else "governance", cls=cls, status=cells[2],
                        fields=None, where="4")
        elif part == "5":
            for t in expand_types(cells[0]):
                cls = norm_class(cells[3])
                add(t, stage="security" if cls == "security" else "governance", cls=cls, status="N",
                    fields=cells[2], where="5")
        elif part == "6":
            ts = expand_types(cells[0])
            if not ts:
                continue
            if sub.startswith("recorder"):
                status, fields, cls_cell = cells[1], cells[2], cells[3]
            elif sub in ("Added for coverage", "Added for the SDK"):
                status, fields, cls_cell = "N", cells[3], cells[4]
            else:
                status, fields, cls_cell = cells[1], cells[3], cells[4]
            status = "E" if status.startswith("E") else "N"
            for t in ts:
                if sub == "":
                    stage = "usecase"
                elif sub == "change and retirement":
                    stage = "change" if t.startswith("rai.change.") else "retirement"
                elif sub.startswith("recorder"):
                    stage = "platform" if status == "N" else "governance"
                elif sub in ("Added for coverage", "Added for the SDK"):
                    stage = cells[1]
                else:
                    stage = sub
                note = cls_cell if "(" in cls_cell else ""
                add(t, stage=stage, cls=norm_class(cls_cell), status=status, fields=fields, where="6", note=note)
    return types


def build(md: str) -> dict[str, str]:
    """Return {relative path: file text} for every generated file."""
    types = parse(md)
    files: dict[str, str] = {}
    catalog = {"version": SCHEMA_VERSION, "source": "docs/plan/events.md", "types": {}}
    for t in sorted(types):
        e = types[t]
        server = SERVER / f"{t}.schema.json"
        if e["status"] == "E":
            if not server.is_file():
                raise SystemExit(f"{t} is marked E but tools/server_schemas has no schema for it")
            body = json.loads(server.read_text())
            for key in ("$schema", "$id", "title"):
                body.pop(key, None)
            origin = "lightweight-RAI-server docs/events (as the server emits it today)"
        else:
            props, required, alternatives = data_schema(e["fields"] or "")
            body = {"type": "object"}
            if required:
                body["required"] = required
            if props:
                body["properties"] = props
            if alternatives:
                alt = [{"anyOf": [{"required": [n]} for n in names]} for names in alternatives]
                body["allOf"] = alt
            body["additionalProperties"] = True
            origin = f"docs/plan/events.md part {e['where']}"
            if e["fields"] is None:
                body["x-note"] = "Fields follow the server's audit record; typed when the outbox moves to rai-events"
        schema = {"$schema": "https://json-schema.org/draft/2020-12/schema",
                  "$id": f"rai:schema:{t}:{SCHEMA_VERSION}", "title": f"{t} data",
                  **body, "x-stage": e["stage"], "x-evidenceclass": e["evidenceclass"], "x-status": e["status"],
                  "x-origin": origin}
        if e["class_note"]:
            schema["x-evidenceclass-note"] = e["class_note"]
        files[f"types/{t}.schema.json"] = json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
        catalog["types"][t] = {"version": SCHEMA_VERSION, "stage": e["stage"], "evidenceclass": e["evidenceclass"],
                               "status": e["status"]}
    files["catalog.json"] = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed files instead of writing")
    args = ap.parse_args(argv)
    files = build(EVENTS_MD.read_text(encoding="utf-8"))
    existing = {str(p.relative_to(OUT)): p.read_text(encoding="utf-8")
                for p in sorted((OUT / "types").glob("*.schema.json"))}
    if (OUT / "catalog.json").is_file():
        existing["catalog.json"] = (OUT / "catalog.json").read_text(encoding="utf-8")
    if args.check:
        bad = sorted(set(files) ^ set(existing)) + sorted(k for k in files if k in existing and files[k] != existing[k])
        for k in bad[:20]:
            print(f"out of date: {k}", file=sys.stderr)
            if k in files and k in existing:
                sys.stderr.writelines(difflib.unified_diff(existing[k].splitlines(True), files[k].splitlines(True),
                                                           "committed", "generated", n=1))
        if bad:
            print(f"{len(bad)} schema files differ from events.md; run python tools/gen_schemas.py", file=sys.stderr)
            return 1
        print(f"{len(files) - 1} type schemas match events.md")
        return 0
    for stale in set(existing) - set(files):
        (OUT / stale).unlink()
    for rel, text in files.items():
        path = OUT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(f"wrote {len(files) - 1} type schemas and catalog.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
