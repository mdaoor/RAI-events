"""The contract every backend must pass, built-in or plug-in (architecture.md 4.1).

A plug-in package runs it with pytest by subclassing and giving a `make_backend` fixture: a function that returns a
new backend instance on the same store, so a test can "restart" a consumer. Each test should get a fresh namespace
(topic prefix, stream prefix, folder).

    import pytest
    from rai_events.testing import BackendContract

    class TestNatsContract(BackendContract):
        @pytest.fixture
        def make_backend(self):
            prefix = f"t{uuid.uuid4().hex[:8]}."
            made = []
            def make():
                made.append(NatsBackend(url=..., prefix=prefix))
                return made[-1]
            yield make
            for b in made:
                b.close()

Optional fixtures: `wait` (seconds to be sure nothing more comes, default 0.05), `patience` (seconds an expected
event may take, default 5) and `unreachable` (a backend pointed at nothing, for the back-pressure test).
"""
from __future__ import annotations

import threading
import time

import pytest

from .backends import Backend, BackendError, Dedupe
from .envelope import make_event

__all__ = ["BackendContract", "event"]


def event(n: int, system: str = "s1", event_type: str = "rai.experiment.started") -> dict:
    data = {"experiment_id": f"e{n}"} if event_type == "rai.experiment.started" else {"dataset": {"name": f"d{n}"}}
    return make_event(event_type, data, source="/contract", env="dev", systemid=system)


def _ids(deliveries) -> list[str]:
    return [d.event["id"] for d in deliveries]


class BackendContract:
    """Subclass it in a class named Test... and give `make_backend`."""

    @pytest.fixture
    def wait(self) -> float:
        return 0.05

    @pytest.fixture
    def patience(self) -> float:
        return 5.0

    @pytest.fixture
    def unreachable(self):
        return None

    @pytest.fixture
    def backend(self, make_backend):
        return make_backend()

    def test_is_a_backend(self, backend):
        assert isinstance(backend, Backend)
        assert backend.health().ok

    def test_publish_then_consume_in_order(self, backend, patience):
        events = [event(i) for i in range(5)]
        backend.publish(events[:2])
        backend.publish(events[2:])
        got = list(backend.subscribe("rec", timeout=patience, max_events=5))
        assert _ids(got) == _ids_of(events)
        assert all(d.stage == "experiment" for d in got)

    def test_order_is_kept_per_system(self, backend, patience):
        events = [event(i, f"s{i % 3}") for i in range(12)]
        for start in range(0, 12, 4):
            backend.publish(events[start:start + 4])
        got = list(backend.subscribe("rec", timeout=patience, max_events=12))
        assert sorted(_ids(got)) == sorted(_ids_of(events))
        for system in ("s0", "s1", "s2"):
            assert [d.event["id"] for d in got if d.event["systemid"] == system] == \
                [e["id"] for e in events if e["systemid"] == system]

    def test_unacked_events_come_back_acked_do_not(self, backend, wait, patience):
        events = [event(i) for i in range(4)]
        backend.publish(events)
        first = list(backend.subscribe("rec", timeout=patience, max_events=2))
        assert _ids(first) == _ids_of(events[:2])
        for d in first:
            backend.ack(d)
        again = _drain(backend, "rec", wait, patience, 2)
        assert _ids(again) == _ids_of(events[2:])
        assert len(_drain(backend, "rec", wait, patience, 2)) == 2   # still not acked: they come back again

    def test_a_crash_before_ack_redelivers(self, make_backend, wait, patience):
        first = make_backend()
        events = [event(i) for i in range(3)]
        first.publish(events)
        assert len(list(first.subscribe("rec", timeout=patience, max_events=3))) == 3
        first.close()   # gone without an ack
        second = make_backend()
        got = _drain(second, "rec", wait, patience, 3)
        assert _ids(got) == _ids_of(events)
        for d in got:
            second.ack(d)
        second.close()
        third = make_backend()
        assert _drain(third, "rec", wait, patience, 0) == []

    def test_out_of_order_acks_never_skip_an_open_event(self, make_backend, wait, patience):
        first = make_backend()
        events = [event(i) for i in range(3)]
        first.publish(events)
        got = list(first.subscribe("rec", timeout=patience, max_events=3))
        first.ack(got[2])
        first.ack(got[1])
        first.close()
        second = make_backend()
        back = _drain(second, "rec", wait, patience, 1)
        assert back and back[0].event["id"] == events[0]["id"]   # at least the open one; later ones may repeat

    def test_groups_are_independent_and_stages_filter(self, backend, wait, patience):
        other = event(1, event_type="rai.dataset.registered")
        backend.publish([event(1), other])
        assert len(list(backend.subscribe("a", timeout=patience, max_events=2))) == 2
        got = _drain(backend, "b", wait, patience, 1, stages=["data"])
        assert [d.stage for d in got] == ["data"]

    def test_subscribe_waits_for_new_events(self, make_backend, patience):
        consumer, producer = make_backend(), make_backend()
        producer.publish([event(0)])   # make sure the stream or topic exists before the reader joins
        list(consumer.subscribe("late", timeout=patience, max_events=1))
        late = event(9)
        timer = threading.Timer(0.3, lambda: producer.publish([late]))
        timer.start()
        got = list(consumer.subscribe("late", ["experiment"], timeout=patience, max_events=2))
        timer.join()
        assert late["id"] in _ids(got)

    def test_repeats_keep_their_id_so_consumers_can_drop_them(self, backend, wait, patience):
        e = event(1)
        backend.publish([e])
        backend.publish([e])   # a producer retry after a lost confirmation
        dedupe = Dedupe()
        got = _drain(backend, "rec", wait, patience, 2)
        assert [dedupe.seen(d.event) for d in got] == [False, True]

    def test_dead_letters_keep_the_event_and_the_reason(self, backend, wait, patience):
        bad, good = event(1), event(2)
        backend.publish([bad, good])
        got = list(backend.subscribe("rec", timeout=patience, max_events=2))
        backend.reject(got[0], "schema: /data/experiment_id missing")
        backend.ack(got[1])
        assert _drain(backend, "rec", wait, patience, 0) == []           # rejected counts as handled
        dead = _drain(backend, "ops", wait, patience, 1, stages=["dlq"])
        assert [d.event["id"] for d in dead] == [bad["id"]]
        assert dead[0].stage == "dlq"
        assert dead[0].info["reason"].startswith("schema:")
        assert dead[0].info["from_stage"] == "experiment" and dead[0].info["group"] == "rec"

    def test_a_down_sink_raises_a_retryable_error_quickly(self, unreachable):
        if unreachable is None:
            pytest.skip("no unreachable backend given")
        started = time.monotonic()
        with pytest.raises(BackendError) as info:
            unreachable.publish([event(1)])
        assert info.value.retryable
        assert time.monotonic() - started < 30
        assert not unreachable.health().ok


def _ids_of(events) -> list[str]:
    return [e["id"] for e in events]


def _drain(backend, group: str, wait: float, patience: float, expect: int, stages=None) -> list:
    """One subscription: up to `expect` events within `patience`, or, when none are expected, whatever comes within
    `wait`. A backend that wrongly redelivers acked events shows them first, so the callers' id checks catch it."""
    if expect:
        return list(backend.subscribe(group, stages, timeout=patience, max_events=expect))
    return list(backend.subscribe(group, stages, timeout=wait))
