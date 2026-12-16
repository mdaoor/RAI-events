"""Backend registry and the shared contract (rai_events.testing) on every built-in backend.

Kafka runs when RAI_TEST_KAFKA is set: a bootstrap list, or "mock" for librdkafka's in-process test cluster.
Valkey runs when RAI_TEST_VALKEY is set to a valkey:// or redis:// url. CI sets both against real servers.
"""
import os
import uuid

import pytest

from rai_events.backends import BackendError, Dedupe, available, from_env, get_backend
from rai_events.backends.file import FileBackend
from rai_events.backends.memory import MemoryBackend
from rai_events.testing import BackendContract, event


def _closing(factory):
    made = []

    def make():
        made.append(factory())
        return made[-1]

    return made, make


class TestMemoryContract(BackendContract):
    @pytest.fixture
    def make_backend(self):
        shared = MemoryBackend()

        class View(MemoryBackend):
            """A new instance on the same store, as a restarted process would see it."""

            def __init__(self):
                self.__dict__.update({k: v for k, v in shared.__dict__.items() if k != "_closed"})
                self._closed = False

        return View

    @pytest.fixture
    def unreachable(self):
        return MemoryBackend(fail=True)


class TestFileContract(BackendContract):
    @pytest.fixture
    def make_backend(self, tmp_path):
        return lambda: FileBackend(tmp_path / "bus", poll=0.01)

    @pytest.fixture
    def unreachable(self, tmp_path):
        (tmp_path / "plain-file").write_text("x")
        return FileBackend(tmp_path / "plain-file" / "bus")


KAFKA = os.environ.get("RAI_TEST_KAFKA")
VALKEY = os.environ.get("RAI_TEST_VALKEY")


@pytest.fixture(scope="session")
def kafka_servers():
    if not KAFKA:
        pytest.skip("set RAI_TEST_KAFKA to a bootstrap list, or to mock")
    pytest.importorskip("confluent_kafka")
    if KAFKA != "mock":
        yield KAFKA
        return
    from confluent_kafka import Producer
    holder = Producer({"test.mock.num.brokers": 3, "log_level": 0})   # the mock cluster lives as long as this client
    brokers = holder.list_topics(timeout=10).brokers
    yield ",".join(f"{b.host}:{b.port}" for b in brokers.values())
    holder.flush(1)


class TestKafkaContract(BackendContract):
    @pytest.fixture
    def wait(self):
        return 3.0

    @pytest.fixture
    def patience(self):
        return 20.0

    @pytest.fixture
    def make_backend(self, kafka_servers):
        from rai_events.backends.kafka import KafkaBackend
        prefix = f"t{uuid.uuid4().hex[:10]}."
        # librdkafka's mock cluster has no controller, so it cannot create topics on request; it makes them on first use
        mock = {"create_topics": False, "config": {"allow.auto.create.topics": True}} if KAFKA == "mock" else {}
        made, make = _closing(lambda: KafkaBackend(kafka_servers, prefix=prefix, replication_factor=1, timeout=10,
                                                   log_level=0, **mock))
        yield make
        for b in made:
            b.close()

    @pytest.fixture
    def unreachable(self):
        pytest.importorskip("confluent_kafka")
        from rai_events.backends.kafka import KafkaBackend
        b = KafkaBackend("127.0.0.1:1", timeout=2, log_level=0)
        yield b
        b.close()


class TestValkeyContract(BackendContract):
    @pytest.fixture
    def wait(self):
        return 0.3

    @pytest.fixture
    def make_backend(self):
        if not VALKEY:
            pytest.skip("set RAI_TEST_VALKEY to a valkey:// url")
        pytest.importorskip("valkey")
        from rai_events.backends.valkey import ValkeyBackend
        prefix = f"t{uuid.uuid4().hex[:10]}:"
        made, make = _closing(lambda: ValkeyBackend(VALKEY, prefix=prefix, consumer="worker-1", timeout=2))
        yield make
        cleaner = ValkeyBackend(VALKEY)
        for key in cleaner.db.scan_iter(match=prefix + "*"):
            cleaner.db.delete(key)
        cleaner.close()
        for b in made:
            b.close()

    @pytest.fixture
    def unreachable(self):
        pytest.importorskip("valkey")
        from rai_events.backends.valkey import ValkeyBackend
        b = ValkeyBackend("valkey://127.0.0.1:1/0", timeout=1)
        yield b
        b.close()


@pytest.mark.skipif(not VALKEY, reason="set RAI_TEST_VALKEY")
def test_valkey_takes_over_what_a_dead_consumer_left():
    pytest.importorskip("valkey")
    from rai_events.backends.valkey import ValkeyBackend
    prefix = f"t{uuid.uuid4().hex[:10]}:"
    dead = ValkeyBackend(VALKEY, prefix=prefix, consumer="dead", claim_idle_ms=0)
    live = ValkeyBackend(VALKEY, prefix=prefix, consumer="live", claim_idle_ms=0)
    try:
        e = event(1)
        dead.publish([e])
        assert len(list(dead.subscribe("rec", timeout=1, max_events=1))) == 1   # read, then the worker dies
        got = list(live.subscribe("rec", timeout=0.3))
        assert [d.event["id"] for d in got] == [e["id"]] and got[0].attempt == 2
        live.ack(got[0])
        assert list(dead.subscribe("rec", timeout=0.3)) == []
    finally:
        for key in live.db.scan_iter(match=prefix + "*"):
            live.db.delete(key)
        dead.close()
        live.close()


