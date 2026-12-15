"""The backend contract every transport must pass. Kafka and Valkey join this suite in phase 3."""
import threading

import pytest

from rai_events.backends import Backend, BackendError, available, from_env, get_backend
from rai_events.backends.file import FileBackend
from rai_events.backends.memory import MemoryBackend
from rai_events.envelope import make_event


def ev(n):
    return make_event("rai.experiment.started", {"experiment_id": f"e{n}"}, source="/t", env="dev",
                      systemid="s1")


@pytest.fixture(params=["memory", "file"])
def backend(request, tmp_path):
    return MemoryBackend() if request.param == "memory" else FileBackend(tmp_path / "bus", poll=0.01)


def test_is_a_backend(backend):
    assert isinstance(backend, Backend)
    assert backend.health().ok


def test_publish_then_consume_in_order(backend):
    events = [ev(i) for i in range(5)]
    backend.publish(events[:2])
    backend.publish(events[2:])
    got = list(backend.subscribe("rec", timeout=0.05))
    assert [d.event["id"] for d in got] == [e["id"] for e in events]
    assert all(d.stage == "experiment" for d in got)


def test_unacked_events_are_redelivered_acked_are_not(backend):
    events = [ev(i) for i in range(4)]
    backend.publish(events)
    first = list(backend.subscribe("rec", timeout=0.05, max_events=2))
    backend.ack(first[0])
    backend.ack(first[1])
    # a new subscription, as after a restart: the acked two are gone, the others come back
    again = list(backend.subscribe("rec", timeout=0.05))
    assert [d.event["id"] for d in again] == [e["id"] for e in events[2:]]
    # nothing acked for these: a restart gives them again (at least once)
    assert len(list(backend.subscribe("rec", timeout=0.05))) == 2


def test_groups_are_independent_and_stages_filter(backend):
    other = make_event("rai.dataset.registered", {"dataset": {"name": "d"}}, source="/t", env="dev")
    backend.publish([ev(1), other])
    assert len(list(backend.subscribe("a", timeout=0.05))) == 2
    assert [d.stage for d in backend.subscribe("b", ["data"], timeout=0.05)] == ["data"]


def test_subscribe_waits_for_new_events(backend):
    timer = threading.Timer(0.05, lambda: backend.publish([ev(9)]))
    timer.start()
    got = list(backend.subscribe("late", timeout=2, max_events=1))
    assert len(got) == 1


def test_registry_and_env(tmp_path):
    assert {"memory", "file", "http"} <= set(available())
    b = from_env({"RAI_EVENTS_BACKEND": "file", "RAI_EVENTS_FILE_PATH": str(tmp_path)})
    assert isinstance(b, FileBackend) and b.root == tmp_path
    with pytest.raises(BackendError):
        get_backend("nope")


def test_file_backend_refuses_path_tricks(tmp_path):
    b = FileBackend(tmp_path)
    with pytest.raises(BackendError):
        list(b.subscribe("../x", timeout=0))
