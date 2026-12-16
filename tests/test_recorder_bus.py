"""The recorder reading from real buses: Valkey (RAI_TEST_VALKEY) and Kafka (RAI_TEST_KAFKA), as in test_backends."""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from rai_events.recorder import DirStore, Recorder, verify
from rai_events.recorder import chain as chains

from test_backends import KAFKA, VALKEY, kafka_servers  # noqa: F401 - the fixture
from test_recorder import Crash, ev, recorded_ids


@pytest.fixture(params=["valkey", "kafka"])
def bus(request):
    prefix = uuid.uuid4().hex[:10]
    made = []
    if request.param == "valkey":
        if not VALKEY:
            pytest.skip("set RAI_TEST_VALKEY to a valkey:// url")
        pytest.importorskip("valkey")
        from rai_events.backends.valkey import ValkeyBackend

        def make():
            b = ValkeyBackend(VALKEY, prefix=f"r{prefix}:", consumer="recorder-1", timeout=2)
            made.append(b)
            return b
    else:
        servers = request.getfixturevalue("kafka_servers")
        from rai_events.backends.kafka import KafkaBackend
        mock = {"create_topics": False, "config": {"allow.auto.create.topics": True}} if KAFKA == "mock" else {}

        def make():
            b = KafkaBackend(servers, prefix=f"r{prefix}.", replication_factor=1, timeout=10, log_level=0, **mock)
            made.append(b)
            return b
    make.kind = request.param
    yield make
    for b in made:
        try:
            b.close()
        except Exception:  # noqa: BLE001
            pass


def test_records_everything_from_the_bus(bus, tmp_path):
    producer = bus()
    events = [ev(i, system=f"SYS-{i % 4}") for i in range(40)]
    producer.publish(events)
    store = DirStore(tmp_path)
    stats = Recorder(bus(), store, allow_unlocked=True, max_events=8, stages=["experiment"]).drain(idle=3)
    assert stats["recorded"] == 40
    ids = recorded_ids(store)
    assert sorted(ids) == sorted(e["id"] for e in events) and len(set(ids)) == 40
    if bus.kind == "kafka":
        assert all(c.split(".")[2].startswith("p") for c in chains.chains(store))
    assert verify(store).ok


def test_crash_after_commit_then_restart(bus, tmp_path):
    producer = bus()
    events = [ev(i) for i in range(12)]
    producer.publish(events)
    store = DirStore(tmp_path)
    first = bus()
    first.ack = lambda delivery: (_ for _ in ()).throw(Crash())
    with pytest.raises(Crash):
        Recorder(first, store, allow_unlocked=True, max_events=5, stages=["experiment"]).drain(idle=3)
    first.close()
    stats = Recorder(bus(), store, allow_unlocked=True, max_events=5, stages=["experiment"]).drain(idle=3)
    assert stats["duplicates"] >= 5
    ids = recorded_ids(store)
    assert sorted(ids) == sorted(e["id"] for e in events) and len(ids) == len(set(ids))
    assert verify(store).ok


def test_run_loop_on_the_bus(bus, tmp_path):
    producer = bus()
    store = DirStore(tmp_path)
    rec = Recorder(bus(), store, allow_unlocked=True, max_age=0.5, anchor=False, stages=["experiment"])
    stop = threading.Event()
    thread = threading.Thread(target=rec.run, args=(stop,))
    thread.start()
    events = [ev(i) for i in range(10)]
    producer.publish(events)
    deadline = time.time() + 30
    while time.time() < deadline and rec.stats["recorded"] < 10:
        time.sleep(0.2)
    stop.set()
    thread.join(20)
    assert rec.stats["recorded"] == 10 and sorted(recorded_ids(store)) == sorted(e["id"] for e in events)
