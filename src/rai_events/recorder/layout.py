"""Where the recorder puts things in the evidence bucket, how long they are kept, and how segments are packed.

    v1/events/date=D/hour=H/chain=C/<seq>-<sha16>.ndjson.zst   a segment: events, one canonical JSON per line
    v1/chains/C/<seq>.manifest.json                             the manifest that commits that segment to chain C
    v1/systems/<system>/date=D/digest.json                      one system's events that day
    v1/anchors/date=D/anchor.json                               the day's chain heads and Merkle root
    v1/schemas/<type>/<version>.schema.json                     every schema version ever recorded, stored once

A chain is `<stage>.<evidenceclass>.<shard>`: one stage, one evidence class (so one retention), one shard (a Kafka
partition such as p3, or the recorder instance for other backends). Dates and hours are the UTC recording time.
"""
from __future__ import annotations

import datetime as _dt
import gzip
from urllib.parse import quote

__all__ = ["PREFIX", "RETENTION", "Codec", "codec", "chain_id", "parse_chain", "segment_key", "manifest_key",
           "chain_prefix", "digest_key", "anchor_key", "schema_key", "retain_until", "utc", "day"]

PREFIX = "v1"
CHAIN_SAFE = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")

# Evidence class -> (Object Lock mode, days kept). architecture.md section 8; override with Recorder(retention=...).
RETENTION: dict[str, tuple[str, int]] = {
    "governance": ("COMPLIANCE", 3653),       # 10 years: AI Act Art. 18
    "security": ("COMPLIANCE", 1096),         # 3 years
    "operational": ("GOVERNANCE", 366),       # 12 months: at least 6 for logs, Art. 19(1) and 26(6)
    "inference_sample": ("GOVERNANCE", 183),  # 6 months, kept short for data minimisation
}


class Codec:
    def __init__(self, name: str, ext: str, compress, decompress) -> None:
        self.name, self.ext, self.compress, self.decompress = name, ext, compress, decompress


def _zstd() -> Codec | None:
    try:
        import zstandard
    except ImportError:
        return None
    return Codec("zstd", ".zst", lambda b: zstandard.ZstdCompressor(level=6).compress(b),
                 lambda b: zstandard.ZstdDecompressor().decompress(b, max_output_size=1 << 31))


_GZIP = Codec("gzip", ".gz", lambda b: gzip.compress(b, 6, mtime=0), gzip.decompress)
_NONE = Codec("none", "", lambda b: b, lambda b: b)


def codec(name: str | None = None) -> Codec:
    """zstd when the `zstandard` package is installed (extra `rai-events[recorder]`), else gzip."""
    if name in (None, "", "zstd"):
        found = _zstd()
        if found:
            return found
        if name == "zstd":
            raise RuntimeError('the zstd codec needs: pip install "rai-events[recorder]"')
        return _GZIP
    if name == "gzip":
        return _GZIP
    if name == "none":
        return _NONE
    raise ValueError(f"unknown codec {name!r}")


def _safe(part: str) -> str:
    return "".join(c if c in CHAIN_SAFE else "_" for c in part)


def chain_id(stage: str, evidenceclass: str, shard: str) -> str:
    return f"{_safe(stage)}.{_safe(evidenceclass)}.{_safe(shard)}"


def parse_chain(chain: str) -> tuple[str, str, str]:
    stage, evidenceclass, shard = chain.split(".", 2)
    return stage, evidenceclass, shard


def utc(ts: float) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc)


def day(ts: float) -> str:
    return utc(ts).strftime("%Y-%m-%d")


def segment_key(date: str, hour: int, chain: str, seq: int, sha256: str, ext: str) -> str:
    return f"{PREFIX}/events/date={date}/hour={hour:02d}/chain={chain}/{seq:012d}-{sha256[:16]}.ndjson{ext}"


def chain_prefix(chain: str | None = None) -> str:
    return f"{PREFIX}/chains/" + (f"{chain}/" if chain else "")


def manifest_key(chain: str, seq: int) -> str:
    return f"{chain_prefix(chain)}{seq:012d}.manifest.json"


def digest_key(system: str, date: str) -> str:
    return f"{PREFIX}/systems/{quote(system, safe='-._~:@')}/date={date}/digest.json"


def anchor_key(date: str) -> str:
    return f"{PREFIX}/anchors/date={date}/anchor.json"


def schema_key(event_type: str, version: str) -> str:
    return f"{PREFIX}/schemas/{quote(event_type, safe='-._')}/{quote(version, safe='-._')}.schema.json"


def retain_until(evidenceclass: str, ts: float, table: dict[str, tuple[str, int]] | None = None
                 ) -> tuple[str, _dt.datetime]:
    """Lock mode and the date until which an object of this evidence class stays locked."""
    mode, days = (table or RETENTION).get(evidenceclass, RETENTION["governance"])
    return mode, (utc(ts) + _dt.timedelta(days=days)).replace(microsecond=0)
