"""Append-only NDJSON files, one per stage, with one offset file per consumer group.

    <path>/events/<stage>.ndjson       one event per line
    <path>/offsets/<group>/<stage>     the byte offset this group has acknowledged
    <path>/events/dlq.ndjson           dead letters: {"event", "reason", "from_stage", "group", "time"}

Good for a laptop, CI and a single host. Several processes may publish to the same directory: each write is one
append under an exclusive lock.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Iterable, Iterator, Sequence

from . import DLQ, BackendError, Delivery, Health, dead_letter

try:   # POSIX
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
except ImportError:   # pragma: no cover - Windows
    import msvcrt

    def _lock(f) -> None:
        msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock(f) -> None:
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

_SAFE = set("abcdefghijklmnopqrstuvwxyz0123456789_-.")


def _safe(name: str) -> str:
    if not name or not set(name.lower()) <= _SAFE or name.startswith("."):
        raise BackendError(f"unsafe name {name!r}", retryable=False)
    return name


class FileBackend:
    name = "file"

    def __init__(self, path: str | os.PathLike = ".rai-events", poll: float | str = 0.2) -> None:
        self.root = Path(path)
        self.poll = float(poll)
        self._done: dict[tuple[str, str], dict[int, int]] = {}   # acked out of order: start -> end, per group/stage

    def _file(self, stage: str) -> Path:
        return self.root / "events" / f"{_safe(stage)}.ndjson"

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        by_stage: dict[str, list[str]] = {}
        for event in events:
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            by_stage.setdefault(str(event.get("stage", "platform")), []).append(line + "\n")
        self._append(by_stage)

    def _append(self, by_stage: dict[str, list[str]]) -> None:
        try:
            for stage, lines in by_stage.items():
                path = self._file(stage)
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8") as f:
                    _lock(f)
                    try:
                        f.write("".join(lines))
                        f.flush()
                        os.fsync(f.fileno())
                    finally:
                        _unlock(f)
        except OSError as exc:
            raise BackendError(f"cannot write {self.root}: {exc}") from exc

    def _offset_file(self, group: str, stage: str) -> Path:
        return self.root / "offsets" / _safe(group) / _safe(stage)

    def _offset(self, group: str, stage: str) -> int:
        try:
            return int(self._offset_file(group, stage).read_text())
        except (OSError, ValueError):
            return 0

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float | None = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        _safe(group)
        sent = 0
        deadline = None if timeout is None else time.monotonic() + timeout
        read_to: dict[str, int] = {}
        while True:
            found = False
            folder = self.root / "events"
            names = [s for s in stages] if stages else sorted(p.stem for p in folder.glob("*.ndjson") if p.stem != DLQ)
            for stage in names:
                path = self._file(stage)
                if not path.is_file():
                    continue
                pos = max(self._offset(group, stage), read_to.get(stage, 0))
                skip = self._done.get((group, stage), {})
                with open(path, "rb") as f:
                    f.seek(pos)
                    for raw in f:
                        if not raw.endswith(b"\n"):
                            break   # a write in progress; read it next time
                        start, pos = pos, pos + len(raw)
                        read_to[stage] = pos
                        if start in skip:
                            continue   # acked already, out of order
                        found = True
                        try:
                            event = json.loads(raw)
                        except ValueError:
                            event = {"type": "rai.event.unreadable", "stage": stage,
                                     "data": {"raw": raw.decode("utf-8", "replace")}}
                        info: dict = {}
                        if stage == DLQ and isinstance(event.get("event"), dict):
                            info = {k: v for k, v in event.items() if k != "event"}
                            event = event["event"]
                        yield Delivery(event, stage, (start, pos), group, info=info)
                        sent += 1
                        if max_events is not None and sent >= max_events:
                            return
            if not found:
                if deadline is not None and time.monotonic() >= deadline:
                    return
                time.sleep(self.poll)

    def ack(self, delivery: Delivery) -> None:
        start, end = delivery.offset
        done = self._done.setdefault((delivery.group, delivery.stage), {})
        done[start] = end
        committed = self._offset(delivery.group, delivery.stage)
        new = committed
        while new in done:          # out-of-order acks: only the finished run from the oldest open line counts
            new = done.pop(new)
        for old in [k for k in done if k < new]:
            del done[old]
        if new <= committed:
            return
        path = self._offset_file(delivery.group, delivery.stage)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(str(new))
        os.replace(tmp, path)

    def reject(self, delivery: Delivery, reason: str) -> None:
        line = json.dumps(dead_letter(delivery, reason), ensure_ascii=False, separators=(",", ":"))
        self._append({DLQ: [line + "\n"]})
        self.ack(delivery)

    def health(self) -> Health:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            ok = os.access(self.root, os.W_OK)
        except OSError:
            ok = False
        return Health(ok, self.name, {"path": str(self.root)})

    def close(self) -> None:
        pass
