"""Append-only NDJSON files, one per stage, with one offset file per consumer group.

    <path>/events/<stage>.ndjson       one event per line
    <path>/offsets/<group>/<stage>     the byte offset this group has acknowledged

Good for a laptop, CI and a single host. Several processes may publish to the same directory: each write is one
append under an exclusive lock.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Iterable, Iterator, Sequence

from . import BackendError, Delivery, Health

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

    def _file(self, stage: str) -> Path:
        return self.root / "events" / f"{_safe(stage)}.ndjson"

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        by_stage: dict[str, list[str]] = {}
        for event in events:
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            by_stage.setdefault(str(event.get("stage", "platform")), []).append(line + "\n")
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

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        _safe(group)
        sent = 0
        deadline = time.monotonic() + timeout
        read_to: dict[str, int] = {}
        while True:
            found = False
            folder = self.root / "events"
            names = [s for s in stages] if stages else sorted(p.stem for p in folder.glob("*.ndjson"))
            for stage in names:
                path = self._file(stage)
                if not path.is_file():
                    continue
                pos = max(self._offset(group, stage), read_to.get(stage, 0))
                with open(path, "rb") as f:
                    f.seek(pos)
                    for raw in f:
                        if not raw.endswith(b"\n"):
                            break   # a write in progress; read it next time
                        start, pos = pos, pos + len(raw)
                        read_to[stage] = pos
                        found = True
                        try:
                            event = json.loads(raw)
                        except ValueError:
                            event = {"type": "rai.event.unreadable", "stage": stage,
                                     "data": {"raw": raw.decode("utf-8", "replace")}}
                        yield Delivery(event, stage, (start, pos), group)
                        sent += 1
                        if max_events is not None and sent >= max_events:
                            return
            if not found:
                if time.monotonic() >= deadline:
                    return
                time.sleep(self.poll)

    def ack(self, delivery: Delivery) -> None:
        _start, end = delivery.offset
        path = self._offset_file(delivery.group, delivery.stage)
        path.parent.mkdir(parents=True, exist_ok=True)
        if end <= self._offset(delivery.group, delivery.stage):
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(str(end))
        os.replace(tmp, path)

    def health(self) -> Health:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            ok = os.access(self.root, os.W_OK)
        except OSError:
            ok = False
        return Health(ok, self.name, {"path": str(self.root)})

    def close(self) -> None:
        pass
