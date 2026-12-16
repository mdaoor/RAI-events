"""Phase 8: the registry store. Done when a breaking edit is refused (build order)."""
import copy

import pytest

pytest.importorskip("sqlalchemy")

from rai_events.registry import People, Person, Registry, RegistryError  # noqa: E402
from rai_events.registry.store import sha256  # noqa: E402
from rai_events.registry.xregistry import export_folder, export_xregistry, import_folder, import_xregistry  # noqa: E402

ANA = Person("ana", {"schema_admin"})
BO = Person("bo", {"schema_approver"})
BOTH = Person("cy", {"schema_admin", "schema_approver"})
READER = Person("gw", {"reader"})


@pytest.fixture
def reg(tmp_path):
    return Registry(f"sqlite:///{tmp_path}/r.db")


def active_type(reg, name="acme.loan.decided"):
    reg.create_type(ANA, name, stage="inference", evidenceclass="inference_sample", description="loan decided")
    reg.decide(ANA, name, "1.0.0", "activate")
    return reg.get_version(name, "1.0.0")["schema"]


def test_seeds_the_package_types_as_protected(reg):
    types = reg.list_types()
    assert len(types) >= 200 and all(t["protected"] and t["status"] == "active" for t in types)
    assert reg.bundle()["types"]["rai.training.completed"]["version"]
    assert Registry(reg.url if hasattr(reg, "url") else str(reg.engine.url)).seed() == 0   # seeding twice adds nothing


def test_rai_namespace_is_reserved_and_names_are_checked(reg):
    with pytest.raises(RegistryError) as e:
        reg.create_type(ANA, "rai.my.type", stage="data", evidenceclass="operational")
    assert e.value.status == 422
    with pytest.raises(RegistryError):
        reg.create_type(ANA, "NoDots", stage="data", evidenceclass="operational")
    with pytest.raises(RegistryError) as e:
        reg.create_type(READER, "acme.x.y", stage="data", evidenceclass="operational")
    assert e.value.status == 403


def test_new_type_is_a_draft_until_activated(reg):
    reg.create_type(ANA, "acme.loan.decided", stage="inference", evidenceclass="inference_sample")
    assert "acme.loan.decided" not in reg.bundle()["types"]
    reg.decide(ANA, "acme.loan.decided", "1.0.0", "activate")
    b = reg.bundle()
    assert b["types"]["acme.loan.decided"]["version"] == "1.0.0"


def test_a_breaking_edit_is_refused(reg):
    """Build order, phase 8: 'A breaking edit is refused'."""
    v1 = active_type(reg)
    s = copy.deepcopy(v1)
    s["required"] = ["request_id"]
    with pytest.raises(RegistryError) as e:
        reg.propose(ANA, "acme.loan.decided", s)
    assert e.value.status == 422 and e.value.kind == "breaking"
    assert any("request_id" in p for p in e.value.problems)
    assert [v["version"] for v in reg.get_type("acme.loan.decided")["versions"]] == ["1.0.0"]


def test_compatible_edit_is_a_minor_version(reg):
    v1 = active_type(reg)
    s = copy.deepcopy(v1)
    s["properties"]["channel"] = {"type": "string"}
    v = reg.propose(ANA, "acme.loan.decided", s, comment="add channel")
    assert v["version"] == "1.1.0" and v["status"] == "draft" and not v["breaking"]
    reg.decide(ANA, "acme.loan.decided", "1.1.0", "activate")
    assert reg.bundle()["types"]["acme.loan.decided"]["version"] == "1.1.0"
    assert reg.get_version("acme.loan.decided", "1.0.0")["status"] == "superseded"


def test_unchanged_and_invalid_edits_are_refused(reg):
    v1 = active_type(reg)
    with pytest.raises(RegistryError) as e:
        reg.propose(ANA, "acme.loan.decided", v1)
    assert e.value.kind == "unchanged"
    with pytest.raises(RegistryError) as e:
        reg.propose(ANA, "acme.loan.decided", {"type": "string"})
    assert e.value.kind == "invalid"


def test_a_major_version_needs_a_second_person(reg):
    v1 = active_type(reg)
    s = copy.deepcopy(v1)
    s["required"] = ["request_id"]
    v = reg.propose(BOTH, "acme.loan.decided", s, major=True)
    assert v["version"] == "2.0.0" and v["breaking"]
    with pytest.raises(RegistryError) as e:
        reg.decide(ANA, "acme.loan.decided", "2.0.0")          # not an approver
    assert e.value.status == 403
    with pytest.raises(RegistryError) as e:
        reg.decide(BOTH, "acme.loan.decided", "2.0.0")         # wrote it
    assert e.value.kind == "separation-of-duties"
    assert reg.decide(BO, "acme.loan.decided", "2.0.0")["status"] == "active"


