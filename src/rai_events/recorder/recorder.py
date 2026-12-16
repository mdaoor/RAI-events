"""The evidence recorder: reads events from the bus and stores them write-once, hash-chained, in the bucket.

For each event (architecture.md section 8):

1. read it through the backend, consumer group `evidence-recorder`;
2. check the envelope and data against their schemas; a failure goes to the dead-letter queue, never to evidence;
3. drop a repeat (same source and id, same content); the same source and id with other content is dead-lettered
   as an integrity alarm;
4. canonicalise (RFC 8785) and hash (sha256);
5. append it to the open segment of its chain (stage, evidence class, shard); a segment closes after max_age
   seconds, max_events events, max_bytes bytes, or at the end of the UTC hour;
6. write the segment, then its manifest (the commit), with Object Lock retention for the chain's evidence class;
7. register the segment with the RAI server (best effort, retried);
8. ack the events.

A crash before 6 loses nothing: the events were never acked and come back. A crash between 6 and 8 brings back events
that are already stored; at start the recorder reads the manifests written since the last anchor, so it knows them
and drops them as repeats. A segment written without its manifest stays in the bucket as an orphan that verify
reports and nothing points to.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import logging
import os
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Iterable

from .. import __version__
from ..backends import DLQ, Backend, BackendError, Delivery
from ..envelope import SchemaStore, check, store as schema_store
from ..links import sections_for_type
from ..ids import canonical_json
from . import chain as chains
from . import layout, merkle
from .registrar import NullRegistrar, Registrar
from .store import IntegrityError, ObjectStore, StoreError

__all__ = ["Recorder", "RecorderError"]

log = logging.getLogger("rai_events.recorder")


class RecorderError(RuntimeError):
    pass


def _iso(ts: float | _dt.datetime) -> str:
    when = ts if isinstance(ts, _dt.datetime) else layout.utc(ts)
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class _Open:
    chain: str
    stage: str
    evidenceclass: str
    date: str
    hour: int
    opened: float
    lines: list[bytes] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    deliveries: list[Delivery] = field(default_factory=list)
    raw_bytes: int = 0


class _Seen:
    """(source, id) -> sha256 of the recorded event, newest last, at most `size` entries."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.items: OrderedDict[tuple[str, str], str] = OrderedDict()

    def get(self, key: tuple[str, str]) -> str | None:
        return self.items.get(key)

    def add(self, key: tuple[str, str], sha: str) -> None:
        self.items[key] = sha
        self.items.move_to_end(key)
        while len(self.items) > self.size:
            self.items.popitem(last=False)

    def forget(self, key: tuple[str, str]) -> None:
        self.items.pop(key, None)


