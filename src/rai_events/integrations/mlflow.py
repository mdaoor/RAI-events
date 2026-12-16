"""MLflow runs as RAI events (events.md part 6, experiment, training and evaluation).

    import mlflow
    from rai_events.integrations.mlflow import MlflowEvents

    ml = MlflowEvents(rai)
    with mlflow.start_run() as run:
        ml.training_started(run, datasets=[train_ref])
        ...                                   # fit, log metrics and the model as usual
    run = mlflow.get_run(run.info.run_id)     # the finished run, with its metrics
    model = ml.training_completed(run, model_name="credit-gbm")
    ml.model_registered(run, model, datasets=[train_ref], signature=signature, stage="Staging")

The MLflow objects are read by duck typing (``run.info.run_id``, ``run.data.metrics``, ``run.data.params``,
``model_version.version``), so this module needs no MLflow installed and works on a run read back from the
tracking server. Model references point back to the registry as ``mlflow://models/<name>/<version>``.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from ..blocks import CodeRef, DatasetRef, EvidenceRef, GroupMetric, Metric, ModelRef, to_jsonable
from ..ids import sha256_hex

__all__ = ["MlflowEvents", "model_ref", "metrics_of"]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _info(run: Any) -> Any:
    return _get(run, "info", run)


def _data(run: Any) -> Any:
    return _get(run, "data", {})


def model_ref(name: str, version: Any = None, *, run_id: str | None = None) -> ModelRef:
    """A ModelRef that points at the MLflow registry (or at the run's model when it is not registered yet)."""
    if version is not None:
        uri = f"mlflow://models/{name}/{version}"
    elif run_id:
        uri = f"mlflow://runs/{run_id}/model"
    else:
        uri = f"mlflow://models/{name}"
    return ModelRef(name, None if version is None else str(version), registry_uri=uri)


def metrics_of(run: Any, thresholds: Mapping[str, tuple[float, str]] | None = None,
               only: Iterable[str] | None = None, names: Mapping[str, str] | None = None) -> list[Metric]:
    """The run's metrics as Metric blocks; ``thresholds`` is ``{name: (threshold, "higher"|"lower")}``.
    ``names`` renames MLflow's metric keys to the names the handover's metrics table uses (``{"auc": "AUC"}``),
    so a control can match the observed value to the handover's threshold."""
    rename = dict(names or {})
    metrics = dict(_get(_data(run), "metrics", {}) or {})
    names = list(only) if only is not None else sorted(metrics)
    out = []
    for name in names:
        if name not in metrics:
            continue
        value = metrics[name]
        if thresholds and name in thresholds:
            limit, direction = thresholds[name]
            passed = value >= limit if direction == "higher" else value <= limit
            out.append(Metric(rename.get(name, name), value, threshold=limit, direction=direction,  # type: ignore[arg-type]
                              passed=passed))
        else:
            out.append(Metric(rename.get(name, name), value))
    return out


class MlflowEvents:
    """Emits the lifecycle events of MLflow runs through a :class:`rai_events.RaiEvents`."""

    def __init__(self, rai: Any, *, code: CodeRef | None = None) -> None:
        self.rai = rai
        self.code = code

    def _code(self, run: Any) -> CodeRef:
        if self.code is not None:
            return self.code
        tags = dict(_get(_data(run), "tags", {}) or {})
        repo = tags.get("mlflow.source.git.repoURL")
        commit = tags.get("mlflow.source.git.commit")
        path = tags.get("mlflow.source.name") or "unknown"
        return CodeRef(repo=repo, commit=commit, path=path) if repo else CodeRef(path=path)

    def experiment_started(self, experiment_id: str, objective: str, owner: str,
                           datasets: Iterable[DatasetRef] = ()) -> str:
        return self.rai.emit("rai.experiment.started", {"experiment_id": str(experiment_id), "objective": objective,
                                                         "owner": owner, "datasets": list(datasets)})

    def experiment_completed(self, experiment_id: str, outcome: str, candidate: ModelRef,
                             metrics: Iterable[Metric] = ()) -> str:
        return self.rai.emit("rai.experiment.completed", {"experiment_id": str(experiment_id), "outcome": outcome,
                                                           "metrics": list(metrics), "candidate": candidate})

    def training_started(self, run: Any, datasets: Iterable[DatasetRef] = ()) -> str:
        info = _info(run)
        params = dict(_get(_data(run), "params", {}) or {})
        return self.rai.emit("rai.training.started", {
            "run_id": str(_get(info, "run_id")), "code": self._code(run), "datasets": list(datasets),
            "params_sha256": sha256_hex(params)})

    def training_completed(self, run: Any, *, model_name: str, thresholds: Mapping[str, tuple[float, str]] | None = None,
                           accelerator_hours: float | None = None) -> ModelRef:
        """``rai.training.completed`` for a finished run; returns the ModelRef it names (the run's model)."""
        info = _info(run)
        run_id = str(_get(info, "run_id"))
        start, end = _get(info, "start_time"), _get(info, "end_time")
        duration = max(0.0, (end - start) / 1000) if start and end else 0.0
        model = model_ref(model_name, run_id=run_id)
        compute = {"accelerator_hours": accelerator_hours} if accelerator_hours is not None else {}
        self.rai.emit("rai.training.completed", {"run_id": run_id, "model": model,
                                                  "metrics": metrics_of(run, thresholds), "duration_s": duration,
                                                  "compute": compute})
        return model

    def model_registered(self, run: Any, model_version: Any, *, datasets: Iterable[DatasetRef] = (),
                         signature: Any = None, stage: str | None = None, name: str | None = None) -> ModelRef:
        """``rai.model.registered`` for an MLflow ModelVersion (``.name``, ``.version``, ``.current_stage``)."""
        name = name or _get(model_version, "name")
        version = _get(model_version, "version", model_version if isinstance(model_version, (str, int)) else None)
        model = model_ref(str(name), version)
        self.rai.emit("rai.model.registered", {
            "model": model, "run_id": str(_get(_info(run), "run_id")), "datasets": list(datasets),
            "signature": signature if signature is not None else {},
            "stage": stage or _get(model_version, "current_stage") or "None"})
        return model

    def evaluation_completed(self, run: Any, target: ModelRef, *, datasets: Iterable[DatasetRef],
                             thresholds: Mapping[str, tuple[float, str]],
                             fairness: Iterable[GroupMetric] = (), independence: str = "same team",
                             report: EvidenceRef | Mapping[str, Any] | None = None,
                             names: Mapping[str, str] | None = None) -> bool:
        """``rai.evaluation.completed`` from an evaluation run (``mlflow.evaluate`` logs its metrics on one).
        Passes when every thresholded metric and every fairness metric passes. ``names`` maps MLflow's metric keys
        to the handover's metric names."""
        metrics = metrics_of(run, thresholds, only=list(thresholds), names=names)
        fair = list(fairness)
        passed = all(m.passed for m in metrics) and all(g.passed is not False for g in fair) and \
            len(metrics) == len(thresholds)
        run_id = str(_get(_info(run), "run_id"))
        self.rai.emit("rai.evaluation.completed", {
            "eval_id": run_id, "target": target, "datasets": list(datasets), "metrics": metrics, "fairness": fair,
            "passed": passed, "independence": independence,
            "report": report or {"uri": f"mlflow://runs/{run_id}/artifacts/eval", "sha256": sha256_hex(to_jsonable(metrics))}})
        return passed