def test_core_types_need_a_second_person_too(reg):
    t = reg.get_type("rai.training.completed")
    s = copy.deepcopy(t["schema"])
    s["properties"]["note"] = {"type": "string"}
    v = reg.propose(BOTH, "rai.training.completed", s)
    with pytest.raises(RegistryError):
        reg.decide(BOTH, "rai.training.completed", v["version"])
    reg.decide(BO, "rai.training.completed", v["version"])
    assert reg.bundle()["types"]["rai.training.completed"]["version"] == v["version"]


def test_types_are_deprecated_then_retired_never_deleted(reg):
    active_type(reg)
    with pytest.raises(RegistryError):
        reg.delete_type(ANA, "acme.loan.decided")
    with pytest.raises(RegistryError):
        reg.set_status(ANA, "acme.loan.decided", "retired")
    reg.set_status(ANA, "acme.loan.decided", "deprecated")
    assert reg.bundle()["types"]["acme.loan.decided"]["status"] == "deprecated"
    reg.set_status(ANA, "acme.loan.decided", "retired")
    assert "acme.loan.decided" not in reg.bundle()["types"]
    reg.create_type(ANA, "acme.never.used", stage="data", evidenceclass="operational")
    reg.delete_type(ANA, "acme.never.used")


def test_settings_routing_and_compat(reg):
    active_type(reg)
    reg.set_settings(ANA, "acme.loan.decided", routing={"topic": "rai.events.loans", "sampling": "0.1"})
    assert reg.bundle()["types"]["acme.loan.decided"]["routing"] == {"topic": "rai.events.loans", "sampling": 0.1}
    with pytest.raises(RegistryError):
        reg.set_settings(ANA, "acme.loan.decided", compat_mode="none")     # loosening is an approver's call
    reg.set_settings(BO, "acme.loan.decided", compat_mode="none")
    reg.create_type(ANA, "acme.data.loaded", stage="data", evidenceclass="operational")
    with pytest.raises(RegistryError):
        reg.set_settings(ANA, "acme.data.loaded", routing={"sampling": 0.5})   # evidence is kept whole


def test_mappings_and_history(reg):
    active_type(reg)
    m = reg.add_mapping(ANA, "acme.loan.decided", "/outcome_band", handover="monitoring.outcomes")
    assert reg.get_type("acme.loan.decided")["mappings"][0]["id"] == m["id"]
    with pytest.raises(RegistryError):
        reg.add_mapping(ANA, "acme.loan.decided", "/x")
    reg.remove_mapping(ANA, "acme.loan.decided", m["id"])
    actions = [h["action"] for h in reg.get_type("acme.loan.decided")["history"]]
    assert {"type.created", "version.activated", "mapping.added", "mapping.removed"} <= set(actions)


def test_bundle_version_changes_with_content(reg):
    before = reg.bundle()["version"]
    active_type(reg)
    assert reg.bundle()["version"] != before


def test_producers_keep_only_the_hash(reg):
    view, token = reg.create_producer(ANA, "loan-api", sources=["*"], types=["acme.*"], systems=["SYS-A"])
    assert token.startswith("rep_") and token not in str(reg.producers_bundle())
    p = reg.producers_bundle()["producers"][0]
    assert p["token_sha256"] == sha256(token) and p["systems"] == ["sys-a"]
    reg.revoke_producer(ANA, "loan-api")
    assert reg.producers_bundle()["producers"] == []
    with pytest.raises(RegistryError):
        reg.create_producer(ANA, "x", sources=["*"], types=[], systems=["*"])


def test_people_map_server_roles(tmp_path):
    ppl = People({"people": [{"name": "ana", "token_sha256": sha256("t1"), "roles": ["admin"]},
                             {"name": "gw", "token_sha256": sha256("t2"), "roles": ["service"]}]})
    assert ppl.authenticate("t1").roles == {"schema_admin", "schema_approver"}
    assert ppl.authenticate("t2").roles == {"reader"}
    assert ppl.authenticate("nope") is None and ppl.authenticate("") is None


def test_xregistry_round_trip(reg, tmp_path):
    active_type(reg)
    doc = export_xregistry(reg)
    groups = doc["schemagroups"]
    entry = groups["inference"]["schemas"]["acme.loan.decided"]
    assert entry["format"] == "JsonSchema/draft/2020-12"
    assert doc["messagegroups"]["inference"]["messages"]["acme.loan.decided"]["envelope"] == "CloudEvents/1.0"

    other = Registry(f"sqlite:///{tmp_path}/other.db")
    report = import_xregistry(other, ANA, doc)
    assert "acme.loan.decided" in report["types_created"]
    assert other.get_type("acme.loan.decided")["status"] == "draft"          # imports never activate
    again = import_xregistry(reg, ANA, doc)
    assert "acme.loan.decided" in again["unchanged"] and not again["refused"]


def test_folder_round_trip(reg, tmp_path):
    active_type(reg)
    n = export_folder(reg, tmp_path / "out")
    assert n == len(reg.bundle()["types"])
    report = import_folder(reg, ANA, tmp_path / "out")
    assert not report["drafts"] and not report["refused"]
