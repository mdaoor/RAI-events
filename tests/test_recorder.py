"""Phase 5: the evidence recorder, chains, anchors, verify. Done when: kill mid-segment and restart, no loss, no
duplicate, the chain verifies, on SeaweedFS and MinIO (real buckets in CI; moto and a folder here)."""
from __future__ import annotations

import calendar
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rai_events import make_event
from rai_events.backends.file import FileBackend
from rai_events.backends.memory import MemoryBackend
from rai_events.recorder import (DirStore, IntegrityError, MemoryRegistrar, Recorder, StoreError, anchor_pending,
                                 merkle, prove, verify)
from rai_events.recorder import chain as chains
from rai_events.recorder import layout


def ev(i: int, system: str = "SYS-1", kind: str = "step") -> dict:
    if kind == "step":
        return make_event("rai.step.started", {"step_id": f"s{i}", "name": f"step {i}"}, source="/tests/recorder",
                          env="dev", systemid=system)
    return make_event("rai.control.evaluated",
                      {"control_id": "CTL-1", "rule_version": "1", "system_id": system, "verdict": "pass",
                       "expected": 0.8, "observed": 0.9, "evidence": [], "evaluated_at": "2026-12-16T10:00:00Z"},
                      source="/tests/recorder", env="dev", systemid=system)


def recorded_ids(store) -> list[str]:
    out = []
    for c in chains.chains(store):
        for seq, _ in chains.manifest_keys(store, c):
            manifest, _ = chains.load_manifest(store, c, seq)
            out.extend(e["id"] for e in manifest["events"])
    return out


class Crash(BaseException):
    """Stands in for kill -9: nothing after it runs, nothing is cleaned up."""


# -- Merkle trees -------------------------------------------------------------------------------------------------
def test_merkle_proofs_for_every_size_and_index():
    import hashlib
    for size in range(1, 18):
        hashes = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(size)]
        r = merkle.root(hashes)
        for i in range(size):
            path = merkle.proof(hashes, i)
            assert merkle.verify_proof(hashes[i], i, size, path, r)
            assert not merkle.verify_proof(hashes[(i + 1) % size], i, size, path, r) or size == 1
    assert merkle.root([]) == merkle.EMPTY_ROOT


