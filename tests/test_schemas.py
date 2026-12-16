import importlib.util
from importlib import resources

import pytest

from conftest import ROOT, SYS, examples
from rai_events.envelope import STAGES, EVIDENCE_CLASSES, SchemaStore, check, complete, make_event, store


def test_catalog_has_every_type_from_the_plan():
    s = store()
    assert len(s.types()) == 234
    statuses = [s.info(t)["status"] for t in s.types()]
    assert statuses.count("E") == 28 and statuses.count("N") == 206
    for t in s.types():
        info = s.info(t)
        assert info["stage"] in STAGES and info["evidenceclass"] in EVIDENCE_CLASSES, t


def test_every_schema_compiles():
    s = store()
    for t in s.types():
        s.validator(f"rai:schema:{t}:1.0.0")


def test_shipped_schemas_match_events_md():
    """The schemas in the package (installed or not) are exactly what the generator makes from events.md."""
    spec = importlib.util.spec_from_file_location("gen_schemas", ROOT / "tools" / "gen_schemas.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    expected = gen.build((ROOT / "docs" / "plan" / "events.md").read_text(encoding="utf-8"))
    shipped = resources.files("rai_events") / "schemas"
    for rel, text in expected.items():
        assert (shipped / rel).read_text(encoding="utf-8") == text, rel
    assert len(list((shipped / "types").iterdir())) == len(expected) - 1


@pytest.mark.parametrize("event", examples(), ids=lambda e: e["type"])
def test_every_example_validates(event):
    assert [str(p) for p in check(complete(event))] == []


def test_examples_cover_every_lifecycle_stage_group():
    stages = {complete(e)["stage"] for e in examples()}
    assert {"usecase", "experiment", "data", "training", "evaluation", "governance", "release", "inference",
            "monitoring", "incident", "retirement"} <= stages


def test_bad_events_are_caught():
    good = make_event("rai.training.completed", {"run_id": "r", "model": {"name": "m"}, "metrics": [],
                                                 "duration_s": 1, "compute": {}}, source="/ci/x", env="prod", systemid=SYS)
    assert check(good) == []
    cases = {
        "id": {**good, "id": "nope"},
        "source": {**good, "source": "no-slash"},
        "env": {**good, "env": "qa"},
        "restricted": {**good, "sensitivity": "restricted"},
        "stage": {**good, "stage": "inference"},
        "dataschema": {**good, "dataschema": "rai:schema:rai.other.thing:1.0.0"},
        "time": {**good, "time": "2026-12-01 09:00"},
        "data": {**good, "data": {"run_id": "r"}},
        "metric": {**good, "data": {**good["data"], "metrics": [{"name": "auc", "value": "high"}]}},
        "unknown type": {**good, "type": "rai.nothing.here"},
        "extension name": {**good, "Bad_Name": 1},
    }
    for name, event in cases.items():
        assert check(event), name


def test_company_types_register_but_not_in_rai_namespace():
    s = SchemaStore()
    schema = {"$id": "rai:schema:acme.pricing.reviewed:1.0.0", "type": "object", "required": ["owner"],
              "x-stage": "governance", "x-evidenceclass": "governance"}
    s.register(schema)
    e = complete({"id": "0193c0de-4f2a-7c11-9a10-6e2f0b1d2a01", "source": "/acme/pricing",
                  "type": "acme.pricing.reviewed", "time": "2026-12-01T09:12:00Z", "env": "prod",
                  "sensitivity": "internal", "data": {"owner": "x"}}, s)
    assert check(e, s) == []
    assert check({**e, "data": {}}, s)
    with pytest.raises(ValueError):
        s.register({**schema, "$id": "rai:schema:rai.pricing.reviewed:1.0.0"})


def test_blocks_turn_into_valid_data():
    from rai_events.blocks import ArtifactRef, EvidenceRef, Metric, ModelRef, to_jsonable
    data = to_jsonable({"run_id": "r-1", "model": ModelRef("credit-gbm", "3.5.0",
                        artifact=ArtifactRef("s3://m/model.pkl", "a" * 64)),
                        "metrics": [Metric("auc", 0.82, threshold=0.8, direction="higher", passed=True)],
                        "duration_s": 3, "compute": {"accelerator_hours": 0}})
    e = make_event("rai.training.completed", data, source="/ci/x", env="dev")
    assert check(e) == []
    with pytest.raises(ValueError):
        EvidenceRef()
