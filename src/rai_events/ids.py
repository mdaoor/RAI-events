"""Event ids (UUID v7, RFC 9562), canonical JSON (RFC 8785) and hashes."""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import uuid
from typing import Any

__all__ = ["uuid7", "uuid7_time", "canonical_json", "sha256_hex", "derived_id"]

_lock = threading.Lock()
_last = [0, 0]  # last millisecond, counter


def uuid7(ms: int | None = None) -> str:
    """A time-ordered UUID v7. Ids made in the same process sort in creation order, even within one millisecond."""
    with _lock:
        now = int(time.time() * 1000) if ms is None else ms
        if now <= _last[0]:
            now = _last[0]
            _last[1] += 1
            if _last[1] > 0xFFF:          # 4096 ids in one millisecond: move to the next one
                now += 1
                _last[1] = 0
        else:
            _last[1] = int.from_bytes(os.urandom(2), "big") & 0x3FF   # random start, room to count up
        _last[0] = now
        counter = _last[1]
    rand = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (now & ((1 << 48) - 1)) << 80 | 0x7 << 76 | counter << 64 | 0b10 << 62 | rand
    return str(uuid.UUID(int=value))


def uuid7_time(value: str) -> int:
    """The Unix time in milliseconds stored in a UUID v7."""
    u = uuid.UUID(value)
    if u.version != 7:
        raise ValueError(f"{value} is not a UUID v7")
    return u.int >> 80


def derived_id(*parts: str) -> str:
    """A stable id from its parts (UUID v8 layout over sha256), for events that must not be counted twice."""
    digest = bytearray(hashlib.sha256("\x1f".join(parts).encode()).digest()[:16])
    digest[6] = (digest[6] & 0x0F) | 0x80
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def _number(n: float | int) -> str:
    if isinstance(n, bool):
        raise TypeError("booleans are not numbers")
    if isinstance(n, int):
        if abs(n) > 2**53:
            raise ValueError(f"integer {n} is outside the range JSON numbers keep exactly")
        return str(n)
    if math.isnan(n) or math.isinf(n):
        raise ValueError("NaN and Infinity are not JSON")
    if n.is_integer() and abs(n) <= 2**53:
        return str(int(n))
    # ECMAScript Number.prototype.toString, as RFC 8785 requires
    r = repr(n)
    mantissa, _, exp = r.partition("e")
    if not exp:
        return r
    e = int(exp)
    digits = mantissa.replace("-", "").replace(".", "")
    sign = "-" if n < 0 else ""
    point = len(mantissa.replace("-", "").split(".")[0]) + e
    if -6 < point <= 21:
        if point <= 0:
            return f"{sign}0.{'0' * -point}{digits}"
        if point >= len(digits):
            return f"{sign}{digits}{'0' * (point - len(digits))}"
        return f"{sign}{digits[:point]}.{digits[point:]}"
    lead = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
    return f"{sign}{lead}e{'+' if point - 1 > 0 else '-'}{abs(point - 1)}"


def _canon(v: Any, out: list[str]) -> None:
    if v is None or isinstance(v, bool):
        out.append(json.dumps(v))
    elif isinstance(v, (int, float)):
        out.append(_number(v))
    elif isinstance(v, str):
        out.append(json.dumps(v, ensure_ascii=False))
    elif isinstance(v, (list, tuple)):
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            _canon(x, out)
        out.append("]")
    elif isinstance(v, dict):
        out.append("{")
        # RFC 8785 sorts member names by their UTF-16 code units
        keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
        for i, k in enumerate(keys):
            if not isinstance(k, str):
                raise TypeError("object member names must be strings")
            if i:
                out.append(",")
            out.append(json.dumps(k, ensure_ascii=False))
            out.append(":")
            _canon(v[k], out)
        out.append("}")
    else:
        raise TypeError(f"{type(v).__name__} is not JSON")


def canonical_json(value: Any) -> str:
    """RFC 8785 (JSON Canonicalization Scheme) text of a JSON value."""
    out: list[str] = []
    _canon(value, out)
    return "".join(out)


def sha256_hex(value: Any) -> str:
    """sha256 of the canonical JSON of a value, or of bytes or text as given."""
    if isinstance(value, bytes):
        data = value
    elif isinstance(value, str):
        data = value.encode()
    else:
        data = canonical_json(value).encode()
    return hashlib.sha256(data).hexdigest()
