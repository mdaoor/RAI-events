"""Build phase 9 is done when every handover section has at least one linked evidence item in the demos (README,
build order). Two demos, a high-risk credit scoring model (ml) and a support agent (genai), cover all 38."""
import importlib.util
import json
import sys

import pytest

from conftest import ROOT
from rai_events.handover import Handover
from rai_events.recorder import DirStore, recorded_events

EXAMPLES = ROOT / "examples"


def _demo(name):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    sys.path.insert(0, str(EXAMPLES))
    try:
        spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(EXAMPLES))


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    out = {}
    for name in ("e2e_credit_scoring", "e2e_support_agent"):
        workdir = tmp_path_factory.mktemp(name)
        out[name] = (_demo(name).run(workdir), workdir)
    return out


@pytest.mark.parametrize("name,form", [("e2e_credit_scoring", "ml"), ("e2e_support_agent", "genai")])
def test_each_demo_backs_every_section_of_its_form_with_verified_evidence(reports, name, form):
    report, workdir = reports[name]
    assert report["form"] == form
    assert report["verified"], report["problems"]
    assert report["missing"] == []
    assert report["sections"] == [s.id for s in Handover.SECTIONS if s.applies(form)]
    events = {e["id"]: e for e in recorded_events(DirStore(workdir / "evidence"), report["system_id"])}
    for section, ids in report["links"].items():
        for i in ids:
            assert not events[i]["type"].endswith("_declared"), (section, events[i]["type"])


def test_the_two_demos_cover_all_38_sections(reports):
    covered = set()
    for report, _ in reports.values():
        covered |= {s for s, ids in report["links"].items() if ids}
    assert covered == {s.id for s in Handover.SECTIONS}
    assert len(covered) == 38


def test_the_controls_pass_on_the_demos(reports):
    for report, workdir in reports.values():
        verdicts = {e["data"]["control_id"]: e["data"]["verdict"]
                    for e in recorded_events(DirStore(workdir / "evidence"), report["system_id"])
                    if e["type"] == "rai.control.evaluated"}
        assert verdicts and set(verdicts.values()) <= {"pass", "not_applicable"}, verdicts


def test_the_recorder_files_segments_under_the_sections_they_back(reports):
    """The index record the recorder registers for a segment lists the sections its events back."""
    from rai_events.recorder.recorder import Recorder
    report, workdir = reports["e2e_credit_scoring"]
    backed = set()
    manifests = list((workdir / "evidence" / "objects").rglob("*.manifest.json"))
    assert manifests
    for f in manifests:
        backed |= set(Recorder._segment_record(json.loads(f.read_text()), "0" * 64)["evidence_sections"])
    assert {s for s, ids in report["links"].items() if ids} - {"controls", "evaluation"} <= backed


def test_the_request_ids_the_callers_sent_reach_the_inference_events(reports):
    report, workdir = reports["e2e_support_agent"]
    events = recorded_events(DirStore(workdir / "evidence"), report["system_id"])
    served = {e["data"]["request_id"] for e in events if e["type"] == "rai.inference.served"}
    tools = {e["data"]["request_id"] for e in events if e["type"] == "rai.tool.invoked"}
    assert served == {f"conv-{n}" for n in range(2000, 2004)}
    assert tools <= served
