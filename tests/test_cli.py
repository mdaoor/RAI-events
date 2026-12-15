import json

from conftest import SYS, examples
from rai_events.cli import main


def env(monkeypatch, tmp_path, backend="file"):
    monkeypatch.setenv("RAI_EVENTS_BACKEND", backend)
    monkeypatch.setenv("RAI_EVENTS_FILE_PATH", str(tmp_path / "bus"))
    monkeypatch.setenv("RAI_EVENTS_SPOOL_DIR", str(tmp_path / "spool"))
    monkeypatch.setenv("RAI_EVENTS_SOURCE", "/ci/credit-scoring")


def test_emit_writes_to_the_file_bus(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    drill = tmp_path / "drill.json"
    drill.write_text(json.dumps({"environment": "prod", "result": "stopped", "time_to_stop_s": 42,
                                 "witnesses": ["emp-10442"]}))
    code = main(["emit", "--type", "rai.killswitch.tested", "--data", f"@{drill}", "--system-id", SYS,
                 "--env", "prod"])
    out = capsys.readouterr()
    assert code == 0, out.err
    event_id = out.out.strip()
    lines = (tmp_path / "bus" / "events").glob("*.ndjson")
    events = [json.loads(line) for f in lines for line in f.read_text().splitlines()]
    assert [e["id"] for e in events] == [event_id]


def test_emit_refuses_a_bad_event(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path)
    assert main(["emit", "--type", "rai.killswitch.tested", "--data", "{}"]) == 2
    assert "invalid" in capsys.readouterr().err


def test_emit_spools_when_the_sink_is_down(monkeypatch, tmp_path, capsys):
    env(monkeypatch, tmp_path, backend="http")
    monkeypatch.setenv("RAI_EVENTS_HTTP_URL", "http://127.0.0.1:9/v1/events")
    monkeypatch.setenv("RAI_EVENTS_HTTP_TIMEOUT", "0.5")
    args = ["emit", "--type", "rai.experiment.started", "--data",
            '{"experiment_id": "e1", "objective": "o", "owner": "ds", "datasets": []}', "--retries", "1"]
    assert main(args) == 0
    assert "spooled" in capsys.readouterr().err
    assert list((tmp_path / "spool").glob("*.ndjson"))
    assert main(args + ["--strict"]) == 3


def test_validate_examples(tmp_path, capsys):
    f = tmp_path / "ex.ndjson"
    f.write_text("\n".join(json.dumps(e) for e in examples()))
    assert main(["validate", str(f), "--complete"]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{**examples()[0], "env": "qa"}]))
    assert main(["validate", str(bad), "--complete"]) == 1
    assert "/env" in capsys.readouterr().out


def test_types_and_schema(capsys):
    assert main(["types", "--stage", "inference"]) == 0
    out = capsys.readouterr().out
    assert "rai.inference.served\tinference\tinference_sample\t1.0.0" in out
    assert main(["schema", "rai.tool.invoked"]) == 0
    assert json.loads(capsys.readouterr().out)["$id"] == "rai:schema:rai.tool.invoked:1.0.0"
    assert main(["schema", "rai.no.such"]) == 2
