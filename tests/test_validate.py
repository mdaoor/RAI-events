import pytest

from rai_events.validate import SchemaError, Validator


def errs(schema, value, store=None):
    return [str(p) for p in Validator(schema, store).errors(value)]


def test_types_and_required():
    s = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}, "b": {"type": ["string", "null"]}},
         "additionalProperties": False}
    assert errs(s, {"a": 1, "b": None}) == []
    assert errs(s, {"a": True}) != []
    assert any("required" in e for e in errs(s, {}))
    assert any("/c" in e for e in errs(s, {"a": 1, "c": 2}))
    assert errs({"type": "number"}, 1) == [] and errs({"type": "integer"}, 1.0) == []


def test_strings_numbers_arrays():
    assert errs({"type": "string", "minLength": 2, "pattern": "^a"}, "ab") == []
    assert len(errs({"type": "string", "minLength": 2, "pattern": "^a"}, "b")) == 2
    assert errs({"minimum": 0, "exclusiveMaximum": 1}, 1) != []
    assert errs({"type": "array", "items": {"type": "string"}, "minItems": 1, "uniqueItems": True}, ["a", "a"]) != []
    assert errs({"enum": ["x", 1]}, "y") != [] and errs({"const": 1}, 1.0) == []


def test_combinators_and_formats():
    s = {"anyOf": [{"required": ["a"]}, {"required": ["b"]}]}
    assert errs(s, {"b": 1}) == [] and errs(s, {}) != []
    assert errs({"oneOf": [{"type": "integer"}, {"type": "number"}]}, 1) != []   # matches both
    assert errs({"not": {"type": "string"}}, 1) == []
    assert errs({"format": "date-time"}, "2026-12-01T09:12:00Z") == []
    assert errs({"format": "date-time"}, "2026-13-01T09:12:00Z") != []
    assert errs({"format": "date"}, "2026-02-30") != []
    assert errs({"format": "uuid"}, "not-a-uuid") != []


def test_refs_local_and_store():
    blocks = {"$id": "rai:schema:blocks:1.0.0", "$defs": {"N": {"type": "string", "minLength": 1}}}
    s = {"properties": {"n": {"$ref": "rai:schema:blocks:1.0.0#/$defs/N"}, "m": {"$ref": "#/$defs/M"}},
         "$defs": {"M": {"type": "integer"}}}
    store = {blocks["$id"]: blocks}
    assert errs(s, {"n": "x", "m": 1}, store) == []
    assert len(errs(s, {"n": "", "m": "x"}, store)) == 2


def test_unsupported_keyword_is_refused():
    with pytest.raises(SchemaError):
        Validator({"if": {"type": "string"}})
    with pytest.raises(SchemaError):
        Validator({"format": "email"})
    Validator({"x-stage": "data", "title": "ok"})   # annotations are fine
