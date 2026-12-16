"""Valkey (or Redis) Streams backend (architecture.md 4.3). Needs `pip install "rai-events[valkey]"` (valkey-py, MIT);
redis-py works too when valkey-py is not installed.

CloudEvents has no official binding for Valkey, so this one is defined here:

- One stream per stage, `<prefix><stage>` (default `rai:events:training`, ...), plus `<prefix>dlq`.
- One stream entry per event. Field `ce` holds the event as structured JSON; `id`, `source`, `type`, `systemid` and
  `partitionkey` are copied beside it for filtering. Dead letters add `reason`, `from_stage`, `group` and `time`.
- A batch for one stage is written in one MULTI/EXEC, in order. A stream keeps the order of everything in it, so one
  system's events stay in order within a stage.
- Consumer groups: entries are XACKed only after the work is durable. A consumer first gets back its own unacked
  entries, then takes over entries a dead consumer left for longer than `claim_idle_ms` (XAUTOCLAIM), then reads new
  ones. `MAXLEN ~` trims old entries; the evidence bucket is the long-term store.

Options (all can come from RAI_EVENTS_VALKEY_<NAME>):

    url             valkey://, redis://, valkeys:// or rediss:// (TLS) with user, password and db, default
                    valkey://localhost:6379/0
    prefix          stream prefix, default "rai:events:"
    maxlen          approximate entries kept per stream, default 1,000,000; 0 keeps everything
    consumer        this consumer's name in its groups, default the host name (set one per worker)
    claim_idle_ms   take over another consumer's unacked entries after this long, default 60000
    batch           entries read per call, default 100
    timeout         socket timeout in seconds, default 5
"""
from __future__ import annotations

import json
import socket
import time
from typing import Any, Iterable, Iterator, Sequence

try:
    import valkey as _client
except ImportError:   # pragma: no cover - redis-py has the same API
    import redis as _client  # type: ignore[no-redef]

from ..envelope import STAGES
from . import DLQ, BackendError, Delivery, Health, dead_letter, partition_key

_SAFE = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:._-")
_DENIED = ("NOAUTH", "WRONGPASS", "NOPERM")


