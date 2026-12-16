"""A JSON Schema 2020-12 subset validator, standard library only.

Supported keywords: type, enum, const, properties, required, additionalProperties, patternProperties, items,
prefixItems, minItems, maxItems, uniqueItems, minLength, maxLength, pattern, format (date-time, date, uuid, uri),
minimum, maximum, exclusiveMinimum, exclusiveMaximum, multipleOf, anyOf, oneOf, allOf, not, $ref (local "#/..."
pointers and absolute $id references through a store), $defs. Annotations (title, description, x-*) are ignored.

Unsupported keywords raise SchemaError when a schema is compiled, so a schema never silently checks less than it says.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping

__all__ = ["Problem", "SchemaError", "Validator", "SUPPORTED"]

SUPPORTED = {
    "type", "enum", "const", "properties", "required", "additionalProperties", "patternProperties", "items",
    "prefixItems", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength", "pattern", "format", "minimum",
    "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "anyOf", "oneOf", "allOf", "not", "$ref",
    "$defs", "$id", "$schema", "$comment", "title", "description", "default", "examples", "deprecated", "readOnly",
    "writeOnly",
}

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_URI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:\S+$")


class SchemaError(ValueError):
    """The schema itself uses something this validator cannot check."""


@dataclass(frozen=True)
class Problem:
    path: str       # JSON pointer into the instance, "" for the root
    message: str

    def __str__(self) -> str:
        return f"{self.path or '/'}: {self.message}"


def _is_date_time(s: str) -> bool:
    if not _DATE_TIME.match(s):
        return False
    text = s.replace("Z", "+00:00").replace("z", "+00:00").replace("t", "T")
    # Python 3.10's fromisoformat takes only 3 or 6 fraction digits; RFC 3339 allows any number
    text = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), text, count=1)
    try:
        _dt.datetime.fromisoformat(text)
        return True
    except ValueError:
        return False


def _is_date(s: str) -> bool:
    if not _DATE.match(s):
        return False
    try:
        _dt.date.fromisoformat(s)
        return True
    except ValueError:
        return False


FORMATS: dict[str, Callable[[str], bool]] = {
    "date-time": _is_date_time,
    "date": _is_date,
    "uuid": lambda s: bool(_UUID.match(s)),
    "uri": lambda s: bool(_URI.match(s)),
}

_TYPES: dict[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def _ptr(path: str, part: Any) -> str:
    return f"{path}/{str(part).replace('~', '~0').replace('/', '~1')}"


def _equal(a: Any, b: Any) -> bool:
    # JSON equality: booleans are not numbers
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    return a == b


class Validator:
    """Validate instances against one schema. `store` maps absolute $id values to schemas for cross-file $ref."""

    def __init__(self, schema: Mapping[str, Any] | bool, store: Mapping[str, Any] | None = None):
        self.schema = schema
        self.store = dict(store or {})
        self._check_schema(schema)

    # ------------------------------------------------------------------ schema checks
    def _check_schema(self, schema: Any, seen: set[int] | None = None) -> None:
        seen = seen if seen is not None else set()
        if isinstance(schema, bool) or id(schema) in seen:
            return
        if not isinstance(schema, Mapping):
            raise SchemaError(f"a schema must be an object or a boolean, got {type(schema).__name__}")
        seen.add(id(schema))
        for key in schema:
            if key not in SUPPORTED and not key.startswith("x-"):
                raise SchemaError(f"unsupported keyword {key!r}")
        fmt = schema.get("format")
        if fmt is not None and fmt not in FORMATS:
            raise SchemaError(f"unsupported format {fmt!r}")
        for key in ("properties", "patternProperties", "$defs"):
            for sub in (schema.get(key) or {}).values():
                self._check_schema(sub, seen)
        for key in ("additionalProperties", "items", "not"):
            if key in schema:
                self._check_schema(schema[key], seen)
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for sub in schema.get(key) or []:
                self._check_schema(sub, seen)
        if "pattern" in schema:
            re.compile(schema["pattern"])

    # ------------------------------------------------------------------ $ref
    def _resolve(self, ref: str, root: Mapping[str, Any]) -> tuple[Any, Mapping[str, Any]]:
        base, _, fragment = ref.partition("#")
        doc = root
        if base:
            if base not in self.store:
                raise SchemaError(f"unknown $ref target {base!r}")
            doc = self.store[base]
        node: Any = doc
        if fragment:
            for part in fragment.lstrip("/").split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(node, Mapping) or part not in node:
                    raise SchemaError(f"$ref {ref!r} does not resolve")
                node = node[part]
        return node, doc

    # ------------------------------------------------------------------ validation
    def is_valid(self, instance: Any) -> bool:
        return next(self.iter_errors(instance), None) is None

    def errors(self, instance: Any) -> list[Problem]:
        return list(self.iter_errors(instance))

    def iter_errors(self, instance: Any) -> Iterator[Problem]:
        root = self.schema if isinstance(self.schema, Mapping) else {}
        yield from self._v(instance, self.schema, "", root, 0)

    def _v(self, inst: Any, s: Any, path: str, root: Mapping[str, Any], depth: int) -> Iterator[Problem]:
        if depth > 64:
            raise SchemaError("$ref nesting deeper than 64")
        if s is True:
            return
        if s is False:
            yield Problem(path, "no value is allowed here")
            return
        if "$ref" in s:
            target, doc = self._resolve(s["$ref"], root)
            yield from self._v(inst, target, path, doc, depth + 1)

        t = s.get("type")
        if t is not None:
            types = [t] if isinstance(t, str) else list(t)
            if not any(_TYPES[x](inst) for x in types):
                yield Problem(path, f"expected {' or '.join(types)}, got {_json_type(inst)}")
                return
        if "const" in s and not _equal(inst, s["const"]):
            yield Problem(path, f"must be {s['const']!r}")
        if "enum" in s and not any(_equal(inst, e) for e in s["enum"]):
            yield Problem(path, f"{inst!r} is not one of {s['enum']}")

        if isinstance(inst, str):
            if "minLength" in s and len(inst) < s["minLength"]:
                yield Problem(path, f"shorter than {s['minLength']} characters")
            if "maxLength" in s and len(inst) > s["maxLength"]:
                yield Problem(path, f"longer than {s['maxLength']} characters")
            if "pattern" in s and not re.search(s["pattern"], inst):
                yield Problem(path, f"{inst!r} does not match {s['pattern']}")
            if "format" in s and not FORMATS[s["format"]](inst):
                yield Problem(path, f"{inst!r} is not a valid {s['format']}")

        if _TYPES["number"](inst):
            if "minimum" in s and inst < s["minimum"]:
                yield Problem(path, f"{inst} is below the minimum {s['minimum']}")
            if "maximum" in s and inst > s["maximum"]:
                yield Problem(path, f"{inst} is above the maximum {s['maximum']}")
            if "exclusiveMinimum" in s and inst <= s["exclusiveMinimum"]:
                yield Problem(path, f"{inst} must be above {s['exclusiveMinimum']}")
            if "exclusiveMaximum" in s and inst >= s["exclusiveMaximum"]:
                yield Problem(path, f"{inst} must be below {s['exclusiveMaximum']}")
            if "multipleOf" in s and (inst / s["multipleOf"]) % 1:
                yield Problem(path, f"{inst} is not a multiple of {s['multipleOf']}")

        if isinstance(inst, dict):
            props = s.get("properties") or {}
            for name in s.get("required") or []:
                if name not in inst:
                    yield Problem(path, f"missing required {name!r}")
            pattern_props = s.get("patternProperties") or {}
            for key, value in inst.items():
                matched = False
                if key in props:
                    matched = True
                    yield from self._v(value, props[key], _ptr(path, key), root, depth + 1)
                for pat, sub in pattern_props.items():
                    if re.search(pat, key):
                        matched = True
                        yield from self._v(value, sub, _ptr(path, key), root, depth + 1)
                if not matched and "additionalProperties" in s:
                    ap = s["additionalProperties"]
                    if ap is False:
                        yield Problem(_ptr(path, key), "is not allowed here")
                    else:
                        yield from self._v(value, ap, _ptr(path, key), root, depth + 1)

        if isinstance(inst, list):
            if "minItems" in s and len(inst) < s["minItems"]:
                yield Problem(path, f"needs at least {s['minItems']} items")
            if "maxItems" in s and len(inst) > s["maxItems"]:
                yield Problem(path, f"allows at most {s['maxItems']} items")
            if s.get("uniqueItems"):
                for i, a in enumerate(inst):
                    if any(_equal(a, b) for b in inst[:i]):
                        yield Problem(_ptr(path, i), "duplicates an earlier item")
                        break
            prefix = s.get("prefixItems") or []
            for i, item in enumerate(inst):
                if i < len(prefix):
                    yield from self._v(item, prefix[i], _ptr(path, i), root, depth + 1)
                elif "items" in s:
                    yield from self._v(item, s["items"], _ptr(path, i), root, depth + 1)

        for sub in s.get("allOf") or []:
            yield from self._v(inst, sub, path, root, depth + 1)
        if "anyOf" in s:
            if not any(next(self._v(inst, sub, path, root, depth + 1), None) is None for sub in s["anyOf"]):
                yield Problem(path, "matches none of the allowed shapes (anyOf)")
        if "oneOf" in s:
            n = sum(next(self._v(inst, sub, path, root, depth + 1), None) is None for sub in s["oneOf"])
            if n != 1:
                yield Problem(path, f"must match exactly one shape (oneOf), matches {n}")
        if "not" in s and next(self._v(inst, s["not"], path, root, depth + 1), None) is None:
            yield Problem(path, "matches a shape that is not allowed")


def _json_type(v: Any) -> str:
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _TYPES[name](v):
            return name
    return type(v).__name__
