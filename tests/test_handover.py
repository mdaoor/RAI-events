"""The handover classes: loading, writing back, paths, cover codes, diff and the generator. Runs without ai-handover;
the expected results in tests/data/handover were made by ai-handover itself (tools/make_handover_fixtures.py)."""
from __future__ import annotations

import dataclasses
import json
import sys
from datetime import date
from decimal import Decimal
from importlib import resources
from pathlib import Path

import pytest

from rai_events.cli import main
from rai_events.handover import (DESIGN_VERSION, Handover, HandoverError, InputPath, JsonText, Markdown, SystemId, Url,
                                 diff)
from rai_events.handover import codegen
from rai_events.handover import v3_10 as model

DATA = Path(__file__).parent / "data" / "handover"
CASES = sorted(p.stem for p in DATA.glob("*.json") if p.stem != "diffs")
NOW = "2026-12-16T00:00:00Z"


def case(name: str) -> dict:
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def load(name: str) -> Handover:
    return Handover.from_doc(case(name)["input"])


def expected(name: str, h: Handover) -> dict:
    c = case(name)
    text = json.dumps(c["expected"])
    if c["generated_system_id"]:
        text = text.replace(c["generated_system_id"], h.system_id)
    return json.loads(text)


# --------------------------------------------------------------------------- shape
def test_counts_match_the_plan():
    tables = [f for f in Handover.inputs() if f.type == "table"]
    assert DESIGN_VERSION == "3.10.0"
    assert len(Handover.SECTIONS) == 38
    assert sum(1 for _ in Handover.inputs()) == 270
    assert len(tables) == 31
    assert sum(len(f.raw["columns"]) for f in tables) == 255            # handover-inputs.md counts the project_id column too
    assert sum(len(f.columns) for f in tables) == 254
    assert model.RegulatorySection.spec("fria_elements").req_if == ("fria", "Yes")


def test_class_names_follow_the_plan():
    assert Handover.section_spec("purpose").cls is model.PurposeSection
    assert Handover.spec("purpose.intended_uses").model is model.PurposeIntendedUsesRow
    assert Handover.spec("project.lifecycle_stage").enum is model.ProjectLifecycleStage
    assert model.ProjectLifecycleStage("design") is model.ProjectLifecycleStage.DESIGN
    chains = [c for f in Handover.inputs() if f.type == "table" for c in f.columns if c.type == "chain"]
    assert chains and all(c.model.__name__.endswith("Step") and c.columns for c in chains)


def test_every_input_has_its_cover_list():
    for f in Handover.inputs():
        assert f.cover, f.path
        for c in f.columns if f.type == "table" else ():               # a contract's inputs share one spec; the cover is on the field
            assert c.cover, (f.path, c.id)


# --------------------------------------------------------------------------- loading and writing
@pytest.mark.parametrize("name", CASES)
def test_loads_and_writes_what_ai_handover_writes(name):
    h = load(name)
    doc = h.to_doc(now=NOW)
    want = expected(name, h)
    assert doc["sections"] == want["sections"]
    assert doc.get("unmapped") == want["unmapped"]
    assert doc["metadata"]["design"]["version"] == DESIGN_VERSION


@pytest.mark.parametrize("name", CASES)
def test_round_trip(name):
    h = load(name)
    doc = h.to_doc(now=NOW)
    again = Handover.from_doc(json.loads(json.dumps(doc)))
    assert again == h
    assert again.to_doc(now=NOW) == doc
    assert Handover.from_json(h.to_json(now=NOW)) == h


def test_sections_that_do_not_apply_are_none():
    ml = load("fill-ml")
    assert ml.form == "ml" and ml.agents is None and ml.tools is None
    assert "agents" in ml.inactive                       # kept, not written
    assert "agents" not in ml.to_doc()["sections"]
    assert load("fill-genai").agents is not None


def test_unknown_inputs_go_to_extras():
    h = load("odd-inputs")
    assert h.project.extras == {"no_such_input": "kept"}
    assert h.extras["no_such_section"] == {"a": 1} and h.extras["older"] == {"q": 2}
    assert sorted(h.metadata["unmapped"]) == ["no_such_section", "project.no_such_input"]