def _s(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


class ValkeyBackend:
    name = "valkey"

    def __init__(self, url: str = "valkey://localhost:6379/0", prefix: str = "rai:events:",
                 maxlen: int | str = 1_000_000, consumer: str | None = None, claim_idle_ms: int | str = 60_000,
                 batch: int | str = 100, timeout: float | str = 5.0) -> None:
        if not prefix or not set(prefix) <= _SAFE:
            raise BackendError(f"unsafe stream prefix {prefix!r}", retryable=False)
        if url.startswith("valkey://"):
            url = "redis://" + url[len("valkey://"):]
        elif url.startswith("valkeys://"):
            url = "rediss://" + url[len("valkeys://"):]
        self.prefix = prefix
        self.maxlen = int(maxlen)
        self.consumer = consumer or socket.gethostname()
        self.claim_idle_ms = int(claim_idle_ms)
        self.batch = int(batch)
        self.timeout = float(timeout)
        try:
            self.db = _client.Redis.from_url(url, socket_timeout=self.timeout + 2,
                                             socket_connect_timeout=self.timeout, decode_responses=False)
        except ValueError as exc:
            raise BackendError(f"bad valkey url: {exc}", retryable=False) from exc
        self._groups: set[tuple[str, str]] = set()
        self._closed = False

    def stream(self, stage: str) -> str:
        if not stage or not set(stage) <= _SAFE:
            raise BackendError(f"unsafe stage name {stage!r}", retryable=False)
        return self.prefix + stage

    def _error(self, exc: Exception, what: str) -> BackendError:
        text = str(exc)
        return BackendError(f"Valkey {what} failed: {text}", retryable=not any(t in text for t in _DENIED))

    def _xadd(self, pipe, stream: str, fields: dict) -> None:
        if self.maxlen > 0:
            pipe.xadd(stream, fields, maxlen=self.maxlen, approximate=True)
        else:
            pipe.xadd(stream, fields)

    @staticmethod
    def _fields(event: dict, key: str | None = None) -> dict:
        return {"ce": json.dumps(event, ensure_ascii=False, separators=(",", ":")),
                "id": str(event.get("id", "")), "source": str(event.get("source", "")),
                "type": str(event.get("type", "")), "systemid": str(event.get("systemid", "")),
                "partitionkey": partition_key(event, key)}

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        if not events:
            return
        by_stage: dict[str, list[dict]] = {}
        for event in events:
            by_stage.setdefault(str(event.get("stage", "platform")), []).append(event)
        try:
            pipe = self.db.pipeline(transaction=True)
            for stage, items in by_stage.items():
                stream = self.stream(stage)
                for event in items:
                    self._xadd(pipe, stream, self._fields(event, key))
            pipe.execute()
        except _client.RedisError as exc:
            raise self._error(exc, "publish") from exc

    # -- consume ---------------------------------------------------------------------------------------------------
    def _ensure_group(self, stream: str, group: str) -> None:
        if (stream, group) in self._groups:
            return
        try:
            self.db.xgroup_create(stream, group, id="0", mkstream=True)
        except _client.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._groups.add((stream, group))

    def _delivery(self, stream: str, entry_id: bytes, fields: dict | None, group: str, attempt: int
                  ) -> Delivery | None:
        stage = stream[len(self.prefix):]
        if not fields:   # trimmed by MAXLEN before anyone acked it; nothing left to deliver
            self.db.xack(stream, group, entry_id)
            return None
        raw = fields.get(b"ce", b"")
        try:
            event = json.loads(raw)
        except ValueError:
            event = {"type": "rai.event.unreadable", "stage": stage, "data": {"raw": _s(raw)}}
        info: dict = {}
        if stage == DLQ:
            info = {k: _s(fields[k.encode()]) for k in ("reason", "from_stage", "group", "time")
                    if k.encode() in fields}
        return Delivery(event, stage, (stream, _s(entry_id)), group, attempt=attempt, info=info)

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float | None = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        """Yield this consumer's unacked entries, then entries dead consumers left, then new ones. `timeout` is how
        long to wait when nothing is left; None waits for ever."""
        if not group or not set(group) <= _SAFE:
            raise BackendError(f"unsafe group name {group!r}", retryable=False)
        names = list(stages) if stages else list(STAGES)
        streams = [self.stream(s) for s in names]
        sent = 0
        try:
            for stream in streams:
                self._ensure_group(stream, group)
            # 1. our own entries that were read but never acked (a restart, or an earlier subscribe)
            for stream in streams:
                last = b"0"
                while True:
                    reply = self.db.xreadgroup(group, self.consumer, {stream: last}, count=self.batch)
                    entries = reply[0][1] if reply else []
                    if not entries:
                        break
                    for entry_id, fields in entries:
                        last = entry_id
                        d = self._delivery(stream, entry_id, fields, group, attempt=2)
                        if d is None:
                            continue
                        yield d
                        sent += 1
                        if max_events is not None and sent >= max_events:
                            return
            # 2. entries another consumer took and left too long (it died)
            for stream in streams:
                cursor = "0-0"
                while True:
                    reply = self.db.xautoclaim(stream, group, self.consumer, self.claim_idle_ms, cursor,
                                               count=self.batch)
                    cursor, entries = _s(reply[0]), reply[1]
                    for entry_id, fields in entries:
                        d = self._delivery(stream, entry_id, fields, group, attempt=2)
                        if d is None:
                            continue
                        yield d
                        sent += 1
                        if max_events is not None and sent >= max_events:
                            return
                    if cursor == "0-0":
                        break
            # 3. new entries
            deadline = None if timeout is None else time.monotonic() + timeout
            while not self._closed:
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return
                block = 1000 if left is None else max(1, int(min(left, 1.0) * 1000))
                reply = self.db.xreadgroup(group, self.consumer, {s: ">" for s in streams}, count=self.batch,
                                           block=block)
                got = False
                for stream, entries in reply or []:
                    for entry_id, fields in entries:
                        d = self._delivery(_s(stream), entry_id, fields, group, attempt=1)
                        if d is None:
                            continue
                        got = True
                        yield d
                        sent += 1
                        if max_events is not None and sent >= max_events:
                            return
                if got and deadline is not None:
                    deadline = time.monotonic() + timeout
        except _client.RedisError as exc:
            raise self._error(exc, "read") from exc

    def ack(self, delivery: Delivery) -> None:
        stream, entry_id = delivery.offset
        try:
            self.db.xack(stream, delivery.group, entry_id)
        except _client.RedisError as exc:
            raise self._error(exc, "ack") from exc

    def reject(self, delivery: Delivery, reason: str) -> None:
        stream, entry_id = delivery.offset
        record = dead_letter(delivery, reason)
        fields = self._fields(delivery.event)
        fields.update({k: str(record[k]) for k in ("reason", "from_stage", "group", "time")})
        try:
            pipe = self.db.pipeline(transaction=True)
            self._xadd(pipe, self.stream(DLQ), fields)
            pipe.xack(stream, delivery.group, entry_id)
            pipe.execute()
        except _client.RedisError as exc:
            raise self._error(exc, "dead-letter write") from exc

    def health(self) -> Health:
        try:
            self.db.ping()
            info = self.db.info("server")
            version = _s(info.get("valkey_version") or info.get("redis_version") or "")
            return Health(True, self.name, {"version": version, "prefix": self.prefix, "consumer": self.consumer})
        except _client.RedisError as exc:
            return Health(False, self.name, {"error": str(exc)})

    def close(self) -> None:
        self._closed = True
        try:
            self.db.close()
        except _client.RedisError:
            pass
