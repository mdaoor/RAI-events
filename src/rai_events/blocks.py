"""Typed shared blocks (events.md 1). Each one turns into the plain dict its schema in blocks.schema.json expects.

    from rai_events.blocks import Metric, DatasetRef
    data = {"metrics": [Metric("auc", 0.82, threshold=0.8, direction="higher", passed=True)],
            "dataset": DatasetRef("credit_features", version="snap-8812")}

The SDK accepts blocks anywhere in `data`; `to_jsonable` turns them into dicts before the event is checked.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = ["ArtifactRef", "ContractRef", "DatasetRef", "ModelRef", "ConfigComponent", "ConfigRef", "CodeRef", "Metric",
           "GroupMetric", "Finding", "Actor", "EvidenceRef", "InputPathRef", "to_jsonable"]


class _Block:
    def to_dict(self) -> dict[str, Any]:
        return {f.name: to_jsonable(getattr(self, f.name)) for f in dataclasses.fields(self)  # type: ignore[arg-type]
                if getattr(self, f.name) is not None and getattr(self, f.name) != []}


def to_jsonable(value: Any) -> Any:
    if isinstance(value, _Block):
        return value.to_dict()
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    return value


@dataclass
class ArtifactRef(_Block):
    uri: str
    sha256: str
    size: int | None = None
    media_type: str | None = None
    version: str | None = None


@dataclass
class ContractRef(_Block):
    name: str
    version: str


@dataclass
class DatasetRef(_Block):
    name: str
    uri: str | None = None
    version: str | None = None
    contract: ContractRef | None = None
    data_class: str | None = None
    rows: int | None = None


@dataclass
class ModelRef(_Block):
    name: str
    version: str | None = None
    registry_uri: str | None = None
    artifact: ArtifactRef | None = None
    provider: str | None = None
    model_name: str | None = None


@dataclass
class ConfigComponent(_Block):
    component: str
    version: str | None = None
    sha256: str = ""    # "" for a component with no content of its own, such as a vendor model name


@dataclass
class ConfigRef(_Block):
    config_sha256: str
    components: list[ConfigComponent] = field(default_factory=list)
    git_commit: str | None = None


@dataclass
class CodeRef(_Block):
    repo: str | None = None
    commit: str | None = None
    path: str | None = None
    ci_run_url: str | None = None

    def __post_init__(self) -> None:
        if not (self.repo or self.path):
            raise ValueError("CodeRef needs repo or path")


@dataclass
class Metric(_Block):
    name: str
    value: float | int
    threshold: float | int | None = None
    direction: Literal["higher", "lower"] | None = None
    passed: bool | None = None
    dataset: str | None = None


@dataclass
class GroupMetric(_Block):
    name: str
    group: str
    value: float | int
    threshold: float | int | None = None
    direction: Literal["higher", "lower"] | None = None
    passed: bool | None = None
    dataset: str | None = None


@dataclass
class Finding(_Block):
    id: str
    severity: str
    title: str | None = None
    reference: str | None = None


@dataclass
class Actor(_Block):
    kind: Literal["person", "service", "agent"]
    id: str


@dataclass
class EvidenceRef(_Block):
    evidence_id: str | None = None
    uri: str | None = None
    sha256: str | None = None

    def __post_init__(self) -> None:
        if not (self.evidence_id or (self.uri and self.sha256)):
            raise ValueError("EvidenceRef needs evidence_id, or uri and sha256")


@dataclass
class InputPathRef(_Block):
    path: str
    expected: Any = None
