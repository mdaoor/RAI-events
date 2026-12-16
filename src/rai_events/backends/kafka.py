"""Apache Kafka backend (architecture.md 4.2). Needs `pip install "rai-events[kafka]"` (confluent-kafka, Apache-2.0).

- One topic per stage, `<prefix><stage>` (default `rai.events.training`, ...), plus `<prefix>dlq` for dead letters.
- The record key is the partition key (the system id), so one system's events stay in order.
- CloudEvents Kafka binding, structured mode: the value is the event as JSON, header `content-type:
  application/cloudevents+json`. Binary mode records (`ce_` headers) are read too.
- Idempotent producer, `acks=all`, zstd. Consumers commit only what was acked, in order per partition.

Options (all can come from RAI_EVENTS_KAFKA_<NAME>):

    bootstrap_servers   host:port list (required)
    prefix              topic prefix, default "rai.events."
    partitions          partitions for topics this backend creates, default 3
    replication_factor  default -1 (the broker's default)
    retention_ms        topic retention, default 7 days; the evidence bucket is the long-term store
    create_topics       create missing topics, default true
    timeout             seconds a publish, ack or admin call may take, default 10
    join_timeout        seconds to wait for the group to assign partitions, default 30
    config              extra librdkafka settings, a dict or JSON text

Any other option is passed to librdkafka with "_" turned into "." (except `log_level`), so RAI_EVENTS_KAFKA_SECURITY_PROTOCOL=SASL_SSL
becomes `security.protocol`.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Iterable, Iterator, Sequence

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

from ..envelope import STAGES
from . import DLQ, BackendError, Delivery, Health, _Acks, _flag, dead_letter, partition_key

STRUCTURED = "application/cloudevents+json"
_KNOWN = {"bootstrap_servers", "prefix", "partitions", "replication_factor", "retention_ms", "create_topics",
          "timeout", "join_timeout", "config"}
_FINAL = {KafkaError.MSG_SIZE_TOO_LARGE, KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError._INVALID_ARG,
          KafkaError.TOPIC_EXCEPTION, KafkaError.CLUSTER_AUTHORIZATION_FAILED}
_UNDERSCORE = {"log_level"}   # the one librdkafka setting whose name has an underscore
_TOPIC_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


def _decode(value: bytes | None) -> str:
    return value.decode("utf-8", "replace") if value is not None else ""


def from_record(value: bytes | None, headers: list[tuple[str, bytes]] | None) -> dict:
    """An event from a Kafka record in structured or binary CloudEvents mode."""
    head = {k.lower(): _decode(v) for k, v in (headers or [])}
    if "ce_specversion" in head:
        event: dict[str, Any] = {k[3:]: v for k, v in head.items() if k.startswith("ce_")}
        ctype = head.get("content-type", "")
        if ctype:
            event["datacontenttype"] = ctype
        if value is not None:
            if "json" in ctype or not ctype:
                try:
                    event["data"] = json.loads(value)
                except ValueError:
                    event["data"] = _decode(value)
            else:
                event["data"] = _decode(value)
        return event
    try:
        event = json.loads(value or b"")
    except ValueError:
        return {"type": "rai.event.unreadable", "data": {"raw": _decode(value)}}
    return event if isinstance(event, dict) else {"type": "rai.event.unreadable", "data": {"raw": event}}


class _Session:
    """One consumer for one group, alive until the next subscribe for that group or close()."""

    def __init__(self, consumer: Consumer, group: str) -> None:
        self.consumer = consumer
        self.group = group
        self.acks = _Acks()
        self.assigned = threading.Event()
        self.closed = False


class KafkaBackend:
    name = "kafka"

    def __init__(self, bootstrap_servers: str | None = None, prefix: str = "rai.events.",
                 partitions: int | str = 3, replication_factor: int | str = -1,
                 retention_ms: int | str = 7 * 24 * 3600 * 1000, create_topics: bool | str = True,
                 timeout: float | str = 10.0, join_timeout: float | str = 30.0,
                 config: dict | str | None = None, **extra: Any) -> None:
        if not bootstrap_servers:
            raise BackendError("the kafka backend needs bootstrap_servers", retryable=False)
        if not prefix or not set(prefix) <= _TOPIC_CHARS:
            raise BackendError(f"unsafe topic prefix {prefix!r}", retryable=False)
        self.prefix = prefix
        self.partitions = int(partitions)
        self.replication_factor = int(replication_factor)
        self.retention_ms = int(retention_ms)
        self.create_topics = _flag(create_topics)
        self.timeout = float(timeout)
        self.join_timeout = float(join_timeout)
        if isinstance(config, str):
            config = json.loads(config) if config.strip() else {}
        self.base: dict[str, Any] = {"bootstrap.servers": bootstrap_servers}
        self.base.update({(k if k in _UNDERSCORE else k.replace("_", ".")): v for k, v in extra.items()
                          if k not in _KNOWN})
        self.base.update(config or {})
        self._producer: Producer | None = None
        self._admin: AdminClient | None = None
        self._topics: set[str] = set()
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    # -- names -----------------------------------------------------------------------------------------------------
    def topic(self, stage: str) -> str:
        if not stage or not set(stage) <= _TOPIC_CHARS:
            raise BackendError(f"unsafe stage name {stage!r}", retryable=False)
        return self.prefix + stage

    def stage_of(self, topic: str) -> str:
        return topic[len(self.prefix):] if topic.startswith(self.prefix) else topic

    # -- clients ---------------------------------------------------------------------------------------------------
    def producer(self) -> Producer:
        if self._producer is None:
            conf = {"enable.idempotence": True, "acks": "all", "compression.type": "zstd", "linger.ms": 5,
                    "message.timeout.ms": max(int(self.timeout * 1000) * 3, 30000)}
            conf.update(self.base)
            self._producer = Producer(conf)
        return self._producer

    def admin(self) -> AdminClient:
        if self._admin is None:
            self._admin = AdminClient(dict(self.base))
        return self._admin

    def ensure_topics(self, topics: Iterable[str]) -> None:
        missing = [t for t in topics if t not in self._topics]
        if not missing:
            return
        if not self.create_topics:
            self._topics.update(missing)
            return
        try:
            known = set(self.admin().list_topics(timeout=self.timeout).topics)
        except KafkaException as exc:
            raise BackendError(f"Kafka unreachable: {exc}") from exc
        new = [NewTopic(t, num_partitions=self.partitions, replication_factor=self.replication_factor,
                        config={"retention.ms": str(self.retention_ms)}) for t in missing if t not in known]
        if new:
            for topic, future in self.admin().create_topics(new, request_timeout=self.timeout).items():
                try:
                    future.result(timeout=self.timeout)
                except KafkaException as exc:
                    if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                        raise BackendError(f"cannot create topic {topic}: {exc}",
                                           retryable=exc.args[0].code() not in _FINAL) from exc
                except Exception as exc:   # timeout from the future
                    raise BackendError(f"cannot create topic {topic}: {exc}") from exc
            self._wait_for_metadata([t.topic for t in new])
        self._topics.update(missing)

    def _wait_for_metadata(self, topics: list[str]) -> None:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            meta = self.admin().list_topics(timeout=self.timeout).topics
            if all(t in meta and meta[t].partitions and not meta[t].error for t in topics):
                return
            time.sleep(0.1)

    # -- publish ---------------------------------------------------------------------------------------------------
    def _send(self, records: list[tuple[str, str, bytes, list]]) -> None:
        producer = self.producer()
        errors: list[KafkaError] = []

        def done(err, _msg) -> None:
            if err is not None:
                errors.append(err)

        try:
            for topic, key, value, headers in records:
                try:
                    producer.produce(topic, value=value, key=key.encode("utf-8"), headers=headers, on_delivery=done)
                except BufferError:
                    producer.poll(0.5)   # the local queue is full: let it drain once, then give up
                    producer.produce(topic, value=value, key=key.encode("utf-8"), headers=headers, on_delivery=done)
        except BufferError as exc:
            producer.purge(in_queue=True, in_flight=False)
            producer.flush(0)
            raise BackendError("Kafka producer queue is full; try again later") from exc
        except KafkaException as exc:
            raise BackendError(f"Kafka refused a record: {exc}", retryable=exc.args[0].code() not in _FINAL) from exc
        left = producer.flush(self.timeout)
        if left:
            producer.purge(in_queue=True, in_flight=False)
            producer.flush(0)
            raise BackendError(f"Kafka did not confirm {left} of {len(records)} events within {self.timeout:g}s")
        if errors:
            first = errors[0]
            raise BackendError(f"Kafka refused {len(errors)} of {len(records)} events: {first.str()}",
                               retryable=not first.fatal() and first.code() not in _FINAL)

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        if not events:
            return
        records = []
        for event in events:
            topic = self.topic(str(event.get("stage", "platform")))
            value = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            records.append((topic, partition_key(event, key), value, [("content-type", STRUCTURED.encode())]))
        self.ensure_topics({r[0] for r in records})
        self._send(records)

    # -- consume ---------------------------------------------------------------------------------------------------
    def _open(self, group: str) -> _Session:
        with self._lock:
            old = self._sessions.pop(group, None)
        if old is not None:
            self._close_session(old)   # what it did not ack comes back to the new consumer
        conf = {"group.id": group, "enable.auto.commit": False, "auto.offset.reset": "earliest",
                "enable.partition.eof": False, "session.timeout.ms": 10000, "heartbeat.interval.ms": 1000}
        conf.update(self.base)
        session = _Session(Consumer(conf), group)
        with self._lock:
            self._sessions[group] = session
        return session

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float | None = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        """Join `group` and yield what it has not acked. `timeout` counts from the moment partitions are assigned;
        None waits for ever. A new subscribe for the same group replaces the previous consumer, as a restart does."""
        names = list(stages) if stages else [s for s in STAGES]
        topics = [self.topic(s) for s in names]
        self.ensure_topics(topics)
        session = self._open(group)

        def on_assign(consumer, parts) -> None:
            session.assigned.set()

        def on_revoke(consumer, parts) -> None:
            for p in parts:
                session.acks.forget((p.topic, p.partition))

        session.consumer.subscribe(topics, on_assign=on_assign, on_revoke=on_revoke)
        join_by = time.monotonic() + self.join_timeout
        deadline: float | None = None
        sent = 0
        while not session.closed:
            if deadline is None and session.assigned.is_set():
                deadline = float("inf") if timeout is None else time.monotonic() + timeout
            if deadline is None and time.monotonic() > join_by:
                raise BackendError(f"no partitions assigned to group {group!r} within {self.join_timeout:g}s")
            wait = 0.2 if deadline is None else min(0.2, max(0.0, deadline - time.monotonic()))
            try:
                msg = session.consumer.poll(wait)
            except RuntimeError:   # the consumer was closed under us
                return
            if msg is None:
                if deadline is not None and time.monotonic() >= deadline:
                    return
                continue
            if msg.error():
                if msg.error().code() in (KafkaError._PARTITION_EOF,):
                    continue
                if msg.error().fatal():
                    raise BackendError(f"Kafka consumer failed: {msg.error().str()}", retryable=False)
                continue
            stage = self.stage_of(msg.topic())
            event = from_record(msg.value(), msg.headers())
            info: dict = {}
            if stage == DLQ and isinstance(event.get("event"), dict):
                info = {k: v for k, v in event.items() if k != "event"}
                event = event["event"]
            part = (msg.topic(), msg.partition())
            session.acks.delivered(part, msg.offset())
            yield Delivery(event, stage, (msg.topic(), msg.partition(), msg.offset(), id(session)), group,
                           info=info)
            sent += 1
            if max_events is not None and sent >= max_events:
                return

    def ack(self, delivery: Delivery) -> None:
        topic, partition, offset, owner = delivery.offset
        with self._lock:
            session = self._sessions.get(delivery.group)
        if session is None or id(session) != owner or session.closed:
            return   # that consumer is gone; the event comes back to its successor (at least once)
        last = session.acks.acked((topic, partition), offset)
        if last is None:
            return
        try:
            session.consumer.commit(offsets=[TopicPartition(topic, partition, last + 1)], asynchronous=False)
        except KafkaException as exc:
            code = exc.args[0].code()
            if code in (KafkaError._NO_OFFSET,):
                return
            if code in (KafkaError.REBALANCE_IN_PROGRESS, KafkaError.ILLEGAL_GENERATION,
                        KafkaError.UNKNOWN_MEMBER_ID, KafkaError._ASSIGNMENT_LOST):
                return   # the partition moved to another consumer, which will see the event again
            raise BackendError(f"Kafka commit failed: {exc}") from exc

    def reject(self, delivery: Delivery, reason: str) -> None:
        topic = self.topic(DLQ)
        self.ensure_topics([topic])
        record = dead_letter(delivery, reason)
        value = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send([(topic, partition_key(delivery.event), value, [("content-type", b"application/json")])])
        self.ack(delivery)

    # -- the rest --------------------------------------------------------------------------------------------------
    def health(self) -> Health:
        try:
            meta = self.admin().list_topics(timeout=min(self.timeout, 5.0))
            return Health(bool(meta.brokers), self.name, {"brokers": len(meta.brokers), "prefix": self.prefix})
        except KafkaException as exc:
            return Health(False, self.name, {"error": str(exc)})

    def _close_session(self, session: _Session) -> None:
        session.closed = True
        try:
            session.consumer.close()
        except RuntimeError:
            pass

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._close_session(session)
        if self._producer is not None:
            self._producer.flush(self.timeout)
            self._producer = None
