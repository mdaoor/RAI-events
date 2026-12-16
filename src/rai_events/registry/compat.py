"""Schema compatibility for the registry (architecture.md 9), over the JSON Schema subset in `validate.py`.

`backward` (the default): a consumer using the new schema reads every event written under the old one. So the new
schema may only accept more: it may add optional properties, widen types, add enum values, relax limits.
`forward`: a consumer still on the old schema reads events written under the new one (the new schema may only accept
less). `full`: both. `none`: no check.

The check is conservative: what it cannot prove safe (a changed `$ref`, a new `anyOf` branch set) counts as breaking.
A breaking change is only allowed as a new major version.

One deliberate relaxation, as in most schema registries: adding an optional property to an open object counts as
compatible, though an old event could in theory carry that name with another type. Producers send only properties
their schema names, so in practice it cannot.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

MODES = ("backward", "forward", "full", "none")
_LOWER = ("minimum", "exclusiveMinimum", "minLength", "minItems")      # raising one of these accepts less
_UPPER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems")      # lowering one of these accepts less
_EXACT = ("pattern", "format", "const", "multipleOf", "uniqueItems", "$ref")


@dataclass(frozen=True)
class Change:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '/'}: {self.message}"


def _types(s: Mapping[str, Any]) -> set[str] | None:
    t = s.get("type")
    if t is None:
        return None
    out = {t} if isinstance(t, str) else set(t)
    if "number" in out:
        out.add("integer")
    return out


def narrower(old: Any, new: Any, path: str = "") -> list[Change]:
    """Every place where `new` accepts less than `old` (an instance valid under old may fail under new)."""
    if old is True or old == {}:
        old = {}
    if new is True or new == {}:
        return []
    if new is False:
        return [] if old is False else [Change(path, "now rejects everything")]
    if old is False:
        return []
    if not isinstance(old, Mapping) or not isinstance(new, Mapping):
        return [] if old == new else [Change(path, "changed in a way that cannot be compared")]
    out: list[Change] = []
    ot, nt = _types(old), _types(new)
    if nt is not None and (ot is None or not ot <= nt):
        lost = sorted((ot or {"any"}) - nt)
        out.append(Change(path, f"type narrowed (no longer accepts {', '.join(lost)})"))
    if "enum" in new:
        if "enum" not in old:
            out.append(Change(path, "now limited to a list of values"))
        else:
            gone = [v for v in old["enum"] if v not in new["enum"]]
            if gone:
                out.append(Change(path, f"enum values removed: {', '.join(map(str, gone))}"))
    for k in _LOWER:
        if k in new and (k not in old or new[k] > old[k]):
            out.append(Change(path, f"{k} raised to {new[k]}"))
    for k in _UPPER:
        if k in new and (k not in old or new[k] < old[k]):
            out.append(Change(path, f"{k} lowered to {new[k]}"))
    for k in _EXACT:
        if k in new and old.get(k) != new[k]:
            out.append(Change(path, f"{k} added or changed"))
    added = sorted(set(new.get("required") or []) - set(old.get("required") or []))
    if added:
        out.append(Change(path, f"new required properties: {', '.join(added)}"))
    oprops, nprops = old.get("properties") or {}, new.get("properties") or {}
    nadd = new.get("additionalProperties", True)
    oadd = old.get("additionalProperties", True)
    for name, osub in oprops.items():
        if name in nprops:
            out += narrower(osub, nprops[name], f"{path}/{name}")
        elif nadd is False:
            out.append(Change(f"{path}/{name}", "property removed and additional properties are not allowed"))
        elif nadd is not True:
            out += narrower(osub, nadd, f"{path}/{name}")
    if oadd is not False and "additionalProperties" in new and nadd is not True:
        out += [Change(path, "additional properties now restricted")] if nadd is False else narrower(oadd, nadd, path + "/*")
    if "items" in new:
        out += narrower(old.get("items", {}), new["items"], path + "/items")
    for k in ("anyOf", "oneOf", "allOf", "not", "prefixItems", "patternProperties"):
        if k in new and old.get(k) != new[k]:
            out.append(Change(path, f"{k} added or changed"))
    return out


def check(old: Any, new: Any, mode: str = "backward") -> list[Change]:
    """The breaking changes from `old` to `new` under `mode` (empty: compatible)."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if mode == "none":
        return []
    out: list[Change] = []
    if mode in ("backward", "full"):
        out += narrower(old, new)
    if mode in ("forward", "full"):
        out += [Change(c.path, "forward: old consumers would reject: " + c.message) for c in narrower(new, old)]
    return out


def bump(version: str, breaking: bool) -> str:
    """The next semver: a new major for a breaking change, else a new minor."""
    major, minor, _ = (int(x) for x in version.split("."))
    return f"{major + 1}.0.0" if breaking else f"{major}.{minor + 1}.0"


__all__ = ["MODES", "Change", "narrower", "check", "bump"]
