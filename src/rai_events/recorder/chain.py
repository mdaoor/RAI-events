"""Reading chains and anchors back from the bucket: shared by the recorder, the anchor builder and verify."""
from __future__ import annotations

import hashlib
import json
from typing import Iterator

from ..ids import canonical_json
from . import layout
from .store import ObjectStore

__all__ = ["encode", "decode", "chains", "manifest_keys", "head", "load_manifest", "anchor_dates", "load_anchor",
           "latest_anchor"]


def encode(doc: dict) -> tuple[bytes, str]:
    """Canonical JSON bytes of a manifest, digest or anchor, and their sha256."""
    data = canonical_json(doc).encode("utf-8")
    return data, hashlib.sha256(data).hexdigest()


def decode(data: bytes) -> tuple[dict, str]:
    return json.loads(data), hashlib.sha256(data).hexdigest()


def chains(store: ObjectStore) -> list[str]:
    prefix = layout.chain_prefix()
    return [p[len(prefix):-1] for p in store.list_dirs(prefix)]


def _seq(key: str) -> int:
    return int(key.rsplit("/", 1)[1].split(".", 1)[0])


def manifest_keys(store: ObjectStore, chain: str, after_seq: int | None = None) -> Iterator[tuple[int, str]]:
    start = layout.manifest_key(chain, after_seq) if after_seq is not None and after_seq >= 0 else None
    for key in store.list(layout.chain_prefix(chain), start_after=start):
        if key.endswith(".manifest.json"):
            yield _seq(key), key


def load_manifest(store: ObjectStore, chain: str, seq: int) -> tuple[dict, str]:
    return decode(store.get(layout.manifest_key(chain, seq)))


def head(store: ObjectStore, chain: str, after_seq: int | None = None) -> tuple[int, str | None, dict | None]:
    """The last manifest of a chain: (seq, sha256, manifest), or (-1, None, None) for a new chain."""
    last = None
    for seq, _key in manifest_keys(store, chain, after_seq):
        last = seq
    if last is None:
        if after_seq is not None and after_seq >= 0:
            manifest, sha = load_manifest(store, chain, after_seq)
            return after_seq, sha, manifest
        return -1, None, None
    manifest, sha = load_manifest(store, chain, last)
    return last, sha, manifest


def anchor_dates(store: ObjectStore) -> list[str]:
    prefix = f"{layout.PREFIX}/anchors/"
    return [p[len(prefix) + len("date="):-1] for p in store.list_dirs(prefix)]


def load_anchor(store: ObjectStore, date: str) -> tuple[dict, str]:
    return decode(store.get(layout.anchor_key(date)))


def latest_anchor(store: ObjectStore, before: str | None = None) -> tuple[str, dict, str] | None:
    """The newest anchor, or the newest strictly before a date (YYYY-MM-DD)."""
    dates = [d for d in anchor_dates(store) if before is None or d < before]
    if not dates:
        return None
    anchor, sha = load_anchor(store, dates[-1])
    return dates[-1], anchor, sha
