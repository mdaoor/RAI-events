"""Phase 8: what counts as a breaking schema change (no extras needed)."""
from rai_events.registry.compat import bump, check, narrower

BASE = {"type": "object", "required": ["a"], "additionalProperties": False,
        "properties": {"a": {"type": "string", "maxLength": 50}, "b": {"type": "integer", "minimum": 0},
                       "c": {"enum": ["x", "y"]}, "d": {"type": "array", "items": {"type": "string"}}}}


def edit(**changes):
    import copy
    s = copy.deepcopy(BASE)
    for path, value in changes.items():
        node = s
        *head, last = path.split("__")
        for k in head:
            node = node[k]
        if value is None:
            node.pop(last)
        else:
            node[last] = value
    return s


def test_same_schema_is_compatible():
    assert check(BASE, BASE) == []


def test_adding_an_optional_property_is_allowed():
    s = edit(properties__e={"type": "string"})
    assert check(BASE, s) == []


def test_new_required_property_breaks_backward():
    assert check(BASE, edit(required=["a", "b"]))


def test_tightening_limits_breaks_and_loosening_does_not():
    assert check(BASE, edit(properties__a__maxLength=10))
    assert check(BASE, edit(properties__b__minimum=5))
    assert check(BASE, edit(properties__a__maxLength=100)) == []
    assert check(BASE, edit(properties__b__minimum=None)) == []


def test_enum_and_type_changes():
    assert check(BASE, edit(properties__c__enum=["x"]))
    assert check(BASE, edit(properties__c__enum=["x", "y", "z"])) == []
    assert check(BASE, edit(properties__b__type="string"))
    assert check(BASE, edit(properties__b__type=["integer", "null"])) == []


def test_removing_a_property_breaks_only_when_extra_properties_are_refused():
    assert check(BASE, edit(properties__b=None))
    loose = edit(additionalProperties=None)
    assert check(loose, edit(additionalProperties=None, properties__b=None)) == []


def test_nested_items_are_checked():
    assert check(BASE, edit(properties__d__items={"type": "string", "minLength": 3}))


def test_forward_full_and_none():
    tighter = edit(required=["a", "b"])
    assert check(tighter, BASE, "forward")            # old readers would refuse what the new writer may now omit
    assert check(BASE, tighter, "forward") == []
    assert check(BASE, tighter, "full")
    assert check(BASE, tighter, "none") == []


def test_paths_point_at_the_change():
    changes = narrower(BASE, edit(properties__a__maxLength=10))
    assert changes and changes[0].path == "/a"


def test_bump():
    assert bump("1.2.3", breaking=False) == "1.3.0"
    assert bump("1.2.3", breaking=True) == "2.0.0"
