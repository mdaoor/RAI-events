"""In-process backend for tests and notebooks. Nothing survives the process."""
from __future__ import annotations

import threading
import time
from typing import Iterable, Iterator, Sequence

from . import BackendError, Delivery, Health


class MemoryBackend:
    name = "memory"

    def __init__(self, fail: bool = False) -> None:
        self.log: dict[str, list[dict]] = {}
        self.offsets: dict[tuple[str, str], int] = {}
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
            return [e for stage in self.log.values() for e in stage]

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        wanted = set(stages) if stages else None
        sent = 0
        deadline = time.monotonic() + timeout
        pending: dict[str, int] = {}
        while not self._closed:
            delivery = None
            with self._lock:
                for stage, log in self.log.items():
                    if wanted and stage not in wanted:
                        continue
                    pos = max(self.offsets.get((group, stage), 0), pending.get(stage, 0))
                    if pos < len(log):
                        pending[stage] = pos + 1
                        delivery = Delivery(dict(log[pos]), stage, pos, group)
                        break
                if delivery is None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return
                    self._lock.wait(left)
                    continue
            yield delivery
            sent += 1
            if max_events is not None and sent >= max_events:
                return

    def ack(self, delivery: Delivery) -> None:
        with self._lock:
            key = (delivery.group, delivery.stage)
            self.offsets[key] = max(self.offsets.get(key, 0), int(delivery.offset) + 1)

    def health(self) -> Health:
        return Health(not self.fail, self.name, {"events": sum(len(v) for v in self.log.values())})

    def close(self) -> None:
        self._closed = True
