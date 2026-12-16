"""In-process backend for tests and notebooks. Nothing survives the process."""
from __future__ import annotations

import threading
import time
from typing import Iterable, Iterator, Sequence

from . import DLQ, BackendError, Delivery, Health, dead_letter


class MemoryBackend:
    name = "memory"

    def __init__(self, fail: bool = False) -> None:
        self.log: dict[str, list[dict]] = {}
        self.offsets: dict[tuple[str, str], int] = {}
        self._done: dict[tuple[str, str], set[int]] = {}
        self.fail = fail          # tests set this to make the sink look down
        self._lock = threading.Condition()
        self._closed = False

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        if self.fail:
            raise BackendError("memory backend set to fail")
        with self._lock:
            for event in events:
                self.log.setdefault(str(event.get("stage", "platform")), []).append(dict(event))
            self._lock.notify_all()

    @property
    def events(self) -> list[dict]:
        with self._lock:
            return [e for stage, log in self.log.items() if stage != DLQ for e in log]

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float | None = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        wanted = set(stages) if stages else None
        sent = 0
        deadline = None if timeout is None else time.monotonic() + timeout
        pending: dict[str, int] = {}
        while not self._closed:
            delivery = None
            with self._lock:
                for stage, log in self.log.items():
                    if (wanted and stage not in wanted) or (not wanted and stage == DLQ):
                        continue
                    done = self._done.get((group, stage), set())
                    pos = max(self.offsets.get((group, stage), 0), pending.get(stage, 0))
                    while pos < len(log) and pos in done:
                        pos += 1
                    if pos < len(log):
                        pending[stage] = pos + 1
                        item = log[pos]
                        if stage == DLQ:
                            delivery = Delivery(dict(item["event"]), stage, pos, group,
                                                info={k: v for k, v in item.items() if k != "event"})
                        else:
                            delivery = Delivery(dict(item), stage, pos, group)
                        break
                if delivery is None:
                    left = None if deadline is None else deadline - time.monotonic()
                    if left is not None and left <= 0:
                        return
                    self._lock.wait(left if left is not None else 1.0)
                    continue
            yield delivery
            sent += 1
            if max_events is not None and sent >= max_events:
                return

    def ack(self, delivery: Delivery) -> None:
        with self._lock:
            key = (delivery.group, delivery.stage)
            done = self._done.setdefault(key, set())
            done.add(int(delivery.offset))
            start = self.offsets.get(key, 0)
            while start in done:      # out-of-order acks: only the finished run from the oldest open event counts
                done.discard(start)
                start += 1
            self.offsets[key] = start

    def reject(self, delivery: Delivery, reason: str) -> None:
        with self._lock:
            self.log.setdefault(DLQ, []).append(dead_letter(delivery, reason))
            self._lock.notify_all()
        self.ack(delivery)

    def health(self) -> Health:
        return Health(not self.fail, self.name, {"events": sum(len(v) for v in self.log.values())})

    def close(self) -> None:
        self._closed = True
