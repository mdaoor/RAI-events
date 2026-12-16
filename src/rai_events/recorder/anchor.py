"""Daily anchors and per-system digests.

The anchor of day D lists the head of every chain at the end of D, every manifest committed on D, and their Merkle
root, and points to the anchor of the day before. It is written to the bucket and registered as a row in the RAI
server's hash-chained audit log, so removing or rewriting a day of evidence breaks both. The digest of a system for
day D lists that system's events of the day (id, type, sha256, chain, seq, line), so an auditor can pull one system's
evidence without scanning every segment.

Anchors and digests hold no timestamps of their own: two recorders that build the same day write the same bytes.
"""
from __future__ import annotations

import datetime as _dt
import time
from typing import Iterator

from . import chain as chains
from . import layout, merkle
from .store import ObjectStore

__all__ = ["build_anchor", "anchor_pending", "days"]


def days(first: str, last: str) -> Iterator[str]:
    """Every date from first to last, both included (YYYY-MM-DD)."""
    d = _dt.date.fromisoformat(first)
    end = _dt.date.fromisoformat(last)
    while d <= end:
        yield d.isoformat()
        d += _dt.timedelta(days=1)


def build_anchor(store: ObjectStore, date: str, *, retention: dict | None = None,
                 now: float | None = None) -> dict:
    """Write the digests and the anchor of one day (once; a second build finds the same bytes).
    Returns {kind, date, anchor_key, sha256, anchor, written}."""
    key = layout.anchor_key(date)
    if store.head(key) is not None:
        anchor, sha = chains.decode(store.get(key))
        return {"kind": "anchor", "date": date, "anchor_key": key, "sha256": sha, "anchor": anchor,
                "written": False}
    prev = chains.latest_anchor(store, before=date)
    prev_heads: dict[str, dict] = dict(prev[1]["heads"]) if prev else {}
    heads = dict(prev_heads)
    committed: list[dict] = []
    by_system: dict[str, list[dict]] = {}
    for chain in chains.chains(store):
        after = prev_heads.get(chain, {}).get("seq")
        for seq, _key in chains.manifest_keys(store, chain, after):
            manifest, sha = chains.load_manifest(store, chain, seq)
            if manifest["date"] > date:
                break
            committed.append({"chain": chain, "seq": seq, "sha256": sha, "date": manifest["date"],
                              "count": manifest["segment"]["count"], "merkle_root": manifest["merkle_root"]})
            heads[chain] = {"seq": seq, "manifest_sha256": sha}
            for entry in manifest["events"]:
                if entry.get("systemid"):
                    by_system.setdefault(entry["systemid"], []).append(
                        {"id": entry["id"], "source": entry["source"], "type": entry["type"],
                         "sha256": entry["sha256"], "chain": chain, "seq": seq, "line": entry["line"],
                         "segment": manifest["segment"]["key"]})
    committed.sort(key=lambda m: (m["chain"], m["seq"]))
    ts = time.time() if now is None else now
    mode, until = layout.retain_until("governance", ts, retention)
    digests: dict[str, str] = {}
    for system in sorted(by_system):
        events = by_system[system]
        digest = {"digest_version": 1, "system": system, "date": date, "count": len(events),
                  "merkle_root": merkle.root([e["sha256"] for e in events]), "events": events}
        data, sha = chains.encode(digest)
        store.put(layout.digest_key(system, date), data, content_type="application/json", lock_mode=mode,
                  retain_until=until)
        digests[system] = sha
    anchor = {"anchor_version": 1, "date": date, "prev": prev[2] if prev else None,
              "prev_date": prev[0] if prev else None, "heads": heads, "manifests": committed,
              "merkle_root": merkle.root([m["sha256"] for m in committed]),
              "events": sum(m["count"] for m in committed), "digests": digests}
    data, sha = chains.encode(anchor)
    written = store.put(key, data, content_type="application/json", lock_mode=mode, retain_until=until)
    return {"kind": "anchor", "date": date, "anchor_key": key, "sha256": sha, "anchor": anchor, "written": written}


def _first_date(store: ObjectStore) -> str | None:
    first = None
    for chain in chains.chains(store):
        for seq, _key in chains.manifest_keys(store, chain):
            manifest, _ = chains.load_manifest(store, chain, seq)
            if first is None or manifest["date"] < first:
                first = manifest["date"]
            break
    return first


def anchor_pending(store: ObjectStore, today: str, *, retention: dict | None = None, max_days: int = 31
                   ) -> list[dict]:
    """Build the anchor of every day before `today` that has none yet, oldest first (at most max_days per call),
    and return the new ones."""
    last = chains.latest_anchor(store)
    if last:
        start = (_dt.date.fromisoformat(last[0]) + _dt.timedelta(days=1)).isoformat()
    else:
        start = _first_date(store)
        if start is None:
            return []
    end = (_dt.date.fromisoformat(today) - _dt.timedelta(days=1)).isoformat()
    made = []
    for n, date in enumerate(days(start, end) if start <= end else []):
        if n >= max_days:
            break
        record = build_anchor(store, date, retention=retention)
        if record["written"]:
            made.append(record)
    return made
