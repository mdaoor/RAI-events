"""`rai-events verify`: prove that the evidence in the bucket is complete and unchanged.

It walks every chain from the anchor before the start date (or from the first manifest) and checks that

- manifests follow each other with no gap, each naming the sha256 of the one before;
- each segment has the bytes, hash, line count, per-event hashes and Merkle root its manifest records, and every
  line is the canonical JSON of its event;
- segments and manifests are under Object Lock with the retention their manifest records;
- every day has an anchor that points to the day before, lists exactly the manifests committed that day, and holds
  the right chain heads, Merkle root and per-system digests;
- each digest of the chosen system lists events that are in the segments, line by line.

Segments that were written but never committed (a crash between the two writes) are reported as orphans, not errors.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field

from ..ids import canonical_json
from . import chain as chains
from . import layout, merkle
from .anchor import days
from .store import ObjectStore

__all__ = ["Report", "verify", "prove", "recorded_events"]


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: {"chains": 0, "manifests": 0, "segments": 0, "events": 0,
                                                             "anchors": 0, "digests": 0, "orphans": 0})

    @property
    def ok(self) -> bool:
        return not self.problems

    def fail(self, message: str) -> None:
        self.problems.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "counts": self.counts, "problems": self.problems, "warnings": self.warnings}


def _when(value) -> _dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, _dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=_dt.timezone.utc)
    return _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _check_lock(store: ObjectStore, key: str, retention: dict, report: Report, locked: bool) -> None:
    if not locked:
        return
    found = store.head(key)
    if found is None:
        return
    if found.get("lock_mode") != retention.get("mode"):
        report.fail(f"{key}: lock mode {found.get('lock_mode')!r}, manifest says {retention.get('mode')!r}")
        return
    until, want = _when(found.get("retain_until")), _when(retention.get("until"))
    if until is None or (want and until < want - _dt.timedelta(seconds=1)):
        report.fail(f"{key}: retained until {until}, manifest says {want}")


def _check_segment(store: ObjectStore, manifest: dict, report: Report, locked: bool) -> None:
    seg = manifest["segment"]
    where = f"{manifest['chain']}#{manifest['seq']}"
    try:
        data = store.get(seg["key"])
    except KeyError:
        report.fail(f"{where}: segment {seg['key']} is missing")
        return
    report.counts["segments"] += 1
    if hashlib.sha256(data).hexdigest() != seg["sha256"] or len(data) != seg["bytes"]:
        report.fail(f"{where}: segment bytes differ from the manifest")
        return
    try:
        raw = layout.codec(seg["codec"]).decompress(data)
    except Exception as exc:  # noqa: BLE001
        report.fail(f"{where}: segment does not decompress ({exc})")
        return
    if hashlib.sha256(raw).hexdigest() != seg["raw_sha256"]:
        report.fail(f"{where}: uncompressed segment differs from the manifest")
        return
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    events = manifest["events"]
    if len(lines) != seg["count"] or len(events) != seg["count"]:
        report.fail(f"{where}: {len(lines)} lines, {len(events)} listed, manifest count {seg['count']}")
        return
    for n, (line, entry) in enumerate(zip(lines, events)):
        if entry.get("line") != n or hashlib.sha256(line).hexdigest() != entry["sha256"]:
            report.fail(f"{where}: event {n} ({entry.get('id')}) differs from its listed sha256")
            continue
        event = json.loads(line)
        if canonical_json(event).encode("utf-8") != line:
            report.fail(f"{where}: event {n} is not stored as canonical JSON")
        if (event.get("id"), event.get("source"), event.get("type")) != (entry["id"], entry["source"], entry["type"]):
            report.fail(f"{where}: event {n} id, source or type differ from the manifest")
    if merkle.root([e["sha256"] for e in events]) != manifest["merkle_root"]:
        report.fail(f"{where}: Merkle root differs")
    report.counts["events"] += len(events)
    _check_lock(store, seg["key"], manifest["retention"], report, locked)


def verify(store: ObjectStore, date_from: str | None = None, date_to: str | None = None,
           system: str | None = None, *, check_lock: bool = True, orphans: bool = True) -> Report:
    report = Report()
    locked = check_lock and bool(store.probe().get("object_lock"))
    if check_lock and not locked:
        report.warn("the store has no Object Lock: retention was not checked")
    anchor_dates = chains.anchor_dates(store)
    start = chains.latest_anchor(store, before=date_from) if date_from else None
    start_heads: dict[str, dict] = dict(start[1]["heads"]) if start else {}
    verified: dict[tuple[str, int], tuple[str, dict]] = {}
    referenced: set[str] = set()

    for chain in chains.chains(store):
        report.counts["chains"] += 1
        head = start_heads.get(chain)
        expect_seq, expect_prev = 0, None
        if head:
            try:
                _, sha = chains.load_manifest(store, chain, int(head["seq"]))
            except KeyError:
                report.fail(f"{chain}: the anchor of {start[0]} names manifest {head['seq']}, which is missing")
                continue
            if sha != head["manifest_sha256"]:
                report.fail(f"{chain}: manifest {head['seq']} differs from the anchor of {start[0]}")
            expect_seq, expect_prev = int(head["seq"]) + 1, head["manifest_sha256"]
        for seq, key in chains.manifest_keys(store, chain, int(head["seq"]) if head else None):
            manifest, sha = chains.decode(store.get(key))
            if date_to and manifest.get("date", "") > date_to:
                break
            if seq != expect_seq:
                report.fail(f"{chain}: manifests {expect_seq} to {seq - 1} are missing")
            if manifest.get("seq") != seq or manifest.get("chain") != chain:
                report.fail(f"{chain}#{seq}: the manifest names {manifest.get('chain')}#{manifest.get('seq')}")
            if manifest.get("prev") != expect_prev and seq == expect_seq:
                report.fail(f"{chain}#{seq}: prev does not match the manifest before it")
            report.counts["manifests"] += 1
            referenced.add(manifest["segment"]["key"])
            deep = system is None or any(e.get("systemid") == system for e in manifest["events"])
            if deep:
                _check_segment(store, manifest, report, locked)
            _check_lock(store, key, manifest["retention"], report, locked)
            verified[(chain, seq)] = (sha, manifest)
            expect_seq, expect_prev = seq + 1, sha

    # anchors
    in_range = [d for d in anchor_dates if (not date_from or d >= date_from) and (not date_to or d <= date_to)]
    anchored: set[tuple[str, int]] = set()
    for d in [x for x in anchor_dates if not date_from or x >= date_from]:
        anchor, _ = chains.load_anchor(store, d)
        anchored.update((m["chain"], m["seq"]) for m in anchor["manifests"])
    if in_range:
        prev_date = start[0] if start else None
        prev_sha = start[2] if start else None
        expected_days = list(days(in_range[0], in_range[-1]))
        for d in expected_days:
            if d not in in_range:
                report.fail(f"no anchor for {d}")
        for d in in_range:
            anchor, sha = chains.load_anchor(store, d)
            report.counts["anchors"] += 1
            if locked:
                found = store.head(layout.anchor_key(d)) or {}
                if found.get("lock_mode") != layout.RETENTION["governance"][0]:
                    report.fail(f"anchor {d}: not under {layout.RETENTION['governance'][0]} Object Lock")
            if prev_date is not None and (anchor.get("prev") != prev_sha or anchor.get("prev_date") != prev_date):
                report.fail(f"anchor {d}: does not point to the anchor of {prev_date}")
            for m in anchor["manifests"]:
                got = verified.get((m["chain"], m["seq"]))
                if got is None:
                    report.fail(f"anchor {d}: lists {m['chain']}#{m['seq']}, which was not found")
                elif got[0] != m["sha256"]:
                    report.fail(f"anchor {d}: {m['chain']}#{m['seq']} differs from the manifest")
                elif got[1]["date"] > d:
                    report.fail(f"anchor {d}: lists {m['chain']}#{m['seq']} recorded on {got[1]['date']}")
            if merkle.root([m["sha256"] for m in anchor["manifests"]]) != anchor["merkle_root"]:
                report.fail(f"anchor {d}: Merkle root differs")
            for c, h in anchor["heads"].items():
                got = verified.get((c, int(h["seq"])))
                if got is not None and got[0] != h["manifest_sha256"]:
                    report.fail(f"anchor {d}: head of {c} differs from manifest {h['seq']}")
            for sid, digest_sha in anchor.get("digests", {}).items():
                if system is not None and sid != system:
                    continue
                try:
                    digest, got_sha = chains.decode(store.get(layout.digest_key(sid, d)))
                except KeyError:
                    report.fail(f"anchor {d}: digest of {sid} is missing")
                    continue
                report.counts["digests"] += 1
                if got_sha != digest_sha:
                    report.fail(f"anchor {d}: digest of {sid} differs")
                    continue
                for e in digest["events"]:
                    got = verified.get((e["chain"], e["seq"]))
                    if got is None:
                        report.fail(f"digest {sid} {d}: {e['chain']}#{e['seq']} not found")
                        continue
                    entries = got[1]["events"]
                    if not (0 <= e["line"] < len(entries)) or entries[e["line"]]["sha256"] != e["sha256"] \
                            or entries[e["line"]]["id"] != e["id"]:
                        report.fail(f"digest {sid} {d}: event {e['id']} is not at {e['chain']}#{e['seq']} "
                                    f"line {e['line']}")
            prev_date, prev_sha = d, sha
        if system is not None and not any(
                system in chains.load_anchor(store, d)[0].get("digests", {}) for d in in_range):
            report.warn(f"no digest of system {system} in the anchors checked")
    last_anchor = anchor_dates[-1] if anchor_dates else None
    waiting = 0
    for (c, s), (_sha, manifest) in verified.items():
        if (c, s) in anchored:
            continue
        if last_anchor is None or manifest["date"] > last_anchor:
            waiting += 1
        elif not date_from or manifest["date"] >= date_from:
            report.fail(f"{c}#{s} ({manifest['date']}) is in no anchor")
    if waiting:
        report.warn(f"{waiting} manifest(s) recorded after the last anchor ({last_anchor or 'none yet'}); "
                    "they are checked but not anchored yet")

    if orphans:
        dates = sorted({m["date"] for _, m in verified.values()})
        for d in dates:
            for key in store.list(f"{layout.PREFIX}/events/date={d}/"):
                if key not in referenced and ".ndjson" in key:
                    report.counts["orphans"] += 1
                    report.warn(f"orphan segment {key}: written but never committed (a crash before its manifest)")
    return report


def prove(store: ObjectStore, system: str, date: str, event_id: str) -> dict:
    """A Merkle proof that one event of a system's digest is in its segment, checkable with merkle.verify_proof."""
    digest, _ = chains.decode(store.get(layout.digest_key(system, date)))
    for e in digest["events"]:
        if e["id"] == event_id:
            manifest, manifest_sha = chains.load_manifest(store, e["chain"], e["seq"])
            hashes = [x["sha256"] for x in manifest["events"]]
            path = merkle.proof(hashes, e["line"])
            return {"event_id": event_id, "event_sha256": e["sha256"], "chain": e["chain"], "seq": e["seq"],
                    "index": e["line"], "size": len(hashes), "path": path, "merkle_root": manifest["merkle_root"],
                    "manifest_sha256": manifest_sha, "segment": manifest["segment"]["key"],
                    "valid": merkle.verify_proof(e["sha256"], e["line"], len(hashes), path,
                                                 manifest["merkle_root"])}
    raise KeyError(f"event {event_id} is not in the digest of {system} for {date}")


def recorded_events(store: ObjectStore, system: str | None = None) -> list[dict]:
    """Every event in the committed segments (one system's, when given), chain by chain in order. It reads what
    the manifests point to and checks each segment's sha256 on the way; run `verify` for the full proof."""
    out: list[dict] = []
    for chain in sorted(chains.chains(store)):
        for seq, _ in chains.manifest_keys(store, chain):
            manifest, _ = chains.load_manifest(store, chain, seq)
            seg = manifest["segment"]
            data = store.get(seg["key"])
            if hashlib.sha256(data).hexdigest() != seg["sha256"]:
                raise ValueError(f"{chain}#{seq}: segment bytes differ from the manifest")
            for line in layout.codec(seg["codec"]).decompress(data).split(b"\n"):
                if line.strip():
                    event = json.loads(line)
                    if system is None or event.get("systemid") == system:
                        out.append(event)
    return out
