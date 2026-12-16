"""The handover translator: every handover version becomes section, row and gate events (build phase 9)."""
import copy
import json
import subprocess

import pytest

from conftest import ROOT
from rai_events import check
from rai_events.cli import main
from rai_events.handover import Handover, HandoverError
from rai_events.handover.events import handover_events, record_sha256, row_key
from rai_events.integrations.ci import ci_context, load, load_at_ref

CREDIT = ROOT / "examples" / "handovers" / "credit-scoring.json"
AGENT = ROOT / "examples" / "handovers" / "support-agent.json"


def doc(path=CREDIT) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def types(events):
    return [e["type"] for e in events]


def test_the_first_version_declares_every_applicable_section_and_every_row():
    h = load(CREDIT)
    events = handover_events(h, None, handover_version="v1", author="github:ds")
    assert events[0]["type"] == "rai.handover.created"
    sections = [s.id for s in h.SECTIONS if s.applies(h.form)]
    declared = [t[len("rai.handover."):-len("_declared")] for t in types(events) if t.endswith("_declared")]
    assert declared == sections
    risks = h.section_values("risks")["risks"]
    added = [e for e in events if e["type"] == "rai.handover.row_added" and e["data"]["section"] == "risks"]
    assert sorted(e["data"]["row_key"] for e in added) == sorted(r["id"] for r in risks)
    for e in events:
        assert check(e) == [], (e["type"], check(e))
        assert e["systemid"] == h.system_id and e["subject"] == h.system_id


def test_genai_versions_declare_the_genai_sections():
    h = load(AGENT)
    declared = {t for t in types(handover_events(h, None, handover_version="v1", author="a")) if t.endswith("_declared")}
    assert {"rai.handover.tools_declared", "rai.handover.provider_declared"} <= declared
    assert "rai.handover.model_declared" not in declared


def test_ids_are_derived_so_a_rerun_sends_the_same_events():
    h = load(CREDIT)
    a = handover_events(h, None, handover_version="v1", author="a")
    b = handover_events(h, None, handover_version="v1", author="a")
    assert [e["id"] for e in a] == [e["id"] for e in b]
    c = handover_events(h, None, handover_version="v2", author="a")
    assert not {e["id"] for e in a} & {e["id"] for e in c}


def test_a_new_version_sends_only_what_changed():
    old = load(CREDIT)
    d = doc()
    d["sections"]["risks"]["risks"][0]["title"] = "A changed title"
    removed = d["sections"]["risks"]["risks"].pop()
    new = Handover.from_doc(d)
    events = handover_events(new, old, handover_version="v2", author="a")
    assert types(events) == ["rai.handover.risks_declared", "rai.handover.row_changed", "rai.handover.row_removed"]
    declared, changed, gone = events
    assert declared["data"]["changed"] and all(p.startswith("risks.") for p in declared["data"]["changed"])
    assert declared["data"]["record_sha256"] == record_sha256(new) != record_sha256(old)
    cells = changed["data"]["changed"]
    assert [c["column"] for c in cells] == ["title"] and cells[0]["new"] == "A changed title"
    assert cells[0]["old_sha256"] != cells[0]["new_sha256"]
    assert gone["data"]["row_key"] == removed["id"]
    for e in events:
        assert check(e) == []


def test_an_unchanged_version_sends_nothing_but_gate_results():
    h = load(CREDIT)
    gates = {"G1": {"passed": True, "missing": [], "problems": []},
             "G2": {"passed": False, "missing": ["release.rollback"], "problems": []}}
    events = handover_events(h, copy.deepcopy(h), handover_version="v2", author="a", gates=gates)
    assert types(events) == ["rai.handover.validated", "rai.handover.gate_ready", "rai.handover.validated"]
    assert [e["data"]["gate"] for e in events] == ["G1", "G1", "G2"]
    assert events[2]["data"]["missing"] == ["release.rollback"]


def test_versions_of_different_systems_are_refused():
    d = doc()
    d["sections"]["project"]["system_id"] = "00000000-0000-4000-8000-000000000000"
    with pytest.raises(HandoverError):
        handover_events(Handover.from_doc(d), load(CREDIT), handover_version="v2", author="a")


def test_row_keys_use_the_unique_column_and_number_duplicates():
    class Col:
        def __init__(self, id, unique=False):
            self.id, self.unique, self.type = id, unique, "text"
    cols = [Col("metric"), Col("group")]
    seen: dict = {}
    assert row_key(cols, {"metric": "AUC"}, seen) == "AUC"
    assert row_key(cols, {"metric": "AUC"}, seen) == "AUC#2"
    assert row_key([Col("name"), Col("id", unique=True)], {"name": "x", "id": "r-1"}, {}) == "r-1"


def test_cli_prints_the_events_of_a_change(tmp_path, capsys):
    d = doc()
    d["sections"]["risks"]["risks"][0]["title"] = "Changed in the CLI test"
    new = tmp_path / "handover.json"
    new.write_text(json.dumps(d))
    assert main(["handover", "events", str(new), "--old", str(CREDIT), "--version", "v2", "--author", "a",
                 "--dry-run"]) == 0
    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert types(printed) == ["rai.handover.risks_declared", "rai.handover.row_changed"]


def test_cli_gates_without_ai_handover_say_what_to_do(tmp_path, capsys):
    pytest.importorskip("rai_events")
    try:
        import ai_handover  # noqa: F401
        pytest.skip("ai-handover is installed")
    except ImportError:
        pass
    assert main(["handover", "events", str(CREDIT), "--version", "v1", "--gates", "G1", "--dry-run"]) == 2
    assert "leave out --gates" in capsys.readouterr().err


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@example.org", "HOME": str(cwd), "PATH": "/usr/bin:/bin"})


def test_old_version_from_git(tmp_path, capsys):
    if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
        pytest.skip("no git")
    _git(tmp_path, "init", "-q")
    f = tmp_path / "handover.json"
    f.write_text(CREDIT.read_text())
    _git(tmp_path, "add", "handover.json")
    _git(tmp_path, "commit", "-q", "-m", "first")
    assert load_at_ref(f, "HEAD").system_id == load(CREDIT).system_id
    assert load_at_ref(tmp_path / "other.json", "HEAD") is None
    with pytest.raises(HandoverError):
        load_at_ref(f, "--output=/tmp/x")
    d = doc()
    d["sections"]["purpose"]["intended_purpose"] = "A sharper purpose"
    f.write_text(json.dumps(d))
    assert main(["handover", "events", str(f), "--old-git", "HEAD", "--version", "v2", "--author", "a",
                 "--dry-run"]) == 0
    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert types(printed)[0] == "rai.handover.purpose_declared"


def test_ci_context_reads_github_and_gitlab():
    gh = ci_context({"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "acme/credit", "GITHUB_RUN_ID": "9",
                     "GITHUB_ACTOR": "ds", "GITHUB_SHA": "abc123"})
    assert gh == {"ci_run_url": "https://github.com/acme/credit/actions/runs/9", "author": "github:ds",
                  "version": "abc123"}
    gl = ci_context({"GITLAB_CI": "true", "CI_PIPELINE_URL": "https://gl/p/1", "GITLAB_USER_LOGIN": "ds",
                     "CI_COMMIT_SHA": "def"})
    assert gl["author"] == "gitlab:ds" and gl["version"] == "def"
    assert ci_context({}) == {"ci_run_url": "", "author": "", "version": ""}
