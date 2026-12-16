"""Build phase 4 is done when a notebook and a FastAPI demo emit their whole journey (README, build order)."""
import asyncio
import importlib
import json
import sys
from pathlib import Path

import pytest

from conftest import SYS
from rai_events import check

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def _read(path):
    events = []
    for f in sorted(Path(path).rglob("*.ndjson")):
        events += [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
    return events


def test_the_notebook_emits_its_whole_journey(tmp_path, monkeypatch):
    pytest.importorskip("IPython")
    from IPython.core.interactiveshell import InteractiveShell

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAI_EVENTS_SYSTEM_ID", SYS)
    monkeypatch.setenv("RAI_EVENTS_BACKEND", "file")
    monkeypatch.setenv("RAI_EVENTS_FILE_PATH", str(tmp_path / "bus"))
    monkeypatch.setenv("RAI_EVENTS_STRICT", "1")      # any held-back event fails the demo
    monkeypatch.setenv("RAI_EVENTS_SOURCE", "/notebooks/churn")
    monkeypatch.setenv("RAI_EVENTS_NOTEBOOK", "examples/notebook_journey.ipynb")
    import rai_events.jupyter as jup
    jup._state.clear()
    shell = InteractiveShell.instance()
    shell.user_ns.pop("rai", None)
    try:
        nb = json.loads((EXAMPLES / "notebook_journey.ipynb").read_text())
        for cell in nb["cells"]:
            assert not cell.get("outputs"), "commit the notebook without outputs"
            if cell["cell_type"] == "code":
                result = shell.run_cell("".join(cell["source"]))
                assert result.success, result.error_in_exec or result.error_before_exec
        shell.user_ns["rai"].close()
    finally:
        jup._state.clear()
        InteractiveShell.clear_instance()

    events = _read(tmp_path / "bus")
    got = [e["type"] for e in events]
    for t in ["rai.dataset.registered", "rai.experiment.started", "rai.experiment.completed",
              "rai.training.started", "rai.training.completed", "rai.evaluation.started",
              "rai.evaluation.completed", "rai.control.observed", "rai.step.started", "rai.step.completed"]:
        assert t in got, t
    assert got.count("rai.control.observed") == 2
    assert all(not check(e) for e in events)
    assert all(e["systemid"] == SYS for e in events)
    evaluation = next(e for e in events if e["type"] == "rai.evaluation.completed")
    assert evaluation["data"]["passed"] is True and evaluation["data"]["report"]["sha256"]
    assert "cell_sha256" in evaluation["data"] and "output_sha256" in evaluation["data"]
    assert evaluation["data"]["fairness"][0]["group"] == "region"
    gap = next(e for e in events if e["type"] == "rai.control.observed" and e["data"]["control_id"] == "CTL-FAIR-GAP")
    assert gap["data"]["evidence"] == [{"evidence_id": evaluation["id"]}]
    assert gap["data"]["observed_by"]["kind"] == "person"
    training = next(e for e in events if e["type"] == "rai.training.started")
    assert training["data"]["code"]["path"].endswith("notebook_journey.ipynb")
    text = json.dumps(events)
    assert "support_calls" not in text and "tenure" not in text     # no row ever leaves the notebook


class _Asgi:
    """Just enough of an ASGI server to drive the demo app: lifespan, and JSON POST requests."""

    def __init__(self, app):
        self.app = app

    async def __aenter__(self):
        self.queue = asyncio.Queue()
        self.sent = []

        async def receive():
            return await self.queue.get()

        async def send(message):
            self.sent.append(message)

        self.task = asyncio.create_task(self.app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send))
        await self.queue.put({"type": "lifespan.startup"})
        while not self.sent:
            await asyncio.sleep(0.01)
        assert self.sent[0]["type"] == "lifespan.startup.complete", self.sent
        return self

    async def __aexit__(self, *exc):
        await self.queue.put({"type": "lifespan.shutdown"})
        await self.task

    async def post(self, path, body=None, query=""):
        payload = json.dumps(body).encode() if body is not None else b""
        delivered = False

        async def receive():
            nonlocal delivered
            if delivered:
                await asyncio.sleep(3600)
            delivered = True
            return {"type": "http.request", "body": payload, "more_body": False}

        out = []

        async def send(message):
            out.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
                 "root_path": "", "headers": [(b"content-type", b"application/json"), (b"host", b"test")],
                 "client": ("test", 1), "server": ("test", 80)}
        await self.app(scope, receive, send)
        return out[0]["status"], json.loads(b"".join(m.get("body", b"") for m in out[1:]))


def test_the_fastapi_service_emits_its_whole_journey(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    monkeypatch.setenv("RAI_EVENTS_SYSTEM_ID", SYS)
    monkeypatch.setenv("RAI_EVENTS_BACKEND", "memory")
    monkeypatch.setenv("RAI_EVENTS_STRICT", "1")
    monkeypatch.setenv("RAI_EVENTS_SPOOL_DIR", str(tmp_path / "spool"))
    monkeypatch.setenv("CHURN_SAMPLE_RATE", "1")
    monkeypatch.syspath_prepend(str(ROOT))
    sys.modules.pop("examples.fastapi_service", None)
    svc = importlib.import_module("examples.fastapi_service")

    async def run():
        async with _Asgi(svc.app) as client:
            assert await client.post("/predict", {"support_calls": 5}, "request_id=r-1") == \
                (200, {"outcome": "churn", "model": "churn-rule:1.0"})
            assert (await client.post("/predict", {"support_calls": 0}))[1]["outcome"] == "stay"
            status, body = await client.post("/retention-offer", None, "customer_id=cust-qz9&request_id=r-1")
            assert status == 200 and body["customer_id"] == "cust-qz9"

    asyncio.run(run())
    events = svc.rai.backend.events
    got = [e["type"] for e in events]
    assert got[0] == "rai.deployment.completed"
    assert got.count("rai.inference.served") == 2
    assert "rai.tool.invoked" in got and got[-1] == "rai.inference.window_summary"
    assert all(not check(e) for e in events)
    tool = next(e for e in events if e["type"] == "rai.tool.invoked")
    assert tool["evidenceclass"] == "governance" and tool["data"]["request_id"] == "r-1"
    assert "cust-qz9" not in json.dumps(tool)
    summary = events[-1]["data"]
    assert summary["requests"] == 2 and summary["outcome_distribution"] == {"churn": 1, "stay": 1}