class Recorder:
    """Record every event of a consumer group as evidence. `run()` serves until stopped; `drain()` records what is
    waiting and returns, for jobs, tests and `rai-events recorder --once`."""

    def __init__(self, backend: Backend, store: ObjectStore, *, group: str = "evidence-recorder",
                 stages: Iterable[str] | None = None, instance: str | None = None, max_age: float = 300.0,
                 max_events: int = 10_000, max_bytes: int = 8 * 1024 * 1024, registrar: Registrar | None = None,
                 retention: dict[str, tuple[str, int]] | None = None, codec: str | None = None,
                 allow_unlocked: bool = False, seed_manifests: int = 2000, dedupe_size: int = 1_000_000,
                 anchor: bool = True, anchor_grace: float = 900.0, clock: Callable[[], float] = time.time,
                 schemas: SchemaStore | None = None) -> None:
        self.backend = backend
        self.store = store
        self.group = group
        self.stages = [s for s in stages if s != DLQ] if stages else None
        self.instance = instance or os.environ.get("RAI_EVENTS_RECORDER_INSTANCE") or "r0"
        self.max_age = float(max_age)
        self.max_events = int(max_events)
        self.max_bytes = int(max_bytes)
        self.registrar = registrar or NullRegistrar()
        self.retention = dict(layout.RETENTION, **(retention or {}))
        self.codec = layout.codec(codec)
        self.allow_unlocked = allow_unlocked
        self.seed_manifests = int(seed_manifests)
        self.anchor = anchor
        self.anchor_grace = float(anchor_grace)
        self.clock = clock
        self.schemas = schemas or schema_store()
        self.seen = _Seen(int(dedupe_size))
        self.open: dict[str, _Open] = {}
        self.heads: dict[str, tuple[int, str | None]] = {}
        self.anchor_heads: dict[str, int] = {}
        self.pending_registrations: list[dict] = []
        self.stored_schemas: set[str] = set()
        self.stats = {"recorded": 0, "duplicates": 0, "rejected": 0, "segments": 0, "alarms": 0,
                      "store_errors": 0, "registration_errors": 0, "anchors": 0}
        self.started = False
        self._last_anchor_check = 0.0
        self._stop = threading.Event()

    # -- start -----------------------------------------------------------------------------------------------------
    def start(self) -> dict:
        """Check the bucket and learn what is already recorded. Called by run() and drain()."""
        if self.started:
            return {}
        probe = self.store.probe()
        if not probe.get("object_lock") and not self.allow_unlocked:
            raise StoreError(f"the evidence store has no Object Lock ({probe}); the recorder writes evidence only to "
                             "a bucket made with Object Lock on (rai-events recorder --init-bucket makes one)",
                             retryable=False)
        found = chains.latest_anchor(self.store)
        if found:
            self.anchor_heads = {c: int(h["seq"]) for c, h in found[1].get("heads", {}).items()}
        seeded = 0
        for chain in chains.chains(self.store):
            keys = list(chains.manifest_keys(self.store, chain, self.anchor_heads.get(chain)))
            for seq, _key in keys[-self.seed_manifests:]:
                manifest, _sha = chains.load_manifest(self.store, chain, seq)
                for entry in manifest.get("events", []):
                    self.seen.add((entry["source"], entry["id"]), entry["sha256"])
                    seeded += 1
        self.started = True
        info = dict(probe, seeded=seeded, chains=len(self.anchor_heads))
        log.info("recorder %s started: %s", self.instance, info)
        return info

    # -- one event -------------------------------------------------------------------------------------------------
    def shard(self, delivery: Delivery) -> str:
        if getattr(self.backend, "name", "") == "kafka" and isinstance(delivery.offset, tuple) \
                and len(delivery.offset) >= 2:
            return f"p{delivery.offset[1]}"
        return self.instance

    def handle(self, delivery: Delivery) -> None:
        event = delivery.event
        problems = check(event, self.schemas)
        if problems:
            self._reject(delivery, "; ".join(str(p) for p in problems[:5]))
            return
        line = canonical_json(event).encode("utf-8")
        sha = hashlib.sha256(line).hexdigest()
        key = (str(event["source"]), str(event["id"]))
        known = self.seen.get(key)
        if known is not None:
            if known == sha:
                self.stats["duplicates"] += 1
                self.backend.ack(delivery)
            else:
                self.stats["alarms"] += 1
                self._reject(delivery, "integrity: an event with this source and id was already recorded with "
                                       f"other content (recorded sha256 {known}, this one {sha})")
            return
        now = self.clock()
        chain = layout.chain_id(str(event["stage"]), str(event["evidenceclass"]), self.shard(delivery))
        current = self.open.get(chain)
        if current is not None and (current.date, current.hour) != (layout.day(now), layout.utc(now).hour):
            self.close(chain)
            current = None
        if current is None:
            current = self.open[chain] = _Open(chain, str(event["stage"]), str(event["evidenceclass"]),
                                               layout.day(now), layout.utc(now).hour, now)
        current.entries.append({"id": key[1], "source": key[0], "type": event["type"],
                                "systemid": event.get("systemid"), "time": event.get("time"),
                                "dataschema": event.get("dataschema"), "sha256": sha,
                                "line": len(current.lines)})
        current.lines.append(line)
        current.raw_bytes += len(line) + 1
        current.deliveries.append(delivery)
        self.seen.add(key, sha)
        if self._full(current):
            try:
                self.close(chain)
            except StoreError as exc:   # this event is in the open segment; tick() tries again
                if not exc.retryable:
                    raise
                log.warning("closing chain %s failed, will try again: %s", chain, exc)

    def _reject(self, delivery: Delivery, reason: str) -> None:
        self.stats["rejected"] += 1
        log.warning("dead-lettered %s %s: %s", delivery.event.get("type"), delivery.event.get("id"), reason)
        self.backend.reject(delivery, reason)

    # -- segments --------------------------------------------------------------------------------------------------
    def _head(self, chain: str) -> tuple[int, str | None]:
        if chain not in self.heads:
            seq, sha, _ = chains.head(self.store, chain, self.anchor_heads.get(chain))
            self.heads[chain] = (seq, sha)
        return self.heads[chain]

    def close(self, chain: str) -> dict | None:
        """Write the open segment of a chain and its manifest, register it, then ack its events. On a store error
        the segment stays open and nothing is acked."""
        current = self.open.pop(chain, None)
        if current is None or not current.lines:
            return None
        try:
            manifest, sha = self._commit(current)
        except StoreError:
            self.open[chain] = current
            self.stats["store_errors"] += 1
            raise
        self.stats["segments"] += 1
        self.stats["recorded"] += len(current.lines)
        self._store_schemas(current.entries)
        self._register(self._segment_record(manifest, sha))
        for delivery in current.deliveries:
            try:
                self.backend.ack(delivery)
            except BackendError as exc:   # it comes back, and is dropped as a repeat
                log.warning("ack failed after recording (the event will come back as a repeat): %s", exc)
        return manifest

    def _commit(self, current: _Open) -> tuple[dict, str]:
        raw = b"".join(line + b"\n" for line in current.lines)
        packed = self.codec.compress(raw)
        packed_sha = hashlib.sha256(packed).hexdigest()
        now = self.clock()
        mode, until = layout.retain_until(current.evidenceclass, now, self.retention)
        root = merkle.root([e["sha256"] for e in current.entries])
        for _attempt in range(5):
            seq, prev = self._head(current.chain)
            seq += 1
            seg_key = layout.segment_key(current.date, current.hour, current.chain, seq, packed_sha, self.codec.ext)
            self.store.put(seg_key, packed, content_type="application/x-ndjson", lock_mode=mode, retain_until=until)
            manifest = {
                "manifest_version": 1, "chain": current.chain, "seq": seq, "prev": prev,
                "stage": current.stage, "evidenceclass": current.evidenceclass,
                "date": current.date, "hour": current.hour, "opened": _iso(current.opened), "closed": _iso(now),
                "segment": {"key": seg_key, "codec": self.codec.name, "sha256": packed_sha, "bytes": len(packed),
                            "raw_sha256": hashlib.sha256(raw).hexdigest(), "raw_bytes": len(raw),
                            "count": len(current.lines)},
                "merkle_root": root,
                "retention": {"mode": mode, "until": _iso(until)},
                "events": current.entries,
                "recorder": {"instance": self.instance, "version": __version__},
            }
            data, sha = chains.encode(manifest)
            try:
                self.store.put(layout.manifest_key(current.chain, seq), data, content_type="application/json",
                               lock_mode=mode, retain_until=until)
            except IntegrityError:
                # another recorder took this sequence number first (a rebalance): read the head again and retry
                log.warning("chain %s: seq %d was taken by another writer; retrying", current.chain, seq)
                self.heads.pop(current.chain, None)
                continue
            self.heads[current.chain] = (seq, sha)
            return manifest, sha
        raise StoreError(f"could not commit a segment to chain {current.chain} after 5 tries")

    def _store_schemas(self, entries: list[dict]) -> None:
        ids = {self.schemas.envelope["$id"], self.schemas.blocks["$id"]}
        for entry in entries:
            info = self.schemas.info(entry["type"]) or {}
            if info.get("version"):
                ids.add(f"rai:schema:{entry['type']}:{info['version']}")
        mode, until = layout.retain_until("governance", self.clock(), self.retention)
        for schema_id in sorted(ids - self.stored_schemas):
            _, _, name, version = schema_id.split(":", 3)
            try:
                schema = self.schemas.schema(name) if name not in ("envelope", "blocks") else \
                    (self.schemas.envelope if name == "envelope" else self.schemas.blocks)
                data, _sha = chains.encode(schema)
                self.store.put(layout.schema_key(name, version), data, content_type="application/schema+json",
                               lock_mode=mode, retain_until=until)
                self.stored_schemas.add(schema_id)
            except IntegrityError:
                self.stats["alarms"] += 1
                log.error("schema %s in the bucket differs from the one in this package", schema_id)
                self.stored_schemas.add(schema_id)
            except (StoreError, KeyError) as exc:
                log.warning("could not store schema %s (will try again): %s", schema_id, exc)

    @staticmethod
    def _segment_record(manifest: dict, sha: str) -> dict:
        systems = sorted({e["systemid"] for e in manifest["events"] if e.get("systemid")})
        types: dict[str, int] = {}
        for e in manifest["events"]:
            types[e["type"]] = types.get(e["type"], 0) + 1
        sections = sorted({t.split(".", 2)[2][:-len("_declared")] for t in types
                           if t.startswith("rai.handover.") and t.endswith("_declared")})
        backs = sorted({s for t in types for s in sections_for_type(t)})
        return {"kind": "segment", "manifest_key": layout.manifest_key(manifest["chain"], manifest["seq"]),
                "manifest_sha256": sha, "chain": manifest["chain"], "seq": manifest["seq"],
                "segment_key": manifest["segment"]["key"], "segment_sha256": manifest["segment"]["sha256"],
                "merkle_root": manifest["merkle_root"], "count": manifest["segment"]["count"],
                "evidenceclass": manifest["evidenceclass"], "stage": manifest["stage"],
                "first_time": min((e["time"] for e in manifest["events"] if e.get("time")), default=None),
                "last_time": max((e["time"] for e in manifest["events"] if e.get("time")), default=None),
                "systems": systems, "types": types, "handover_sections": sections,
                "evidence_sections": backs,
                "retention": manifest["retention"]}

    def _register(self, record: dict | None = None) -> None:
        if record is not None:
            self.pending_registrations.append(record)
        while self.pending_registrations:
            item = self.pending_registrations[0]
            try:
                (self.registrar.anchor if item.get("kind") == "anchor" else self.registrar.segment)(item)
            except Exception as exc:   # noqa: BLE001 - any registrar failure: keep it and try later
                self.stats["registration_errors"] += 1
                log.warning("registration failed (kept, %d waiting): %s", len(self.pending_registrations), exc)
                return
            self.pending_registrations.pop(0)

    def _full(self, current: _Open) -> bool:
        return len(current.lines) >= self.max_events or current.raw_bytes >= self.max_bytes

    def due(self, now: float | None = None) -> list[str]:
        now = self.clock() if now is None else now
        hour = (layout.day(now), layout.utc(now).hour)
        return [c for c, o in self.open.items()
                if now - o.opened >= self.max_age or (o.date, o.hour) != hour or self._full(o)]

    def tick(self) -> None:
        """Close what is due, retry registrations and write the daily anchors that are due."""
        for chain in self.due():
            self.close(chain)
        if self.pending_registrations:
            self._register()
        now = self.clock()
        if self.anchor and now - self._last_anchor_check >= 60:
            self._last_anchor_check = now
            from .anchor import anchor_pending
            for record in anchor_pending(self.store, today=layout.day(now - self.anchor_grace),
                                         retention=self.retention):
                self.stats["anchors"] += 1
                self.anchor_heads.update({c: int(h["seq"]) for c, h in record["anchor"]["heads"].items()})
                self._register(record)

    def flush(self) -> None:
        for chain in list(self.open):
            self.close(chain)

    def forget_open(self) -> None:
        """Drop the open segments without writing them, after the bus connection was lost: everything in them was
        not acked and comes back."""
        for current in self.open.values():
            for entry in current.entries:
                self.seen.forget((entry["source"], entry["id"]))
        self.open.clear()

    # -- loops -----------------------------------------------------------------------------------------------------
    def drain(self, idle: float = 1.0, max_events: int | None = None) -> dict:
        """Record everything waiting until nothing arrives for `idle` seconds, close every segment, and return."""
        self.start()
        for delivery in self.backend.subscribe(self.group, self.stages, timeout=idle, max_events=max_events):
            self.handle(delivery)
            for chain in self.due():
                self.close(chain)
        self.flush()
        self.tick()
        return dict(self.stats)

    def stop(self) -> None:
        self._stop.set()

    def run(self, stop: threading.Event | None = None, backoff_max: float = 30.0) -> dict:
        """Serve until stop is set (or stop() is called): a reader thread pulls from the bus, this thread records.
        On the way out it closes every segment, then closes the backend."""
        self.start()
        stop = stop or self._stop
        inbox: queue.Queue = queue.Queue(maxsize=max(1000, self.max_events * 2))
        failed = threading.Event()      # the reader lost its subscription
        reset = threading.Event()       # this thread dropped what that subscription delivered

        def reader() -> None:
            while not stop.is_set():
                try:
                    for delivery in self.backend.subscribe(self.group, self.stages, timeout=None):
                        while not stop.is_set():
                            try:
                                inbox.put(delivery, timeout=0.5)
                                break
                            except queue.Full:
                                continue
                        if stop.is_set():
                            return
                except Exception as exc:  # noqa: BLE001 - BackendError, or the backend closed under the reader
                    if stop.is_set():
                        return
                    log.warning("bus read failed, reconnecting: %s", exc)
                    failed.set()
                    while not stop.is_set() and not reset.wait(0.5):
                        pass
                    reset.clear()
                    stop.wait(2.0)

        thread = threading.Thread(target=reader, name="rai-recorder-reader", daemon=True)
        thread.start()
        backoff = 1.0
        held: Delivery | None = None
        try:
            while not stop.is_set():
                if failed.is_set():
                    # everything not yet recorded comes back on the new subscription
                    held = None
                    while not inbox.empty():
                        inbox.get_nowait()
                    self.forget_open()
                    failed.clear()
                    reset.set()
                try:
                    if held is None:
                        try:
                            held = inbox.get(timeout=0.5)
                        except queue.Empty:
                            held = None
                    if held is not None:
                        self.handle(held)
                        held = None
                    self.tick()
                    backoff = 1.0
                except StoreError as exc:
                    if not exc.retryable:
                        raise
                    log.warning("evidence store failed, waiting %.0fs: %s", backoff, exc)
                    stop.wait(backoff)
                    backoff = min(backoff * 2, backoff_max)
            for _ in range(5):
                try:
                    self.flush()
                    break
                except StoreError as exc:
                    if not exc.retryable:
                        raise
                    time.sleep(1.0)
        finally:
            stop.set()
            self.backend.close()
            thread.join(timeout=5)
        return dict(self.stats)
