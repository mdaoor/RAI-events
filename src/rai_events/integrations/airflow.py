"""Airflow tasks as RAI events: pipeline steps, datasets and data quality.

    from rai_events.integrations.airflow import AirflowEvents

    af = AirflowEvents(rai)

    @task(on_execute_callback=af.on_start, on_success_callback=af.on_success, on_failure_callback=af.on_failure)
    def build_features():
        ...
        return af.quality(DatasetRef("credit-features", version="2026-12-16"), suite="features.v3",
                          checks_total=42, checks_failed=[], report=report_ref)

``on_start``, ``on_success`` and ``on_failure`` send ``rai.step.started``, ``.completed`` and ``.failed`` for each
task instance, with the DAG and task ids as the step name, so a pipeline run reads as one journey (the DAG run id
is the correlation id). ``quality``, ``dataset`` and ``pii_scan`` send the data events from inside a task.

The task context is read by duck typing (``context["ti"].task_id``, ``.dag_id``, ``.run_id``, ``.try_number``,
``.duration``), so this needs no Airflow installed. Set the source to the DAG, such as ``/airflow/credit-features``.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from ..blocks import DatasetRef, EvidenceRef
from ..ids import derived_id

__all__ = ["AirflowEvents"]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


class AirflowEvents:
    def __init__(self, rai: Any) -> None:
        self.rai = rai

    @staticmethod
    def _ti(context: Mapping[str, Any]) -> Any:
        return context.get("ti") or context.get("task_instance")

    def _step(self, context: Mapping[str, Any]) -> tuple[str, str, dict]:
        ti = self._ti(context)
        dag, task, run = _get(ti, "dag_id"), _get(ti, "task_id"), str(_get(ti, "run_id") or context.get("run_id"))
        tries = str(_get(ti, "try_number", 1))
        step_id = derived_id("airflow", str(dag), run, str(task), tries)
        return step_id, f"{dag}.{task}", {"correlationid": derived_id("airflow", str(dag), run)}

    def on_start(self, context: Mapping[str, Any]) -> None:
        step_id, name, attrs = self._step(context)
        self.rai.emit("rai.step.started", {"step_id": step_id, "name": name}, **attrs)

    def on_success(self, context: Mapping[str, Any]) -> None:
        step_id, name, attrs = self._step(context)
        duration = float(_get(self._ti(context), "duration", 0) or 0)
        self.rai.emit("rai.step.completed", {"step_id": step_id, "name": name, "duration_s": duration}, **attrs)

    def on_failure(self, context: Mapping[str, Any]) -> None:
        step_id, name, attrs = self._step(context)
        duration = float(_get(self._ti(context), "duration", 0) or 0)
        exc = context.get("exception")
        reason = type(exc).__name__ if isinstance(exc, BaseException) else str(exc or "failed")
        self.rai.emit("rai.step.failed", {"step_id": step_id, "name": name, "duration_s": duration,
                                          "reason": reason}, **attrs)

    # -- data events from inside a task
    def dataset(self, dataset: DatasetRef, role: str, licence: str) -> str:
        return self.rai.emit("rai.dataset.registered", {"dataset": dataset, "role": role, "licence": licence})

    def quality(self, dataset: DatasetRef, *, suite: str, checks_total: int, checks_failed: Iterable[str],
                report: EvidenceRef | Mapping[str, Any]) -> bool:
        failed = list(checks_failed)
        self.rai.emit("rai.data_quality.checked", {"dataset": dataset, "suite": suite, "passed": not failed,
                                                    "checks_total": checks_total, "checks_failed": failed,
                                                    "report": report})
        return not failed

    def pii_scan(self, dataset: DatasetRef, *, tool: str, findings_by_kind: Mapping[str, int], action: str) -> str:
        return self.rai.emit("rai.data_pii.scanned", {"dataset": dataset, "tool": tool,
                                                      "findings_by_kind": dict(findings_by_kind), "action": action})

    def bias_examined(self, dataset: DatasetRef, *, attributes: Iterable[str], method: str, findings: str,
                      report: EvidenceRef | Mapping[str, Any]) -> str:
        return self.rai.emit("rai.data_bias.examined", {"dataset": dataset, "attributes_examined": list(attributes),
                                                        "method": method, "findings": findings, "report": report})

    def contract(self, name: str, version: str, path: str, sha256: str, *, breaking: bool = False) -> str:
        return self.rai.emit("rai.contract.published", {"contract": {"name": name, "version": version, "path": path,
                                                                     "sha256": sha256}, "breaking": breaking})
