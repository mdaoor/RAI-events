"""Live comparison with ai-handover, where it is installed: the same sections, the same problems, the same gate status
and the same changed inputs, for the handovers ai-handover's own tests use. Set AI_HANDOVER_TESTS to ai-handover's
tests folder (for fill.py) and AI_HANDOVER_FIXTURES to extra handover YAML files (os.pathsep separated)."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import pytest

core = pytest.importorskip("ai_handover.core")

from rai_events.handover import DESIGN_VERSION, Handover, diff  # noqa: E402

DESIGN = core.load_design()
if DESIGN["design"]["version"] != DESIGN_VERSION:
    pytest.skip(f"ai-handover has design {DESIGN['design']['version']}, the classes are {DESIGN_VERSION}", allow_module_level=True)

NOW, TODAY = "2026-12-16T00:00:00Z", "2026-12-16"


def _fill():
    folder = os.environ.get("AI_HANDOVER_TESTS")
    if not folder:
        pytest.skip("set AI_HANDOVER_TESTS to ai-handover's tests folder")
    sys.path.insert(0, folder)
    from fill import fill
    return fill


def _docs() -> dict[str, dict]:
    fill = _fill()
    docs = {}
    for form in ("ml", "genai"):
        for bad in (False, True):
            values = fill(DESIGN, form, bad)["values"]
            raw = {"apiVersion": core.API, "kind": "Handover", "metadata": {"form": form}, "sections": values}
            docs[f"fill-{form}-{bad}"] = raw
            docs[f"built-{form}-{bad}"] = core.build_doc(core.state_from_doc(copy.deepcopy(raw), DESIGN)[0], DESIGN, NOW)
    for i, starter in enumerate(DESIGN.get("starters", [])):
        state = core.from_starter(starter, DESIGN)
        docs[f"starter-{i}"] = core.build_doc(state, DESIGN, NOW)
        docs[f"starter-doc-{i}"] = core.starter_doc(state, DESIGN)
    for form in DESIGN["forms"]:
        docs[f"blank-{form}"] = core.build_doc(core.blank_state(DESIGN, form), DESIGN, NOW)
    for path in filter(None, os.environ.get("AI_HANDOVER_FIXTURES", "").split(os.pathsep)):
        docs[Path(path).name] = core.load_yaml(Path(path).read_text(encoding="utf-8"))
    return docs


@pytest.fixture(scope="module")
def docs():
    return _docs()


def _pair(doc: dict):
    h = Handover.from_doc(copy.deepcopy(doc))
    state, _ = core.state_from_doc(copy.deepcopy(doc), DESIGN)
    state["values"].setdefault("project", {})["system_id"] = h.system_id       # both make a new one when it is invalid
    return h, state


def test_same_sections_status_and_problems(docs):
    for name, doc in docs.items():
        h, state = _pair(doc)
        ref = core.build_doc(state, DESIGN, NOW)
        ours = h.to_doc(now=NOW, status=True)
        assert ours["sections"] == ref["sections"], name
        assert ours.get("unmapped") == ref.get("unmapped"), name
        assert ours["status"] == ref["status"], name
        status = core.validate(state, DESIGN, TODAY)
        want = [(g, m["section"], m["field"], m["problem"]) for g in status for m in status[g]["missing"]]
        got = [(p.gate, p.path.section, p.path.field, p.problem) for p in h.problems(today=TODAY)]
        assert got == want, name
        for gate in core.gates(DESIGN):
            upto = core.gates(DESIGN)[: core.gates(DESIGN).index(gate) + 1]
            assert [(p.gate, str(p.path)) for p in h.problems(gate, TODAY)] == [(g, f"{sec}.{fld}") for g, sec, fld, _ in want if g in upto]
        assert Handover.from_doc(h.to_doc(now=NOW)) == h, name


def test_same_changed_inputs(docs):
    names = list(docs)
    pairs = [(a, b) for a in names for b in names if a != b][:60]
    for a, b in pairs:
        (ha, sa), (hb, sb) = _pair(docs[a]), _pair(docs[b])
        want = sorted(x["key"] for x in core.changed_fields(sa, sb, DESIGN))
        got = sorted(str(p) for paths in diff(ha, hb).values() for p in paths)
        assert got == want, (a, b)


def test_yaml_files_read_the_same(tmp_path, docs):
    for name, doc in docs.items():
        path = tmp_path / f"{len(name)}.yaml"
        path.write_text(core.doc_to_yaml(doc), encoding="utf-8")
        h = Handover.from_yaml(path)
        direct = Handover.from_doc(copy.deepcopy(doc))
        direct.project.system_id = h.project.system_id
        assert h == direct, name
        assert core.load_yaml(h.to_yaml(now=NOW))["sections"] == h.to_doc(now=NOW)["sections"]
