import json
import time
import uuid

import pytest

from rai_events.ids import canonical_json, derived_id, sha256_hex, uuid7, uuid7_time


def test_uuid7_shape_and_order():
    ids = [uuid7() for _ in range(2000)]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)
    u = uuid.UUID(ids[0])
    assert u.version == 7 and u.variant == uuid.RFC_4122
    assert abs(uuid7_time(ids[0]) - time.time() * 1000) < 5000


def test_derived_id_is_stable():
    a = derived_id("sys", "3.10.0", "regulatory")
    assert a == derived_id("sys", "3.10.0", "regulatory")
    assert a != derived_id("sys", "3.10.0", "data")
    uuid.UUID(a)


def test_canonical_json_rfc8785():
    assert canonical_json({"b": 1, "a": [1.0, 2.5, 1e21, -0.0], "€": "x", "\U0001F600": "y"}) == \
        '{"a":[1,2.5,1e+21,0],"b":1,"€":"x","\U0001F600":"y"}'
    assert canonical_json(1e-7) == "1e-7"
    assert canonical_json(1.2345678901234568e20) == "123456789012345680000"
    with pytest.raises(ValueError):   # an integer JSON cannot hold exactly would hash differently elsewhere
        canonical_json(2**60)
    assert json.loads(canonical_json({"z": None, "y": True})) == {"z": None, "y": True}


def test_sha256_of_value():
    assert sha256_hex({"a": 1}) == sha256_hex({"a": 1.0})
    assert len(sha256_hex("x")) == 64