def test_typed_values():
    h = load("fill-ml")
    p = h.project
    assert isinstance(p.system_id, SystemId) and isinstance(p.description, Markdown) and isinstance(p.repo_url, Url)
    assert p.go_live == date(2099, 1, 1)
    assert isinstance(h.regulatory.risk_tier, model.RegulatoryRiskTier)
    numbers = [h.get(f.path) for f in Handover.inputs("ml") if f.type == "number"]
    assert numbers and all(isinstance(n, (int, Decimal)) for n in numbers)
    json_cells = [c for f in Handover.inputs("ml") if f.type == "table" for c in f.columns if c.type == "json"]
    for c in json_cells:
        rows = h.get(InputPath(section=c.section, field=c.table))
        if rows:
            cell = getattr(rows[0], c.attr)
            assert isinstance(cell, JsonText) and isinstance(cell.value, dict)


def test_text_that_does_not_parse_is_kept():
    h = load("odd-inputs")
    assert h.project.go_live == "20/11/2026"
    other = [x for x in h.purpose.pattern if not x.known]
    assert [str(x) for x in other] == ["Something else"]
    assert "Something else" in repr(other[0])
    bad = load("fill-ml-bad")
    assert bad.regulatory.risk_tier.known is False and bad.regulatory.risk_tier == "zzz"


def test_setting_values_then_writing():
    h = Handover.blank("ml")
    h.project.name = "Credit scoring"
    h.project.go_live = date(2027, 1, 2)
    h.regulatory.risk_tier = model.RegulatoryRiskTier.HIGH
    h.regulatory.frameworks = (list(model.RegulatoryFrameworks)[0],)
    num = next(f for f in Handover.inputs("ml") if f.type == "number")
    setattr(h.section(num.section), num.attr, Decimal("12.50"))
    doc = h.to_doc(now=NOW)
    assert doc["sections"]["project"]["name"] == "Credit scoring"
    assert doc["sections"]["project"]["go_live"] == "2027-01-02"
    assert doc["sections"]["regulatory"]["risk_tier"] == "high"
    assert doc["sections"][num.section][num.id] == "12.50"
    assert doc["sections"]["regulatory"]["frameworks"] == [list(model.RegulatoryFrameworks)[0].value]
    assert Handover.from_doc(doc) == h


def test_blank_uses_the_form_defaults():
    ml, genai = Handover.blank("ml"), Handover.blank("genai")
    assert ml.risks.risks[0].id == "risk-unfair-outcomes"
    assert genai.risks.risks[0].id == "risk-prompt-injection"
    assert ml.system_id != genai.system_id


def test_invalid_system_id_is_replaced_like_ai_handover():
    h = load("fill-ml-bad")
    assert h.metadata["system_id_replaced"] == "not-a-uuid"
    assert len(h.system_id) == 36


def test_not_a_handover():
    with pytest.raises(HandoverError):
        Handover.from_doc(["not", "a", "doc"])


def test_old_files_need_ai_handover(monkeypatch):
    monkeypatch.setitem(sys.modules, "ai_handover", None)
    with pytest.raises(HandoverError, match="ai-handover"):
        Handover.from_doc({"kind": "AIProjectHandover", "part_a_intake": {}})
    with pytest.raises(HandoverError, match="ai-handover"):
        load("fill-ml").problems()


def test_yaml_reader_accepts_json(tmp_path):
    h = load("fill-genai")
    path = tmp_path / "x.handover.json"
    path.write_text(h.to_json(now=NOW), encoding="utf-8")
    assert Handover.from_yaml(path) == h
    assert Handover.from_yaml(str(path)) == h
    assert Handover.from_yaml(h.to_json(now=NOW)) == h


# --------------------------------------------------------------------------- paths and cover codes
def test_input_paths():
    p = InputPath("error_catalogue.errors[2].escalation[1].team")
    assert (p.section, p.field, p.row, p.column, p.step, p.step_column) == ("error_catalogue", "errors", 2, "escalation", 1, "team")
    assert str(p) == "error_catalogue.errors[2].escalation[1].team"
    assert InputPath("a.b") == "a.b" and InputPath("a.b") == InputPath(section="a", field="b")
    assert str(InputPath("a.b[3]")) == "a.b[3]"
    assert p.field_path == InputPath("error_catalogue.errors")
    for bad in ("a", "a[1].b", "a.b.c", "a.b[1].c.d", "a.b[1].c[2].d[3]", "a..b"):
        with pytest.raises(HandoverError):
            InputPath(bad)


