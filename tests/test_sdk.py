import time

import pytest

from conftest import SYS
from rai_events import EventError, QueueFull, RaiEvents
from rai_events.backends import BackendError
from rai_events.backends.memory import MemoryBackend
from rai_events.blocks import Metric, ModelRef


class SlowDownBackend(MemoryBackend):
    """Looks like a sink that is down and slow to say so: every publish hangs, then fails."""

    def __init__(self, hang=0.5):
        super().__init__()
        self.hang = hang
        self.calls = 0

    def publish(self, events, key=None):
        self.calls += 1
        time.sleep(self.hang)
        raise BackendError("connection timed out")


def sdk(backend, tmp_path, **kw):
    kw.setdefault("flush_interval", 0.01)
    return RaiEvents(backend, source="/tests/sdk", env="test", systemid=SYS, spool_dir=tmp_path / "spool", **kw)


def train(rai, n=0):
    return rai.emit("rai.training.completed", {"run_id": f"r-{n}", "model": ModelRef("credit-gbm", "3.5.0"),
                                               "metrics": [Metric("auc", 0.82)], "duration_s": 3, "compute": {}})


def served(rai, n=0):
    return rai.emit("rai.inference.served", {"request_id": f"q{n}", "model": {"name": "m"}, "latency_ms": 3,
                                             "outcome": {"class": "ok"},
                                             "explanation_given": False, "ai_disclosed": True, "human_review": False})


def test_emit_sends_in_the_background(tmp_path):
    sink = MemoryBackend()
    with sdk(sink, tmp_path) as rai:
        event_id = train(rai)
        assert rai.flush(5)
        assert rai.stats()["sent"] == 1
    got = sink.events[0]
    assert got["id"] == event_id and got["systemid"] == SYS and got["partitionkey"] == SYS
    assert got["stage"] == "training" and got["evidenceclass"] == "governance"
    assert got["dataschema"] == "rai:schema:rai.training.completed:1.0.0"


def test_bad_event_raises_at_once(tmp_path):
    with sdk(MemoryBackend(), tmp_path) as rai:
        with pytest.raises(EventError) as exc:
            rai.emit("rai.training.completed", {"run_id": "r"})
        assert "model" in str(exc.value)
        assert rai.stats()["rejected"] == 1


def test_never_blocks_the_caller_when_the_sink_is_down(tmp_path):
    sink = SlowDownBackend(hang=0.5)
    rai = sdk(sink, tmp_path, retries=2, backoff=0.01, cooldown=30)
    start = time.monotonic()
    for i in range(200):
        train(rai, i)
    elapsed = time.monotonic() - start
    assert elapsed < 0.5, f"emit waited for the sink ({elapsed:.2f}s)"
    rai.close(10)
    stats = rai.stats()
    assert stats["sent"] == 0
    assert stats["spooled"] == 200        # governance evidence is kept on disk, never dropped
    assert sink.calls <= 3                # after failing it stops trying for the cool-down


def test_full_queue_drops_samples_and_spools_governance(tmp_path):
    sink = SlowDownBackend(hang=1.0)
    rai = sdk(sink, tmp_path, queue_size=2, retries=1, cooldown=30)
    start = time.monotonic()
    for i in range(20):
        served(rai, i)
        train(rai, i)
    assert time.monotonic() - start < 0.5
    stats = rai.stats()
    assert stats["dropped_queue_full"] > 0
    assert stats["spooled"] > 0
    rai.close(5)


def test_raise_policy(tmp_path):
    rai = sdk(SlowDownBackend(hang=1.0), tmp_path, queue_size=1, governance_policy="raise", retries=1)
    with pytest.raises(QueueFull):
        for i in range(10):
            train(rai, i)
    rai.close(3)


def test_spool_is_replayed_when_the_sink_comes_back(tmp_path):
    sink = MemoryBackend(fail=True)
    rai = sdk(sink, tmp_path, retries=1, cooldown=0.05, max_cooldown=0.05)
    ids = [train(rai, i) for i in range(5)]
    rai.flush(5)
    assert rai.stats()["spooled"] == 5 and rai.spooled_files()
    sink.fail = False
    deadline = time.monotonic() + 5
    while rai.spooled_files() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not rai.spooled_files()
    assert [e["id"] for e in sink.events] == ids
    assert rai.stats()["replayed"] == 5
    rai.close()


def test_spool_survives_a_restart(tmp_path):
    down = MemoryBackend(fail=True)
    rai = sdk(down, tmp_path, retries=1, cooldown=30)
    ids = [train(rai, i) for i in range(3)]
    rai.close(5)
    sink = MemoryBackend()
    rai2 = sdk(sink, tmp_path)
    deadline = time.monotonic() + 5
    while len(sink.events) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sorted(e["id"] for e in sink.events) == sorted(ids)
    rai2.close()


def test_samples_are_dropped_not_spooled_when_down(tmp_path):
    rai = sdk(MemoryBackend(fail=True), tmp_path, retries=1, cooldown=30)
    for i in range(5):
        served(rai, i)
    rai.close(5)
    stats = rai.stats()
    assert stats["dropped_sink_down"] == 5 and stats["spooled"] == 0


def test_from_env(tmp_path):
    rai = RaiEvents.from_env({"RAI_EVENTS_BACKEND": "memory", "RAI_EVENTS_SOURCE": "/svc/a",
                              "RAI_EVENTS_ENV": "prod", "RAI_EVENTS_SYSTEM_ID": SYS,
                              "RAI_EVENTS_SPOOL_DIR": str(tmp_path)}, flush_interval=0.01)
    train(rai)
    rai.flush(5)
    e = rai.backend.events[0]
    assert (e["source"], e["env"], e["systemid"]) == ("/svc/a", "prod", SYS)
    rai.close()