# -- recording ----------------------------------------------------------------------------------------------------
def test_records_chains_and_verifies(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    events = [ev(i) for i in range(25)] + [ev(99, "SYS-2", kind="control")]
    bus.publish(events)
    reg = MemoryRegistrar()
    stats = Recorder(bus, store, allow_unlocked=True, max_events=10, registrar=reg).drain(idle=0.2)
    assert stats["recorded"] == 26 and stats["rejected"] == 0
    assert sorted(chains.chains(store)) == ["experiment.operational.r0", "governance.governance.r0"]
    seqs = [s for s, _ in chains.manifest_keys(store, "experiment.operational.r0")]
    assert seqs == [0, 1, 2]
    m1, _ = chains.load_manifest(store, "experiment.operational.r0", 1)
    _, sha0 = chains.load_manifest(store, "experiment.operational.r0", 0)
    assert m1["prev"] == sha0 and m1["segment"]["count"] == 10
    assert m1["retention"]["mode"] == "GOVERNANCE"
    g, _ = chains.load_manifest(store, "governance.governance.r0", 0)
    assert g["retention"]["mode"] == "COMPLIANCE"
    assert sorted(recorded_ids(store)) == sorted(e["id"] for e in events)
    assert {r["chain"] for r in reg.segments} == {"experiment.operational.r0", "governance.governance.r0"}
    assert reg.segments[0]["systems"] == ["SYS-1"]
    assert store.head(layout.schema_key("rai.step.started", "1.0.0")) is not None
    assert store.head(layout.schema_key("envelope", "1.0.0")) is not None
    report = verify(store)
    assert report.ok, report.problems


def test_invalid_events_go_to_the_dead_letter_queue_not_the_bucket(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    good = ev(1)
    bad = dict(ev(2), data={})
    restricted = dict(ev(3), sensitivity="restricted")
    bus.publish([good, bad, restricted])
    stats = Recorder(bus, store, allow_unlocked=True).drain(idle=0.2)
    assert stats["recorded"] == 1 and stats["rejected"] == 2
    dead = bus.log["dlq"]
    assert {d["event"]["id"] for d in dead} == {bad["id"], restricted["id"]}
    assert "missing required 'step_id'" in dead[0]["reason"]
    assert recorded_ids(store) == [good["id"]]


def test_repeats_are_dropped_and_a_changed_repeat_is_an_alarm(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    e = ev(1)
    changed = json.loads(json.dumps(e))
    changed["data"]["name"] = "something else"
    bus.publish([e, dict(e), changed])
    stats = Recorder(bus, store, allow_unlocked=True).drain(idle=0.2)
    assert (stats["recorded"], stats["duplicates"], stats["alarms"]) == (1, 1, 1)
    assert "integrity" in bus.log["dlq"][0]["reason"]


def test_refuses_a_store_without_object_lock(tmp_path):
    with pytest.raises(StoreError, match="Object Lock"):
        Recorder(MemoryBackend(), DirStore(tmp_path)).start()


def test_store_never_overwrites(tmp_path):
    store = DirStore(tmp_path)
    assert store.put("v1/x", b"one") is True
    assert store.put("v1/x", b"one") is False
    with pytest.raises(IntegrityError):
        store.put("v1/x", b"two")


# -- crashes ------------------------------------------------------------------------------------------------------
def _file_bus(path: Path, n: int) -> list[dict]:
    events = [ev(i, system=f"SYS-{i % 3}") for i in range(n)]
    FileBackend(path).publish(events)
    return events


def test_crash_mid_segment_loses_nothing(tmp_path):
    events = _file_bus(tmp_path / "bus", 30)
    store = DirStore(tmp_path / "ev")
    first = Recorder(FileBackend(tmp_path / "bus"), store, allow_unlocked=True, max_events=10)
    first.start()
    for n, delivery in enumerate(FileBackend(tmp_path / "bus").subscribe("evidence-recorder", timeout=0.2)):
        first.handle(delivery)    # the first 10 are committed by size; the next 4 sit in the open segment
        if n == 13:
            break                 # kill -9 here
    stats = Recorder(FileBackend(tmp_path / "bus"), store, allow_unlocked=True, max_events=10).drain(idle=0.2)
    ids = recorded_ids(store)
    assert sorted(ids) == sorted(e["id"] for e in events) and len(ids) == len(set(ids))
    assert stats["recorded"] == 20
    assert verify(store).ok


@pytest.mark.parametrize("restart_size,orphans", [(5, 0), (4, 1)])
def test_crash_between_segment_and_manifest_leaves_an_orphan_only(tmp_path, restart_size, orphans):
    # the same events in the same order make the same segment, which is found again; other cuts leave an orphan
    events = _file_bus(tmp_path / "bus", 12)
    store = DirStore(tmp_path / "ev")
    real_put = store.put

    def put(key, data, **kw):
        if key.endswith(".manifest.json"):
            raise Crash()
        return real_put(key, data, **kw)

    store.put = put
    with pytest.raises(Crash):
        Recorder(FileBackend(tmp_path / "bus"), store, allow_unlocked=True, max_events=5).drain(idle=0.2)
    store.put = real_put
    Recorder(FileBackend(tmp_path / "bus"), store, allow_unlocked=True, max_events=restart_size).drain(idle=0.2)
    ids = recorded_ids(store)
    assert sorted(ids) == sorted(e["id"] for e in events) and len(ids) == len(set(ids))
    report = verify(store)
    assert report.ok, report.problems
    assert report.counts["orphans"] == orphans


def test_crash_after_manifest_before_ack_records_no_duplicate(tmp_path):
    events = _file_bus(tmp_path / "bus", 12)
    store = DirStore(tmp_path / "ev")
    bus = FileBackend(tmp_path / "bus")

    def ack(delivery):
        raise Crash()

    bus.ack = ack
    with pytest.raises(Crash):
        Recorder(bus, store, allow_unlocked=True, max_events=5).drain(idle=0.2)
    stats = Recorder(FileBackend(tmp_path / "bus"), store, allow_unlocked=True, max_events=5).drain(idle=0.2)
    assert stats["duplicates"] == 5
    ids = recorded_ids(store)
    assert sorted(ids) == sorted(e["id"] for e in events) and len(ids) == len(set(ids))
    assert verify(store).ok


def test_store_outage_keeps_the_segment_open_and_unacked(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    bus.publish([ev(i) for i in range(3)])
    rec = Recorder(bus, store, allow_unlocked=True)
    real_put = store.put
    store.put = lambda *a, **k: (_ for _ in ()).throw(StoreError("bucket down"))
    rec.start()
    for d in bus.subscribe("evidence-recorder", timeout=0.2):
        rec.handle(d)
    with pytest.raises(StoreError):
        rec.flush()
    assert len(rec.open["experiment.operational.r0"].lines) == 3 and bus.offsets == {}
    store.put = real_put
    rec.flush()
    assert bus.offsets[("evidence-recorder", "experiment")] == 3


def test_registration_failures_are_kept_and_retried(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    reg = MemoryRegistrar(fail=True)
    rec = Recorder(bus, store, allow_unlocked=True, registrar=reg)
    bus.publish([ev(1)])
    rec.drain(idle=0.2)
    assert rec.stats["registration_errors"] >= 1 and len(rec.pending_registrations) == 1
    reg.fail = False
    rec.tick()
    assert len(reg.segments) == 1 and not rec.pending_registrations


# -- hours, days, anchors, digests --------------------------------------------------------------------------------
def _ts(text: str) -> float:
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%S"))


def test_hours_days_anchors_digests_and_proofs(tmp_path):
    clock = {"now": _ts("2026-12-10T23:59:00")}
    bus, store = MemoryBackend(), DirStore(tmp_path)
    reg = MemoryRegistrar()
    rec = Recorder(bus, store, allow_unlocked=True, registrar=reg, clock=lambda: clock["now"], anchor_grace=900)
    day1 = [ev(i, "SYS-A") for i in range(4)] + [ev(9, "SYS-B", kind="control")]
    bus.publish(day1)
    rec.drain(idle=0.2)
    clock["now"] = _ts("2026-12-11T00:00:30")
    day2 = [ev(i, "SYS-A") for i in range(10, 13)]
    bus.publish(day2)
    rec.drain(idle=0.2)
    clock["now"] = _ts("2026-12-12T00:20:00")
    rec._last_anchor_check = 0
    rec.tick()
    assert chains.anchor_dates(store) == ["2026-12-10", "2026-12-11"]
    assert [a["date"] for a in reg.anchors] == ["2026-12-10", "2026-12-11"]
    a10, sha10 = chains.load_anchor(store, "2026-12-10")
    a11, _ = chains.load_anchor(store, "2026-12-11")
    assert a11["prev"] == sha10 and a10["events"] == 5 and a11["events"] == 3
    assert a11["heads"]["governance.governance.r0"] == a10["heads"]["governance.governance.r0"]
    digest = json.loads(store.get(layout.digest_key("SYS-A", "2026-12-10")))
    assert [e["id"] for e in digest["events"]] == [e["id"] for e in day1[:4]]
    p = prove(store, "SYS-A", "2026-12-11", day2[1]["id"])
    assert p["valid"] and p["index"] == 1
    assert verify(store).ok
    report = verify(store, "2026-12-11", "2026-12-11", system="SYS-A")
    assert report.ok, report.problems
    assert report.counts["manifests"] == 1 and report.counts["digests"] == 1
    # a second build of the same day writes nothing new
    assert anchor_pending(store, "2026-12-12") == []


# -- tampering ----------------------------------------------------------------------------------------------------
def _recorded(tmp_path, n=12):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    bus.publish([ev(i) for i in range(n)])
    Recorder(bus, store, allow_unlocked=True, max_events=5).drain(idle=0.2)
    anchor_pending(store, "2099-01-01", max_days=1)
    return store


def test_verify_finds_a_changed_segment(tmp_path):
    store = _recorded(tmp_path)
    m, _ = chains.load_manifest(store, "experiment.operational.r0", 1)
    path = tmp_path / "objects" / m["segment"]["key"]
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(bytes(data))
    report = verify(store)
    assert not report.ok and "segment bytes differ" in report.problems[0]


def test_verify_finds_a_removed_manifest(tmp_path):
    store = _recorded(tmp_path)
    (tmp_path / "objects" / layout.manifest_key("experiment.operational.r0", 1)).unlink()
    problems = " | ".join(verify(store).problems)
    assert "manifests 1 to 1 are missing" in problems and "prev does not match" not in problems


def test_verify_finds_a_changed_anchor(tmp_path):
    store = _recorded(tmp_path)
    date = chains.anchor_dates(store)[0]
    path = tmp_path / "objects" / layout.anchor_key(date)
    anchor = json.loads(path.read_text())
    anchor["manifests"] = anchor["manifests"][:-1]
    path.write_text(json.dumps(anchor))
    problems = " | ".join(verify(store).problems)
    assert "Merkle root differs" in problems and "is in no anchor" in problems


# -- the serving loop ---------------------------------------------------------------------------------------------
def test_run_serves_until_stopped_and_closes_idle_segments(tmp_path):
    bus, store = MemoryBackend(), DirStore(tmp_path)
    rec = Recorder(bus, store, allow_unlocked=True, max_age=0.5, anchor=False)
    stop = threading.Event()
    thread = threading.Thread(target=rec.run, args=(stop,))
    thread.start()
    bus.publish([ev(i) for i in range(5)])
    deadline = time.time() + 10
    while time.time() < deadline and rec.stats["recorded"] < 5:
        time.sleep(0.1)
    assert rec.stats["recorded"] == 5          # closed by age, while the bus was idle
    bus.publish([ev(i) for i in range(5, 8)])
    time.sleep(0.3)
    stop.set()
    thread.join(10)
    assert not thread.is_alive()
    assert len(recorded_ids(store)) == 8 and verify(store).ok


# -- kill -9 of a real recorder process ---------------------------------------------------------------------------
@pytest.mark.parametrize("delay", [0.4, 0.9, 1.6])
def test_kill_dash_nine_and_restart(tmp_path, delay):
    events = _file_bus(tmp_path / "bus", 400)
    env = dict(os.environ, RAI_EVENTS_BACKEND="file", RAI_EVENTS_FILE_PATH=str(tmp_path / "bus"),
               RAI_EVENTS_EVIDENCE_STORE="dir", RAI_EVENTS_EVIDENCE_PATH=str(tmp_path / "ev"))
    cmd = [sys.executable, "-m", "rai_events.cli", "recorder", "--allow-unlocked", "--max-events", "7",
           "--max-age", "0.3", "--no-anchor"]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(delay)
    FileBackend(tmp_path / "bus").publish(more := [ev(i) for i in range(400, 450)])
    time.sleep(0.2)
    proc.send_signal(signal.SIGKILL)
    proc.wait(10)
    done = subprocess.run(cmd + ["--once", "--idle", "0.5"], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    store = DirStore(tmp_path / "ev")
    ids = recorded_ids(store)
    assert len(ids) == len(set(ids)), "an event was recorded twice"
    assert sorted(ids) == sorted(e["id"] for e in events + more), "an event was lost"
    report = verify(store)
    assert report.ok, report.problems