def test_get_by_path():
    h = load("fill-genai")
    assert h.get("project.system_id") == h.system_id
    assert h.get(InputPath("risks.risks[0].title")) == h.risks.risks[0].title
    chain = next(c for f in Handover.inputs("genai") if f.type == "table" for c in f.columns if c.type == "chain"
                 and h.get(InputPath(section=c.section, field=c.table)))
    step_col = chain.columns[0]
    path = InputPath(section=chain.section, field=chain.table, row=0, column=chain.id, step=0, step_column=step_col.id)
    assert h.get(path) == getattr(getattr(h.get(InputPath(section=chain.section, field=chain.table))[0], chain.attr)[0], step_col.attr)
    assert Handover.spec(path) is step_col
    assert load("fill-ml").get("agents.agents") is None
    with pytest.raises(HandoverError):
        h.get("risks.risks[999].title")
    with pytest.raises(HandoverError):
        h.get("no_such.section")


def test_covering():
    h = load("fill-ml")
    art27 = h.covering("AIA 27")
    assert InputPath("regulatory.fria_elements") in art27
    for p in art27:
        assert any(c == "AIA 27" or c.startswith("AIA 27(") for c in Handover.spec(p).cover)
    assert not any(c.startswith("AIA 270") for p in h.covering("AIA 27") for c in Handover.spec(p).cover)
    assert h.covering("MAP 5.1") == h.covering("NIST MAP 5.1") != []
    assert h.covering("ISO A.5.4") == h.covering("ISO 42001 A.5.4") != []
    assert set(Handover.covering_paths("AIA 50")) >= set(load("fill-genai").covering("AIA 50"))


# --------------------------------------------------------------------------- diff
@pytest.mark.parametrize("item", json.loads((DATA / "diffs.json").read_text(encoding="utf-8")),
                         ids=lambda d: f"{d['old']}->{d['new']}")
def test_diff_matches_ai_handover_changed_fields(item):
    old, new = load(item["old"]), load(item["new"])
    got = sorted(str(p) for paths in diff(old, new).values() for p in paths)
    assert got == item["changed"]


def test_diff_cells():
    old = load("built-genai")
    new = Handover.from_doc(old.to_doc())
    assert diff(old, new) == {}
    rows = list(new.risks.risks)
    rows[1] = dataclasses.replace(rows[1], title="Changed title")
    new.risks.risks = tuple(rows) + (model.RisksRisksRow(id="risk-new", title="New"),)
    assert diff(old, new) == {"risks": [InputPath("risks.risks")]}
    assert diff(old, new, cells=True) == {"risks": [InputPath("risks.risks[1].title"), InputPath(f"risks.risks[{len(rows)}]")]}


# --------------------------------------------------------------------------- generator
def _package_files() -> dict[str, str]:
    pkg = resources.files("rai_events.handover.v3_10")
    return {name: pkg.joinpath(name).read_text(encoding="utf-8") for name in ("__init__.py", "enums.py", "rows.py", "sections.py", "design.json")}


def test_generated_classes_match_the_design():
    files = _package_files()
    assert codegen.generate(json.loads(files["design.json"])) == files


def test_trim_is_stable():
    design = json.loads(_package_files()["design.json"])
    assert codegen.trim(design) == design
    assert "help" not in json.dumps(design["sections"][0]["fields"][0])


def test_codegen_cli_check(tmp_path, capsys):
    out = tmp_path / "v3_10"
    for name, text in _package_files().items():
        out.mkdir(exist_ok=True)
        (out / name).write_text(text, encoding="utf-8")
    design = out / "design.json"
    assert main(["codegen", "handover", "--design", str(design), "--out", str(out), "--check"]) == 0
    (out / "enums.py").write_text("# edited\n", encoding="utf-8")
    assert main(["codegen", "handover", "--design", str(design), "--out", str(out), "--check"]) == 1
    assert "stale" in capsys.readouterr().err
    assert main(["codegen", "handover", "--design", str(design), "--out", str(out)]) == 0
    assert main(["codegen", "handover", "--design", str(design), "--out", str(out), "--check"]) == 0
    assert main(["codegen", "handover", "--design", str(tmp_path / "missing.json"), "--out", str(out)]) == 2


def test_codegen_refuses_clashing_names():
    design = json.loads(_package_files()["design.json"])
    design["sections"].append(dict(design["sections"][0], id="project_"))     # camel case gives ProjectSection again
    with pytest.raises(codegen.CodegenError):
        codegen.generate(design)