@pytest.mark.skipif(not VALKEY, reason="set RAI_TEST_VALKEY")
def test_valkey_entry_layout_is_the_documented_binding():
    pytest.importorskip("valkey")
    from rai_events.backends.valkey import ValkeyBackend
    prefix = f"t{uuid.uuid4().hex[:10]}:"
    b = ValkeyBackend(VALKEY, prefix=prefix)
    try:
        e = event(1, "sys-9")
        b.publish([e])
        (entry_id, fields), = b.db.xrange(prefix + "experiment")
        assert {k.decode() for k in fields} == {"ce", "id", "source", "type", "systemid", "partitionkey"}
        assert fields[b"systemid"] == b"sys-9" and fields[b"partitionkey"] == b"sys-9"
        import json
        assert json.loads(fields[b"ce"]) == e
    finally:
        for key in b.db.scan_iter(match=prefix + "*"):
            b.db.delete(key)
        b.close()


def test_kafka_reads_binary_mode_records():
    pytest.importorskip("confluent_kafka")
    from rai_events.backends.kafka import from_record
    headers = [("ce_specversion", b"1.0"), ("ce_id", b"x1"), ("ce_type", b"rai.experiment.started"),
               ("ce_source", b"/t"), ("content-type", b"application/json")]
    event_ = from_record(b'{"experiment_id": "e1"}', headers)
    assert event_ == {"specversion": "1.0", "id": "x1", "type": "rai.experiment.started", "source": "/t",
                      "datacontenttype": "application/json", "data": {"experiment_id": "e1"}}
    assert from_record(b'{"id": "y"}', [("content-type", b"application/cloudevents+json")]) == {"id": "y"}
    assert from_record(b"not json", None)["type"] == "rai.event.unreadable"


def test_kafka_options_pass_through_to_librdkafka():
    pytest.importorskip("confluent_kafka")
    from rai_events.backends.kafka import KafkaBackend
    b = from_env({"RAI_EVENTS_BACKEND": "kafka", "RAI_EVENTS_KAFKA_BOOTSTRAP_SERVERS": "k1:9092",
                  "RAI_EVENTS_KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "RAI_EVENTS_KAFKA_PARTITIONS": "6",
                  "RAI_EVENTS_KAFKA_CREATE_TOPICS": "false", "RAI_EVENTS_KAFKA_CONFIG": '{"client.id": "rec"}'})
    assert isinstance(b, KafkaBackend)
    assert b.base == {"bootstrap.servers": "k1:9092", "security.protocol": "SASL_SSL", "client.id": "rec"}
    assert b.partitions == 6 and b.create_topics is False
    assert b.topic("inference") == "rai.events.inference"
    with pytest.raises(BackendError):
        KafkaBackend("k1:9092", prefix="bad prefix")
    with pytest.raises(BackendError):
        b.topic("../x")


def test_registry_and_env(tmp_path):
    assert {"memory", "file", "http", "kafka", "valkey"} <= set(available())
    b = from_env({"RAI_EVENTS_BACKEND": "file", "RAI_EVENTS_FILE_PATH": str(tmp_path)})
    assert isinstance(b, FileBackend) and b.root == tmp_path
    with pytest.raises(BackendError):
        get_backend("nope")


def test_a_missing_extra_names_the_install(monkeypatch):
    import rai_events.backends as backends
    monkeypatch.setitem(backends.BUILTIN, "kafka", "rai_events_no_such_module:Nope")
    monkeypatch.setattr(backends, "entry_points", lambda group: [])
    with pytest.raises(BackendError) as info:
        get_backend("kafka", bootstrap_servers="x")
    assert 'rai-events[kafka]' in str(info.value) and not info.value.retryable


def test_dedupe_forgets_the_oldest():
    d = Dedupe(size=2)
    a, b, c = event(1), event(2), event(3)
    assert [d.seen(a), d.seen(b), d.seen(a), d.seen(c), d.seen(b)] == [False, False, True, False, False]


def test_file_backend_refuses_path_tricks(tmp_path):
    b = FileBackend(tmp_path)
    with pytest.raises(BackendError):
        list(b.subscribe("../x", timeout=0))


def test_default_subscription_leaves_dead_letters_out(tmp_path):
    b = FileBackend(tmp_path, poll=0.01)
    b.publish([event(1)])
    (d,) = list(b.subscribe("rec", timeout=0.05))
    b.reject(d, "bad")
    assert list(b.subscribe("other", timeout=0.05))[0].stage == "experiment"
    assert all(x.stage != "dlq" for x in b.subscribe("other", timeout=0.05))
