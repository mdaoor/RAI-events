"""Where a control's expected and observed values come from (governance-model.md 4.3).

A source is written as a string or, for windows, as a small mapping:

    handover:evaluation.fairness[*].threshold                 a handover input; [*] takes every row of a table
    event:rai.evaluation.completed.data.fairness[*].value     a field of the latest event of that type
    control:CTRL-AUC-MIN                                      the latest rai.control.observed value for that control
    tolerance:fairness                                        the risk tolerance for a category, per tier
    policy:POL-0007.max_latency_ms                            a parameter of an approved policy
    0.8, "approved", true                                     a constant

    {aggregate: max, of: "event:rai.inference.window_summary.data.latency_p95_ms", over: P30D}
    {exists: "event:rai.killswitch.tested", within: P180D, where: "data.passed == true"}
    {count: "event:rai.incident.opened", over: P90D}

The string forms "max over 30d of event:..." and "exists event:... within 180d" mean the same as the mappings.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import expr

__all__ = ["Source", "parse_source", "parse_duration", "SourceError", "number", "norm", "path_get"]

AGGREGATES = ("max", "min", "avg", "sum", "count", "latest")
_TYPE = re.compile(r"^(rai\.[a-z0-9_]+(?:\.[a-z0-9_]+)+?)\.(data(?:\..*|\[.*)?)$")
_DUR = re.compile(r"^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")
_SHORT = re.compile(r"^(\d+)\s*([smhdwy])$")
_WINDOW = re.compile(r"^(max|min|avg|sum|count)\s+over\s+(\S+)\s+of\s+(\S+)$")
_EXISTS = re.compile(r"^exists\s+(\S+)(?:\s+within\s+(\S+))?$")
_NUM = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


class SourceError(ValueError):
    pass


def parse_duration(text: str | None) -> _dt.timedelta | None:
    """ISO 8601 durations (P90D, PT1H, P6M, P1Y) or short ones (30d, 12h). Months count as 30 days, years as 365."""
    if text in (None, ""):
        return None
    s = str(text).strip()
    m = _SHORT.match(s.lower())
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return _dt.timedelta(seconds=n * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}[unit])
    m = _DUR.match(s.upper())
    if not m or s.upper() in ("P", "PT"):
        raise SourceError(f"not a duration: {text!r} (use P90D, PT1H, P6M or 30d)")
    y, mo, w, d, h, mi, sec = (int(g) if g else 0 for g in m.groups())
    return _dt.timedelta(days=365 * y + 30 * mo + 7 * w + d, hours=h, minutes=mi, seconds=sec)


def _split(path: str) -> list[str | int]:
    """'evaluation.fairness[*].threshold' -> ['evaluation', 'fairness', '*', 'threshold']."""
    parts: list[str | int] = []
    for chunk in path.split("."):
        if not chunk:
            raise SourceError(f"empty part in path {path!r}")
        name, *subs = chunk.split("[")
        if name:
            parts.append(name)
        for sub in subs:
            if not sub.endswith("]"):
                raise SourceError(f"unclosed [ in path {path!r}")
            inner = sub[:-1]
            parts.append("*" if inner == "*" else int(inner) if inner.lstrip("-").isdigit() else inner)
    return parts


def path_get(value: Any, parts: list) -> list[tuple[Any, Any]]:
    """Every (row, value) the path reaches. `row` is the table row a [*] went through (None without one), so values
    can be paired with the other columns of their row."""
    out: list[tuple[Any, Any]] = [(None, value)]
    for p in parts:
        nxt: list[tuple[Any, Any]] = []
        for row, cur in out:
            if p == "*":
                if isinstance(cur, list):
                    nxt.extend((item, item) for item in cur)
            elif isinstance(cur, Mapping):
                if p in cur:
                    nxt.append((row, cur[p]))
            elif isinstance(cur, list) and isinstance(p, int) and -len(cur) <= p < len(cur):
                nxt.append((row, cur[p]))
        out = nxt
    return [(r, v) for r, v in out if v is not None]


def number(value: Any) -> Any:
    """A number from a value that a person typed: '0.10', '<= 0.1', '10%', 'max gap 0.05'. Booleans and numbers
    stay as they are; text without a number stays text."""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = _NUM.search(value.replace(",", ""))
    if not m:
        return value.strip()
    n = float(m.group(0))
    if value[m.end():].lstrip().startswith("%"):
        n = n / 100.0
    return int(n) if n.is_integer() and "." not in m.group(0) and "%" not in value else n


def norm(label: Any) -> str:
    """Labels compare without case, spaces or punctuation: "Demographic parity difference" matches
    "demographic-parity-difference" and "demographic_parity_difference"."""
    return re.sub(r"[^a-z0-9]+", "_", str(label or "").strip().lower()).strip("_")


@dataclass
class Source:
    kind: str                         # handover | event | control | tolerance | policy | const
    raw: Any
    ref: str = ""                     # the event type, control id, policy id or category
    path: list = field(default_factory=list)
    aggregate: str = "latest"         # latest | max | min | avg | sum | count | exists
    window: _dt.timedelta | None = None
    where: str | None = None
    value: Any = None                 # constants

    @property
    def event_type(self) -> str | None:
        return self.ref if self.kind in ("event", "control") else None

    def describe(self) -> str:
        if self.kind == "const":
            return repr(self.value)
        if isinstance(self.raw, str):
            return self.raw
        if not isinstance(self.raw, Mapping):
            return repr(self.raw)
        inner = next((self.raw[k] for k in ("of", "exists", "count", "source") if isinstance(self.raw.get(k), str)), "")
        text = f"{self.aggregate} {inner}" if self.aggregate != "latest" else str(inner)
        if self.window is not None:
            text += f" {'within' if self.aggregate == 'exists' else 'over'} {_days(self.window)}"
        if self.where:
            text += f" where {self.where}"
        return text


def _days(delta: _dt.timedelta) -> str:
    secs = int(delta.total_seconds())
    if secs % 86400 == 0:
        return f"{secs // 86400}d"
    if secs % 3600 == 0:
        return f"{secs // 3600}h"
    return f"{secs}s"


def _string(spec: str, *, allow_window: bool = True) -> Source:
    s = spec.strip()
    if allow_window:
        m = _WINDOW.match(s)
        if m:
            src = _string(m.group(3), allow_window=False)
            src.aggregate, src.window, src.raw = m.group(1), parse_duration(m.group(2)), spec
            return src
        m = _EXISTS.match(s)
        if m:
            src = _string(m.group(1), allow_window=False)
            src.aggregate, src.window, src.raw = "exists", parse_duration(m.group(2)), spec
            return src
    head, sep, rest = s.partition(":")
    if not sep or head not in ("handover", "event", "control", "tolerance", "policy"):
        raise SourceError(f"unknown source {spec!r}; use handover:, event:, control:, tolerance:, policy: or a constant")
    if head == "handover":
        return Source("handover", spec, path=_split(rest))
    if head == "event":
        m = _TYPE.match(rest)
        if m:
            return Source("event", spec, ref=m.group(1), path=_split(m.group(2))[1:])
        if re.fullmatch(r"rai\.[a-z0-9_]+(\.[a-z0-9_]+)+", rest):
            return Source("event", spec, ref=rest, path=[])
        raise SourceError(f"{spec!r}: write event:<type> or event:<type>.data.<field>")
    if head == "control":
        cid, _, field_ = rest.partition(".")
        return Source("control", spec, ref="rai.control.observed", value=cid,
                      path=_split(field_) if field_ else ["value"])
    if head == "tolerance":
        return Source("tolerance", spec, ref=rest)
    pid, _, param = rest.partition(".")
    if not param:
        raise SourceError(f"{spec!r}: write policy:<id>.<parameter>")
    return Source("policy", spec, ref=pid, path=_split(param))


def parse_source(spec: Any) -> Source:
    if isinstance(spec, Mapping):
        keys = set(spec)
        if "exists" in keys:
            src = _string(str(spec["exists"]), allow_window=False)
            src.aggregate = "exists"
            src.window = parse_duration(spec.get("within") or spec.get("over"))
        elif "count" in keys:
            src = _string(str(spec["count"]), allow_window=False)
            src.aggregate = "count"
            src.window = parse_duration(spec.get("over") or spec.get("within"))
        elif "aggregate" in keys:
            agg = str(spec["aggregate"])
            if agg not in AGGREGATES:
                raise SourceError(f"aggregate must be one of {', '.join(AGGREGATES)}")
            src = _string(str(spec.get("of", "")), allow_window=False)
            src.aggregate = agg
            src.window = parse_duration(spec.get("over") or spec.get("within"))
        else:
            raise SourceError(f"a source mapping needs exists, count or aggregate: {dict(spec)}")
        if src.aggregate != "latest" and src.kind not in ("event", "control"):
            raise SourceError("windows and aggregates only apply to event: and control: sources")
        if spec.get("where"):
            expr.compile_expr(str(spec["where"]))
            src.where = str(spec["where"])
        src.raw = dict(spec)
        return src
    if isinstance(spec, str):
        if spec.strip().split(":", 1)[0] in ("handover", "event", "control", "tolerance", "policy") or \
                _WINDOW.match(spec.strip()) or _EXISTS.match(spec.strip()):
            return _string(spec)
        return Source("const", spec, value=spec)
    if spec is None or isinstance(spec, (bool, int, float)):
        return Source("const", spec, value=spec)
    raise SourceError(f"not a source: {spec!r}")
