"""What the two end-to-end demos share: one bus, a producer per tool, the recorder, the controls, the links.

Each tool in a demo is its own producer (its own source, as it would be in production) on one in-memory bus. At
the end the recorder writes everything to an evidence folder, the control evaluator reads the recorded events and
the handover and sends its verdicts, the recorder writes those too, and the report lists, for every handover
section, the recorded events that back it.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

from rai_events import RaiEvents
from rai_events.backends.memory import MemoryBackend
from rai_events.controls import starter_rules
from rai_events.controls.service import evaluate_events
from rai_events.handover import HandoverBase
from rai_events.links import linked_evidence, missing_links
from rai_events.recorder import DirStore, Recorder, recorded_events, verify


class SharedBus(MemoryBackend):
    """One in-memory bus for every producer of a demo; a producer closing does not close it."""

    def close(self) -> None:
        pass


class Demo:
    def __init__(self, workdir: str | Path, system_id: str, env: str = "prod") -> None:
        self.workdir = Path(workdir)
        self.system_id = system_id
        self.env = env
        self.bus = SharedBus()
        self.producers: list[RaiEvents] = []

    def producer(self, source: str, **kw: Any) -> RaiEvents:
        rai = RaiEvents(self.bus, source=source, env=self.env, systemid=self.system_id, strict=True,
                        spool_dir=self.workdir / "spool", **kw)
        self.producers.append(rai)
        return rai

    def flush(self) -> None:
        for rai in self.producers:
            rai.summarize()
            assert rai.flush(10.0), f"{rai.defaults['source']} could not send: {rai.last_error}"

    def record(self) -> dict:
        self.flush()
        return Recorder(self.bus, DirStore(self.workdir / "evidence"), allow_unlocked=True).drain(idle=0.2)

    def evaluate_controls(self, handover: HandoverBase) -> list[dict]:
        """The starter control rules over the recorded events and the handover, as rai.control.evaluated."""
        events = recorded_events(DirStore(self.workdir / "evidence"), self.system_id)
        ctx = {self.system_id: {"form": handover.form, "risk_tier": str(handover.get("regulatory.risk_tier").value),
                                "handover": handover.to_doc()["sections"]}}
        rules = starter_rules()
        evaluator = self.producer("/rai-events/evaluator")
        sent = []
        now = _dt.datetime.now(_dt.timezone.utc)
        for verdict in evaluate_events(rules, events, ctx, now):
            if verdict.system_id == self.system_id:
                evaluator.emit("rai.control.evaluated", verdict.data())
                sent.append(verdict.data())
        return sent

    def report(self, handover: HandoverBase) -> dict:
        store = DirStore(self.workdir / "evidence")
        events = recorded_events(store, self.system_id)
        links = linked_evidence(events, self.system_id, starter_rules())
        sections = [s.id for s in handover.SECTIONS if s.applies(handover.form)]
        check = verify(store)
        return {"system_id": self.system_id, "form": handover.form, "events": len(events),
                "types": sorted({e["type"] for e in events}), "sections": sections,
                "links": {s: links.get(s, []) for s in sections}, "missing": missing_links(links, sections=sections),
                "verified": check.ok, "problems": check.problems}

    def close(self) -> None:
        for rai in self.producers:
            rai.close(2.0)


def print_report(report: dict) -> None:
    print(f"{report['events']} events recorded for {report['system_id']} ({report['form']} form), "
          f"evidence {'verified' if report['verified'] else 'NOT verified'}")
    width = max(len(s) for s in report["sections"])
    for s in report["sections"]:
        n = len(report["links"][s])
        print(f"  {s:<{width}}  {n:>3} linked evidence item{'s' if n != 1 else ''}")
    if report["missing"]:
        print("sections with no evidence:", ", ".join(report["missing"]))
