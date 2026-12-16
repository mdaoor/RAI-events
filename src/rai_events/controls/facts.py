"""What the evaluator remembers: the facts (events) a rule can read, and the last verdict it sent per control.

Only the event types some rule names are kept, per system, newest first. `MemoryFacts` is for notebooks and tests;
`SqliteFacts` survives a restart, so the evaluator acks an event only once the fact is stored.
"""
from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import threading
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Iterable, Protocol

from ..ids import canonical_json, sha256_hex

__all__ = ["Facts", "MemoryFacts", "SqliteFacts", "event_time", "event_sha256"]


def event_time(event: dict) -> _dt.datetime:
    raw = str(event.get("time") or "")
    try:
        t = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return _dt.datetime.fromtimestamp(0, _dt.timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)


def event_sha256(event: dict) -> str:
    """The same hash the recorder files the event under (RFC 8785 canonical JSON, sha256)."""
    return sha256_hex(event)


class Facts(Protocol):
    def add(self, event: dict) -> bool:
        """Store the event; False when this (source, id) is already stored."""

    def events(self, system_id: str, event_type: str, since: _dt.datetime | None = None,
               limit: int | None = None) -> list[dict]:
        """Events of that type for that system, newest first."""

    def systems(self) -> list[str]: ...

    def last_verdict(self, system_id: str, control_id: str) -> dict | None: ...

    def set_verdict(self, system_id: str, control_id: str, record: dict) -> None: ...


class MemoryFacts:
    def __init__(self, keep: int = 500) -> None:
        self.keep = keep
        self._events: dict[tuple[str, str], deque] = defaultdict(lambda: deque(maxlen=keep))
        self._ids: set[tuple[str, str]] = set()
        self._verdicts: dict[tuple[str, str], dict] = {}
        self._lock = threading.Lock()

    def add(self, event: dict) -> bool:
        key = (str(event.get("source")), str(event.get("id")))
        sid = str(event.get("systemid") or (event.get("data") or {}).get("system_id") or "")
        with self._lock:
            if key in self._ids:
                return False
            self._ids.add(key)
            items = self._events[(sid, str(event.get("type")))]
            items.append(event)
            ordered = sorted(items, key=event_time)
            items.clear()
            items.extend(ordered)
        return True

    def events(self, system_id: str, event_type: str, since: _dt.datetime | None = None,
               limit: int | None = None) -> list[dict]:
        with self._lock:
            items = list(self._events.get((system_id, event_type), ()))
        out = [e for e in reversed(items) if since is None or event_time(e) >= since]
        return out[:limit] if limit else out

    def systems(self) -> list[str]:
        with self._lock:
            return sorted({s for s, _ in self._events if s} | {s for s, _ in self._verdicts})

    def last_verdict(self, system_id: str, control_id: str) -> dict | None:
        return self._verdicts.get((system_id, control_id))

    def set_verdict(self, system_id: str, control_id: str, record: dict) -> None:
        self._verdicts[(system_id, control_id)] = dict(record)


class SqliteFacts:
    """Facts in one SQLite file. Keeps `keep` events per system and type, and nothing older than `max_days`."""

    def __init__(self, path: str | Path, keep: int = 500, max_days: int = 800) -> None:
        self.path = str(path)
        self.keep, self.max_days = keep, max_days
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.Lock()
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS fact (source TEXT, id TEXT, system_id TEXT, type TEXT, time TEXT, event TEXT,
                                             PRIMARY KEY (source, id));
            CREATE INDEX IF NOT EXISTS fact_by_type ON fact (system_id, type, time);
            CREATE TABLE IF NOT EXISTS verdict (system_id TEXT, control_id TEXT, record TEXT,
                                                PRIMARY KEY (system_id, control_id));
        """)

    def add(self, event: dict) -> bool:
        sid = str(event.get("systemid") or (event.get("data") or {}).get("system_id") or "")
        when = event_time(event).isoformat()
        with self._lock:
            cur = self._db.execute("INSERT OR IGNORE INTO fact VALUES (?, ?, ?, ?, ?, ?)",
                                   (str(event.get("source")), str(event.get("id")), sid, str(event.get("type")), when,
                                    canonical_json(event)))
            if cur.rowcount:
                self._db.execute("""DELETE FROM fact WHERE system_id = ? AND type = ? AND rowid NOT IN
                                    (SELECT rowid FROM fact WHERE system_id = ? AND type = ? ORDER BY time DESC LIMIT ?)""",
                                 (sid, str(event.get("type")), sid, str(event.get("type")), self.keep))
                cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=self.max_days)).isoformat()
                self._db.execute("DELETE FROM fact WHERE time < ?", (cutoff,))
            return bool(cur.rowcount)

    def events(self, system_id: str, event_type: str, since: _dt.datetime | None = None,
               limit: int | None = None) -> list[dict]:
        q = "SELECT event FROM fact WHERE system_id = ? AND type = ?"
        args: list[Any] = [system_id, event_type]
        if since is not None:
            q += " AND time >= ?"
            args.append(since.isoformat())
        q += " ORDER BY time DESC"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._lock:
            return [json.loads(r[0]) for r in self._db.execute(q, args)]

    def systems(self) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT DISTINCT system_id FROM fact UNION SELECT DISTINCT system_id FROM verdict")
            return sorted(r[0] for r in rows if r[0])

    def last_verdict(self, system_id: str, control_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT record FROM verdict WHERE system_id = ? AND control_id = ?",
                                   (system_id, control_id)).fetchone()
        return json.loads(row[0]) if row else None

    def set_verdict(self, system_id: str, control_id: str, record: dict) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO verdict VALUES (?, ?, ?)",
                             (system_id, control_id, json.dumps(record, sort_keys=True, default=str)))

    def close(self) -> None:
        self._db.close()


def load(facts: Facts, events: Iterable[dict]) -> int:
    return sum(1 for e in events if facts.add(e))
