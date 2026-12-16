import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SYS = "3d4505eb-4bd6-44d3-9163-a729ff37f597"


def examples() -> list[dict]:
    md = (ROOT / "docs" / "plan" / "event-examples.md").read_text(encoding="utf-8")
    return [json.loads(block) for block in re.findall(r"```json\n(.*?)```", md, re.S)]


@pytest.fixture
def training_data() -> dict:
    return {"run_id": "r-812", "model": {"name": "credit-gbm", "version": "3.5.0"},
            "metrics": [{"name": "auc", "value": 0.823}], "duration_s": 1260}
