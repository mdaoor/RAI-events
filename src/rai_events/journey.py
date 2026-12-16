"""Decorators, steps and controls in code (architecture.md 6.3 and 6.4). `RaiEvents` has every method here.

    @rai.experiment("feature-selection", objective="find a smaller feature set", datasets=[DatasetRef("loans")])
    def try_features(df): ...                       # rai.experiment.started, then .completed or .failed

    @rai.training(model="churn-model")              # rai.training.started, then .completed or .failed
    def train(X, y): return model_ref, {"auc": 0.82}

    with rai.step("redteam", suite="owasp-llm-top10", target=ModelRef("assistant", "2.0")) as s:
        s.result(findings_by_severity={"high": 0}, open_high=0, report=rai.evidence("redteam.html"))

    rai.observe("CTL-FAIR-01", value=0.91)          # rai.control.observed
    @rai.guard("CTL-AUC-MIN", metric="auc")         # observes the returned auc for that control

How a step chooses its event types: a step named after a domain that has typed events (experiment, training,
evaluation, redteam, ...) emits `rai.<name>.started`, `.completed` and `.failed` where the catalog has them, and the
generic `rai.step.*` event where it does not. Its data is the step's attributes, then what the step returned or set
with `result()`.

What the SDK fills in, and what it never invents:

- ids (experiment_id, run_id, eval_id, step_id), timing, the code reference (git repo and commit, file or notebook
  path) and the trace context (traceparent; correlationid is the outermost step, so a whole journey reads as one).
- a few required fields with a value that never overstates: an experiment that does not say `promoted` is `dropped`,
  an evaluation's independence is `self`, an inference response has no explanation, no AI notice and no human review
  unless the decorator says so.
- anything else the schema requires and nobody gave is not made up. The event is held back and a RaiEventsWarning
  names the missing fields; with `strict=True` (or RAI_EVENTS_STRICT=1) it raises EventError instead.

Decorated functions keep their own return value and exceptions: a failure is recorded and raised again unchanged.
Arguments and outputs are never sent; at most their sha256.
"""
from __future__ import annotations

import contextvars
import functools
import getpass
import hashlib
import inspect
import math
import os
import random
import re
import subprocess
import threading
from collections import deque
import time
import warnings
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, TypeVar

from .blocks import (Actor, CodeRef, ConfigRef, ContractRef, DatasetRef, EvidenceRef, GroupMetric, Metric, ModelRef,
                     to_jsonable)
from .envelope import EventError
from .ids import canonical_json, derived_id, uuid7

__all__ = ["Step", "RaiEventsWarning", "JourneyMixin", "current_step", "code_ref", "sha256_of"]

F = TypeVar("F", bound=Callable[..., Any])

_current: contextvars.ContextVar["Step | None"] = contextvars.ContextVar("rai_events_step", default=None)
_last_done: contextvars.ContextVar["str | None"] = contextvars.ContextVar("rai_events_last_done", default=None)
_request: contextvars.ContextVar["str | None"] = contextvars.ContextVar("rai_events_request", default=None)

# the field that carries a step's own id, per domain
ID_FIELD = {"experiment": "experiment_id", "training": "run_id", "evaluation": "eval_id", "step": "step_id"}
# where a returned ModelRef or ConfigRef goes, per domain
RETURNED_REF = {"experiment": "candidate", "training": "model", "evaluation": "target"}


class RaiEventsWarning(UserWarning):
    """An event was held back because the schema needs something the SDK cannot know."""


def current_step() -> "Step | None":
    """The step running in this context, or None."""
    return _current.get()


# ---------------------------------------------------------------------------------------------- helpers
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def sha256_of(value: Any) -> str | None:
    """A sha256 for a value without keeping it: bytes, a file path, a DataFrame or array, or anything JSON can hold.
    None when the value has no stable form."""
    try:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return hashlib.sha256(bytes(value)).hexdigest()
        if isinstance(value, Path) and value.is_file():
            return _file_sha(value)
        mod = type(value).__module__
        if mod.startswith("pandas"):
            import pandas  # noqa: PLC0415  (only when the value already is one)
            hashed = pandas.util.hash_pandas_object(value, index=True)
            return hashlib.sha256(hashed.values.tobytes()).hexdigest()
        if mod.startswith("numpy") and hasattr(value, "tobytes"):
            return hashlib.sha256(value.tobytes()).hexdigest()
        return hashlib.sha256(canonical_json(_jsonable(value)).encode()).hexdigest()
    except Exception:
        return None


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _jsonable(value: Any) -> Any:
    value = to_jsonable(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "item") and callable(value.item):        # numpy scalars
        try:
            return _jsonable(value.item())
        except Exception:
            pass
    raise TypeError(f"{type(value).__name__} is not JSON")


def _safe(value: Any) -> Any:
    """A value fit for an event: as it is when JSON can hold it, otherwise only its type and sha256."""
    try:
        return _jsonable(value)
    except TypeError:
        return {"type": type(value).__name__, "sha256": sha256_of(repr(value).encode())}


def _strip_credentials(url: str) -> str:
    return re.sub(r"^(\w+://)[^/@]*@", r"\1", url.strip())


@functools.lru_cache(maxsize=64)
def _git(cwd: str) -> tuple[str | None, str | None, str | None]:
    """(repo url, commit, top folder) of the git checkout around cwd, or Nones."""
    def run(*args: str) -> str | None:
        try:
            out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=2)
            return out.stdout.strip() or None if out.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None
    top = run("rev-parse", "--show-toplevel")
    if not top:
        return None, None, None
    remote = run("config", "--get", "remote.origin.url")
    return (_strip_credentials(remote) if remote else None), run("rev-parse", "HEAD"), top


def _notebook_path() -> str | None:
    for key in ("JPY_SESSION_NAME", "RAI_EVENTS_NOTEBOOK"):
        if os.environ.get(key):
            return os.environ[key]
    try:
        from IPython import get_ipython  # noqa: PLC0415
        ip = get_ipython()
        if ip is not None:
            return ip.user_ns.get("__session__") or ip.user_ns.get("__vsc_ipynb_file__")
    except Exception:
        pass
    return None


def code_ref(path: str | os.PathLike | None = None) -> CodeRef:
    """Where the running code lives: CI variables first, then the git checkout, then the file or notebook path."""
    env = os.environ
    nb = _notebook_path()
    where = str(path) if path else nb
    folder = str(Path(where).resolve().parent) if where and Path(where).exists() else os.getcwd()
    repo, commit, top = _git(folder)
    if env.get("GITHUB_REPOSITORY") and env.get("GITHUB_SHA"):
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        repo, commit = f"{server}/{env['GITHUB_REPOSITORY']}", env["GITHUB_SHA"]
        run_url = f"{server}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}" \
            if env.get("GITHUB_RUN_ID") else None
    else:
        run_url = env.get("CI_JOB_URL")
        repo = env.get("RAI_EVENTS_CODE_REPO", repo)
        commit = env.get("RAI_EVENTS_CODE_COMMIT", commit)
    if where:
        p = Path(where)
        if top and p.exists():
            try:
                where = str(p.resolve().relative_to(top))
            except ValueError:
                where = p.name
        elif p.is_absolute():
            where = p.name
    return CodeRef(repo=repo, commit=commit, path=where or (None if repo else Path.cwd().name), ci_run_url=run_url)


def _model(value: Any) -> Any:
    """'name:version' or 'name' to a ModelRef; blocks and dicts as they are."""
    if isinstance(value, str):
        name, _, version = value.partition(":")
        return ModelRef(name, version or None)
    return value


def _metrics(value: Any) -> list:
    if isinstance(value, Mapping):
        return [Metric(str(k), v) for k, v in value.items() if _is_number(v)]
    return list(value)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _parse_period(value: str | float | int) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*", str(value))
    if not m:
        raise ValueError(f"cannot read the period {value!r}; use seconds or 30s, 5m, 1h")
    n, unit = float(m.group(1)), m.group(2) or "s"
    return n * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]


def from_return(value: Any, domain: str, props: Iterable[str] = ()) -> dict:
    """The fields a function's return value gives a step's completed event.

    A ModelRef or ConfigRef is the domain's model, candidate or target; a DatasetRef the dataset; Metric and
    GroupMetric (alone or in a list) the metrics and fairness; a dict whose keys the schema knows is taken as fields;
    a dict of numbers is metrics; a tuple is read item by item. Anything else (a fitted model, a DataFrame) gives
    nothing: the decorator never sends what a function returns."""
    props = set(props)
    out: dict[str, Any] = {}
    if value is None:
        return out
    if isinstance(value, tuple):
        for item in value:
            for k, v in from_return(item, domain, props).items():
                if k in ("metrics", "fairness") and k in out:
                    out[k] = list(out[k]) + list(v)
                else:
                    out[k] = v
        return out
    if isinstance(value, (ModelRef, ConfigRef)):
        out[RETURNED_REF.get(domain, "model")] = value
    elif isinstance(value, DatasetRef):
        out["dataset"] = value
    elif isinstance(value, EvidenceRef):
        out["report"] = value
    elif isinstance(value, (Metric, GroupMetric)):
        out["fairness" if isinstance(value, GroupMetric) else "metrics"] = [value]
    elif isinstance(value, list) and value and all(isinstance(v, (Metric, GroupMetric)) for v in value):
        out["metrics"] = [v for v in value if isinstance(v, Metric)]
        out["fairness"] = [v for v in value if isinstance(v, GroupMetric)]
        out = {k: v for k, v in out.items() if v}
    elif isinstance(value, Mapping):
        known = {k for k in value if k in props or k in ("metrics", "fairness", "passed", "report", "outcome")}
        if known:
            out.update({k: value[k] for k in known})
        elif value and all(_is_number(v) for v in value.values()):
            out["metrics"] = _metrics(value)
    return out


# ---------------------------------------------------------------------------------------------- steps
class Step:
    """One piece of work with a start and an end. Use `with rai.step(name, **attributes) as s:`."""

    def __init__(self, rai: "JourneyMixin", name: str, attributes: Mapping[str, Any] | None = None, *,
                 domain: str | None = None, prepare: Callable[["Step", str], None] | None = None,
                 code: CodeRef | None = None, subject: str | None = None) -> None:
        self.rai = rai
        self.name = name
        self.domain = domain or (name if re.fullmatch(r"[a-z][a-z0-9_]*", name) else "step")
        self.attributes: dict[str, Any] = dict(attributes or {})
        self.fields: dict[str, Any] = {}
        self.id = uuid7()
        self.subject = subject
        self.code = code
        self.prepare = prepare
        self.parent: Step | None = None
        self.trace_id = self.span_id = ""
        self.started = 0.0
        self.duration_s: float | None = None
        self.error: BaseException | None = None
        self.events: list[str] = []       # ids of the events this step emitted
        self.sent: list[str] = []         # their types, in the same order
        self.held: list[str] = []         # types held back, with a warning
        self._token: contextvars.Token | None = None

    # -- what the step reports
    def result(self, value: Any = None, /, **fields: Any) -> "Step":
        """Add fields to the completed event: keyword fields as they are, a value read like a function's return."""
        if value is not None:
            self.fields.update(from_return(value, self.domain, self._props(self.types()[1])))
        self.fields.update(fields)
        return self

    set = result

    @property
    def root(self) -> "Step":
        return self.parent.root if self.parent else self

    @property
    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-01"

    def types(self) -> tuple[str, str, str]:
        """(started, completed, failed): the domain's own types where the catalog has them, rai.step.* otherwise."""
        known = self.rai.schemas.info
        return tuple(f"rai.{self.domain}.{a}" if known(f"rai.{self.domain}.{a}") else f"rai.step.{a}"  # type: ignore
                     for a in ("started", "completed", "failed"))

    def _props(self, event_type: str) -> set[str]:
        try:
            return set(self.rai.schemas.schema(event_type).get("properties", {}))
        except Exception:
            return set()

    # -- running
    def __enter__(self) -> "Step":
        self.parent = _current.get()
        if self.parent:
            self.trace_id = self.parent.trace_id
        else:
            self.trace_id = _otel_trace_id() or os.urandom(16).hex()
        self.span_id = os.urandom(8).hex()
        if self.code is None:
            self.code = self.parent.code if self.parent else code_ref()
        self._token = _current.set(self)
        self.started = time.perf_counter()
        self._send("started")
        return self

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> None:
        self.duration_s = round(time.perf_counter() - self.started, 6)
        try:
            if exc is None:
                self._send("completed")
            elif isinstance(exc, Exception):
                self.error = exc
                self._send("failed")
        finally:
            if self._token is not None:
                _current.reset(self._token)
                self._token = None
        if exc is None and self.events:
            _last_done.set(self.events[-1])

    def _data(self, phase: str, event_type: str) -> dict:
        generic = event_type.startswith("rai.step.")
        id_field = "step_id" if generic else ID_FIELD.get(self.domain)
        data: dict[str, Any] = {}
        if id_field:
            data[id_field] = self.attributes.get(id_field, self.id)
        if generic:
            data["name"] = self.name
            if self.attributes:
                data["attributes"] = {k: _safe(v) for k, v in self.attributes.items()}
            if phase == "completed" and self.fields:
                data["result"] = {k: _safe(v) for k, v in self.fields.items()}
        else:
            data.update(self.attributes)
            if phase == "completed":
                data.update(self.fields)
        if phase != "started":
            data["duration_s"] = self.duration_s
        if phase == "failed":
            data["reason"] = f"{type(self.error).__name__}: {self.error}"[:500] if self.error else "failed"
        return data

    def _send(self, phase: str) -> str | None:
        event_type = self.types()[("started", "completed", "failed").index(phase)]
        if self.prepare:
            self.prepare(self, phase)
        if not event_type.startswith("rai.step."):
            domain_defaults(self, phase)
        data = self._data(phase, event_type)
        if "metrics" in data and isinstance(data["metrics"], Mapping):
            data["metrics"] = _metrics(data["metrics"])
        for key in ("target", "model", "candidate"):
            if isinstance(data.get(key), str):
                data[key] = _model(data[key])
        attrs = {"traceparent": self.traceparent, "correlationid": self.root.id, "subject": self.subject}
        if self.parent and self.parent.events:
            attrs["causationid"] = self.parent.events[0]
        event_id = self.rai._journey_emit(event_type, data, **attrs)
        if not event_id and not event_type.startswith("rai.step."):
            # the typed event lacks something: record the step itself, so the journey has no hole
            self.held.append(event_type)
            generic = f"rai.step.{phase}"
            event_type = generic
            event_id = self.rai._journey_emit(generic, self._data(phase, generic), **attrs)
        if event_id:
            self.events.append(event_id)
            self.sent.append(event_type)
        elif event_type not in self.held:
            self.held.append(event_type)
        return event_id


def domain_defaults(s: Step, phase: str) -> None:
    """The defaults every step of a domain gets, decorated or not. Values the caller gave always win."""
    a, f = s.attributes, s.fields
    if s.domain == "experiment":
        if phase == "started":
            a.setdefault("objective", s.name if s.name != "experiment" else "exploration")
            a.setdefault("owner", s.rai._owner())
            a.setdefault("datasets", [])
        elif phase == "completed":
            f.setdefault("outcome", "dropped")
            f.setdefault("metrics", [])
    elif s.domain == "training":
        if phase == "started":
            a.setdefault("code", s.code)
            a.setdefault("datasets", [])
            plain = {k: v for k, v in a.items() if isinstance(v, (str, int, float, bool)) and k != "params_sha256"}
            a.setdefault("params_sha256", hashlib.sha256(canonical_json(plain).encode()).hexdigest())
        elif phase == "completed":
            f.setdefault("metrics", [])
            f.setdefault("compute", {})
    elif s.domain == "evaluation":
        if phase == "started":
            a.setdefault("suite", s.name)
        elif phase == "completed":
            f.setdefault("datasets", [])
            f.setdefault("metrics", [])
            f.setdefault("fairness", [])
            f.setdefault("independence", "self")
            if "passed" not in f:
                verdicts = [m.passed if isinstance(m, (Metric, GroupMetric)) else
                            (m.get("passed") if isinstance(m, Mapping) else None)
                            for m in [*_metrics(f["metrics"]), *f["fairness"]]]
                verdicts = [v for v in verdicts if v is not None]
                if verdicts:
                    f["passed"] = all(verdicts)


def _otel_trace_id() -> str | None:
    try:
        from opentelemetry import trace  # noqa: PLC0415
        ctx = trace.get_current_span().get_span_context()
        return format(ctx.trace_id, "032x") if ctx.is_valid else None
    except Exception:
        return None


# ---------------------------------------------------------------------------------------------- inference windows
class _Window:
    """Counts for one decorated inference function, sent as rai.inference.window_summary every period."""

    KEEP = 10_000   # latencies kept per window for the percentiles (reservoir sample beyond that)

    def __init__(self, rai: "JourneyMixin", name: str, period: float, attrs: Mapping[str, Any]) -> None:
        self.rai, self.name, self.period, self.attrs = rai, name, period, dict(attrs)
        self.lock = threading.Lock()
        self._reset(time.time())

    def _reset(self, start: float) -> None:
        self.start = start
        self.requests = self.errors = 0
        self.latencies: list[float] = []
        self.outcomes: Counter[str] = Counter()
        self.tokens_in = self.tokens_out = 0.0
        self.cost = 0.0
        self.guardrail_hits = 0

    def add(self, latency_ms: float, outcome: str, error: bool, extra: Mapping[str, Any]) -> None:
        with self.lock:
            self.requests += 1
            self.errors += int(error)
            if len(self.latencies) < self.KEEP:
                self.latencies.append(latency_ms)
            else:
                i = random.randrange(self.requests)
                if i < self.KEEP:
                    self.latencies[i] = latency_ms
            self.outcomes[outcome] += 1
            self.tokens_in += float(extra.get("tokens_in") or 0)
            self.tokens_out += float(extra.get("tokens_out") or 0)
            self.cost += float(extra.get("cost") or 0)
            self.guardrail_hits += int(extra.get("guardrail_hits") or 0)

    def due(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.start + self.period

    def take(self, force: bool = False) -> dict | None:
        """The summary of the window that ended, and start the next one; None if not due (or empty when forced)."""
        now = time.time()
        with self.lock:
            if not force and not self.due(now):
                return None
            if self.requests == 0:
                self._reset(now)
                return None
            lat = sorted(self.latencies)
            end = min(now, self.start + self.period) if not force else now
            data = {**self.attrs, "function": self.name,
                    "window_start": _iso(self.start), "window_end": _iso(end),
                    "requests": self.requests, "errors": self.errors,
                    "latency_p50_ms": _pct(lat, 0.50), "latency_p95_ms": _pct(lat, 0.95),
                    "outcome_distribution": dict(self.outcomes), "tokens_in": self.tokens_in,
                    "tokens_out": self.tokens_out, "cost": round(self.cost, 6),
                    "guardrail_hits": self.guardrail_hits}
            self._reset(now)
            return data


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def _pct(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo), 3)


def _outcome(value: Any) -> str:
    """What an inference call gave, in a word: a class, a score band, or `answered`. Never the content."""
    if isinstance(value, Mapping) and "outcome" in value:
        return str(value["outcome"])
    if isinstance(value, bool) or (isinstance(value, int) and not isinstance(value, bool)):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        lo = math.floor(value * 10) / 10
        return f"{lo:.1f}-{lo + 0.1:.1f}"
    if isinstance(value, str) and len(value) <= 40 and "\n" not in value:
        return value
    return "answered"


# ---------------------------------------------------------------------------------------------- the mixin
class JourneyMixin:
    """The journey half of RaiEvents. Needs: emit, schemas, defaults, owner, risk_tier, strict."""

    schemas: Any
    defaults: dict
    owner: str | None
    risk_tier: str | None
    strict: bool

    def _journey_init(self) -> None:
        self._windows: list[_Window] = []
        self._windows_lock = threading.Lock()
        self._warned: set[tuple] = set()
        self.observed: list[dict] = []    # control observations this process sent: control_id, value, event id
        self.recent: deque = deque(maxlen=1000)   # the last events this process sent (not inference samples)

    # -- sending
    def _journey_emit(self, event_type: str, data: Mapping[str, Any], **attrs: Any) -> str | None:
        """Emit, or hold back with a warning when the schema needs what nobody gave (raise when strict)."""
        try:
            return self.emit(event_type, {k: v for k, v in data.items()}, **attrs)  # type: ignore[attr-defined]
        except EventError as exc:
            if self.strict:
                raise
            missing = sorted({p.message.split("'")[1] for p in exc.problems
                              if p.message.startswith("missing required") and p.path == "/data"})
            other = [f"{p.path}: {p.message}" for p in exc.problems
                     if not (p.message.startswith("missing required") and p.path == "/data")]
            key = (event_type, tuple(missing), tuple(other))
            if key not in self._warned:
                self._warned.add(key)
                text = f"rai-events: {event_type} not sent"
                if missing:
                    text += "; it needs " + ", ".join(missing) + " (pass them to the decorator or step, or "
                    text += "return or result() them)"
                if other:
                    text += "; " + "; ".join(other[:3])
                warnings.warn(text, RaiEventsWarning, stacklevel=4)
            return None

    def step(self, name: str, /, **attributes: Any) -> Step:
        """A step without a decorator: `with rai.step("redteam", suite="...") as s: s.result(...)`."""
        return Step(self, name, attributes)

    def current(self) -> Step | None:
        """The step running in this context (inside a decorated function or a `with rai.step`)."""
        return _current.get()

    def evidence(self, path: str | os.PathLike, *, uri: str | None = None) -> EvidenceRef:
        """An EvidenceRef for a file: its sha256 now, and its location (a file: URI unless you give one)."""
        p = Path(path)
        return EvidenceRef(uri=uri or p.resolve().as_uri(), sha256=_file_sha(p))

    # -- decorators
    def _wrap(self, fn: F, make_step: Callable[[tuple, dict], Step],
              after: Callable[[Step, Any], None] | None = None) -> F:
        props_cache: dict[str, set[str]] = {}

        def finish(s: Step, value: Any) -> None:
            completed = s.types()[1]
            if completed not in props_cache:
                props_cache[completed] = s._props(completed)
            for k, v in from_return(value, s.domain, props_cache[completed]).items():
                s.fields.setdefault(k, v)
            if after:
                after(s, value)

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def awrapper(*args: Any, **kwargs: Any) -> Any:
                s = make_step(args, kwargs)
                with s:
                    value = await fn(*args, **kwargs)
                    finish(s, value)
                    return value
            return awrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            s = make_step(args, kwargs)
            with s:
                value = fn(*args, **kwargs)
                finish(s, value)
                return value
        return wrapper  # type: ignore[return-value]

    def experiment(self, name: str, /, *, objective: str | None = None, owner: str | None = None,
                   datasets: list | None = None, **attributes: Any) -> Callable[[F], F]:
        """rai.experiment.started, then .completed (outcome, metrics, candidate) or .failed."""
        def prepare(s: Step, phase: str) -> None:
            if phase == "started":
                s.attributes.setdefault("objective", objective or name)
                s.attributes.setdefault("owner", owner or self._owner())
                s.attributes.setdefault("datasets", list(datasets or []))

        def decorate(fn: F) -> F:
            code = _code_for(fn)
            return self._wrap(fn, lambda a, k: Step(self, name, {"experiment": name, **attributes},
                                                    domain="experiment", prepare=prepare, code=code))
        return decorate

    def training(self, model: str | ModelRef | None = None, /, *, datasets: list | None = None,
                 params: Mapping[str, Any] | None = None, compute: Mapping[str, Any] | None = None,
                 **attributes: Any) -> Callable[[F], F]:
        """rai.training.started (code, datasets, params_sha256), then .completed (model, metrics) or .failed.
        params_sha256 hashes `params`, or else the call's plain arguments (numbers, strings, booleans)."""
        def decorate(fn: F) -> F:
            sig = _signature(fn)
            code = _code_for(fn)

            def make(args: tuple, kwargs: dict) -> Step:
                plain = params if params is not None else _plain_arguments(sig, args, kwargs)

                def prepare(s: Step, phase: str) -> None:
                    if phase == "started":
                        s.attributes.setdefault("datasets", list(datasets or []))
                        s.attributes.setdefault("params_sha256", hashlib.sha256(
                            canonical_json(_safe(dict(plain))).encode()).hexdigest())
                    elif phase == "completed":
                        if model is not None:
                            s.fields.setdefault("model", _model(model))
                        s.fields.setdefault("compute", dict(compute or {}))
                return Step(self, "training", attributes, domain="training", prepare=prepare, code=code)
            return self._wrap(fn, make)
        return decorate

    def evaluation(self, target: str | ModelRef | ConfigRef | None = None, /, *, suite: str | None = None,
                   slices: list[str] | None = None, datasets: list | None = None, independence: str = "self",
                   report: EvidenceRef | None = None, **attributes: Any) -> Callable[[F], F]:
        """rai.evaluation.started, then .completed (metrics, fairness, passed, report) or .failed. `passed` defaults
        to every metric and group metric that says whether it passed; `report` must come from you (rai.evidence)."""
        def decorate(fn: F) -> F:
            def prepare(s: Step, phase: str) -> None:
                if target is not None:
                    s.attributes.setdefault("target", _model(target))
                if phase == "started":
                    s.attributes.setdefault("suite", suite or fn.__name__)
                    if slices:
                        s.attributes.setdefault("slices", list(slices))
                elif phase == "completed":
                    s.fields.setdefault("datasets", list(datasets or []))
                    s.fields.setdefault("independence", independence)
                    if report is not None:
                        s.fields.setdefault("report", report)
            code = _code_for(fn)
            return self._wrap(fn, lambda a, k: Step(self, "evaluation", attributes, domain="evaluation",
                                                    prepare=prepare, code=code))
        return decorate

    def dataset(self, name: str, /, *, role: str | None = None, licence: str | None = None,
                contract: str | ContractRef | None = None, version: str | None = None, uri: str | None = None,
                data_class: str | None = None, **attributes: Any) -> Callable[[F], F]:
        """rai.dataset.registered for the data the function returns, with its rows and sha256 (never the data).
        The event id comes from the name and content, so loading the same data twice is one fact, not two."""
        if isinstance(contract, str):
            cname, _, cver = contract.partition(":")
            contract = ContractRef(cname, cver or "unversioned")

        def decorate(fn: F) -> F:
            def send(value: Any) -> None:
                digest = sha256_of(value)
                rows = None
                try:
                    rows = len(value)   # type: ignore[arg-type]
                except Exception:
                    pass
                ref = DatasetRef(name, uri=uri, version=version or (f"sha256:{digest[:16]}" if digest else None),
                                 contract=contract, data_class=data_class, rows=rows)
                data = {"dataset": ref, "role": role, "licence": licence, **attributes}
                if digest:
                    data["sha256"] = digest
                data = {k: v for k, v in data.items() if v is not None}
                step = _current.get()
                extra = {"traceparent": step.traceparent, "correlationid": step.root.id} if step else {}
                self._journey_emit("rai.dataset.registered", data,
                                   id=derived_id("rai.dataset.registered", name, ref.version or "", digest or ""),
                                   **extra)

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapper(*args: Any, **kwargs: Any) -> Any:
                    value = await fn(*args, **kwargs)
                    send(value)
                    return value
                return awrapper  # type: ignore[return-value]

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                value = fn(*args, **kwargs)
                send(value)
                return value
            return wrapper  # type: ignore[return-value]
        return decorate

    def inference(self, model: str | ModelRef | ConfigRef | None = None, /, *, summary_every: str | float = "5m",
                  sample_rate: float | None = None, explanation_given: bool = False, ai_disclosed: bool = False,
                  human_review: str = "none", outcome: Callable[[Any], str] | None = None,
                  **attributes: Any) -> Callable[[F], F]:
        """Sampled rai.inference.served per call, and rai.inference.window_summary every `summary_every`.
        The sample rate is 1% (5% when the system's risk tier is high) unless you set it. A call's request id is
        its `request_id` argument when it has one; tools called inside it share that id."""
        period = _parse_period(summary_every)
        ref = _model(model) if model is not None else None
        read_outcome = outcome or _outcome

        def decorate(fn: F) -> F:
            sig = _signature(fn)
            if ref is None:
                warnings.warn(f"rai-events: @rai.inference on {fn.__qualname__} names no model or config, so its "
                              "rai.inference.served samples cannot be sent; window summaries still are",
                              RaiEventsWarning, stacklevel=2)
            win = _Window(self, getattr(fn, "__qualname__", "inference"), period,
                          {"model": ref} if isinstance(ref, ModelRef) else {"config": ref} if ref else {})
            with self._windows_lock:
                self._windows.append(win)

            def begin(args: tuple, kwargs: dict) -> tuple[str, contextvars.Token, float]:
                # the caller's id: the argument, else the one the web framework set (X-Request-ID), else a new one
                rid = _argument(sig, args, kwargs, "request_id") or _request.get() or uuid7()
                return str(rid), _request.set(str(rid)), time.perf_counter()

            def end(rid: str, token: contextvars.Token, t0: float, value: Any, error: BaseException | None) -> None:
                _request.reset(token)
                latency = round((time.perf_counter() - t0) * 1000, 3)
                word = "error" if error else read_outcome(value)
                extra = value if isinstance(value, Mapping) else {}
                win.add(latency, word, error is not None, extra)
                rate = sample_rate if sample_rate is not None else (0.05 if self._high_risk() else 0.01)
                if ref is not None and random.random() < rate:
                    data: dict[str, Any] = {"request_id": rid, "latency_ms": latency, "outcome": word,
                                            "explanation_given": explanation_given, "ai_disclosed": ai_disclosed,
                                            "human_review": human_review, **attributes}
                    if isinstance(ref, ModelRef):
                        data["model"] = ref
                    elif ref is not None:
                        data["config"] = ref
                    if error:
                        data["error"] = type(error).__name__
                    step = _current.get()
                    extra_attrs = {"traceparent": step.traceparent, "correlationid": step.root.id} if step else {}
                    self._journey_emit("rai.inference.served", data, **extra_attrs)
                self._send_due_windows()

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapper(*args: Any, **kwargs: Any) -> Any:
                    rid, token, t0 = begin(args, kwargs)
                    try:
                        value = await fn(*args, **kwargs)
                    except Exception as exc:
                        end(rid, token, t0, None, exc)
                        raise
                    end(rid, token, t0, value, None)
                    return value
                return awrapper  # type: ignore[return-value]

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                rid, token, t0 = begin(args, kwargs)
                try:
                    value = fn(*args, **kwargs)
                except Exception as exc:
                    end(rid, token, t0, None, exc)
                    raise
                end(rid, token, t0, value, None)
                return value
            return wrapper  # type: ignore[return-value]
        return decorate

    def tool(self, name: str | None = None, /, *, writes: bool = False, mode: str | None = None,
             impact: str | None = None, approval_required: bool = False, approved_by: str | None = None,
             reversible: bool | None = None, agent: str | None = None, **attributes: Any) -> Callable[[F], F]:
        """rai.tool.invoked for each call: who, which tool, read or write, outcome. Never the arguments' content.
        A write or a high-impact tool is governance evidence; a read is operational."""
        mode = mode or ("write" if writes else "read")
        impact = impact or ("high" if mode == "write" else "low")
        reversible = (mode != "write") if reversible is None else reversible
        cls = "governance" if mode == "write" or impact == "high" else "operational"

        def decorate(fn: F) -> F:
            sig = _signature(fn)
            tool_name = name or fn.__name__

            def send(args: tuple, kwargs: dict, error: BaseException | None, t0: float) -> None:
                rid = _argument(sig, args, kwargs, "request_id") or _request.get() or uuid7()
                data = {"agent": agent or self.defaults.get("source"), "tool": tool_name, "mode": mode,
                        "impact": impact, "approval_required": approval_required,
                        "approved_by": _argument(sig, args, kwargs, "approved_by") or approved_by,
                        "outcome": "error" if error else "ok", "reversible": reversible, "request_id": str(rid),
                        "duration_ms": round((time.perf_counter() - t0) * 1000, 3), **attributes}
                if error:
                    data["error"] = type(error).__name__
                step = _current.get()
                extra = {"traceparent": step.traceparent, "correlationid": step.root.id} if step else {}
                self._journey_emit("rai.tool.invoked", data, evidenceclass=cls, **extra)

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapper(*args: Any, **kwargs: Any) -> Any:
                    t0 = time.perf_counter()
                    try:
                        value = await fn(*args, **kwargs)
                    except Exception as exc:
                        send(args, kwargs, exc, t0)
                        raise
                    send(args, kwargs, None, t0)
                    return value
                return awrapper  # type: ignore[return-value]

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                t0 = time.perf_counter()
                try:
                    value = fn(*args, **kwargs)
                except Exception as exc:
                    send(args, kwargs, exc, t0)
                    raise
                send(args, kwargs, None, t0)
                return value
            return wrapper  # type: ignore[return-value]
        return decorate

    # -- controls
    def observe(self, control_id: str, value: Any, *, evidence: list | EvidenceRef | None = None,
                unit: str | None = None, observed_by: Actor | None = None, **extra: Any) -> str | None:
        """rai.control.observed: what was measured for a control, where, by whom and what proves it.
        The expected value stays in the control rule; the evaluator compares the two. Evidence defaults to the
        last step that finished here (or the step still running)."""
        if evidence is None:
            last = _last_done.get()
            step = _current.get()
            ids = [last] if last else ([step.events[0]] if step and step.events else [])
            evidence = [EvidenceRef(evidence_id=i) for i in ids]
        elif isinstance(evidence, EvidenceRef):
            evidence = [evidence]
        step = _current.get()
        data = {"control_id": control_id, "system_id": self.defaults.get("systemid"), "value": _safe(value),
                "unit": unit, "evidence": list(evidence), "code": step.code if step and step.code else code_ref(),
                "observed_by": observed_by or self._actor(), **extra}
        if data["system_id"] is None:
            data.pop("system_id")
        attrs = {"traceparent": step.traceparent, "correlationid": step.root.id} if step else {}
        event_id = self._journey_emit("rai.control.observed", data, **attrs)
        if event_id:
            self.observed.append({"control_id": control_id, "value": data["value"], "event_id": event_id})
        return event_id

    def guard(self, control_id: str, /, *, metric: str, unit: str | None = None) -> Callable[[F], F]:
        """Observe the named metric of the function's return value for a control. A return without that metric
        gives a warning and no observation; the function's result is never changed."""
        def pick(value: Any) -> Any:
            found = from_return(value, "evaluation", ())
            for m in found.get("metrics", []):
                if isinstance(m, Metric) and m.name == metric:
                    return m.value
                if isinstance(m, Mapping) and m.get("name") == metric:
                    return m.get("value")
            if isinstance(value, Mapping) and metric in value:
                return value[metric]
            return _MISSING

        def observe(value: Any) -> None:
            v = pick(value)
            if v is _MISSING:
                if self.strict:
                    raise LookupError(f"{control_id}: the return value has no metric {metric!r}")
                warnings.warn(f"rai-events: {control_id} not observed; the return value has no metric {metric!r}",
                              RaiEventsWarning, stacklevel=3)
                return
            self.observe(control_id, v, unit=unit, metric=metric)

        def decorate(fn: F) -> F:
            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapper(*args: Any, **kwargs: Any) -> Any:
                    value = await fn(*args, **kwargs)
                    observe(value)
                    return value
                return awrapper  # type: ignore[return-value]

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                value = fn(*args, **kwargs)
                observe(value)
                return value
            return wrapper  # type: ignore[return-value]
        return decorate

    # -- controls
    def controls(self, rules: Any = None, context: Mapping[str, Any] | None = None, *,
                 system: str | None = None) -> "ControlReport":
        """This system's control verdicts, from the events this process sent (governance-model.md 4.6).

        Rules: the ones given (a RuleSet, a file or a list), else the RAI server's bundle when
        RAI_EVENTS_CONTROLS_URL and RAI_EVENTS_CONTROLS_TOKEN are set, else the starter catalog. The context
        (handover inputs, tier, exceptions) comes from the same server, or from `context`."""
        import os

        from .controls import ServerContext, load_rules, starter_rules
        from .controls.service import evaluate_events
        sid = system or self.defaults.get("systemid")
        if not sid:
            raise ValueError("controls() needs a system: rai.init(system=...) or controls(system=...)")
        server = None
        url, token = os.environ.get("RAI_EVENTS_CONTROLS_URL"), os.environ.get("RAI_EVENTS_CONTROLS_TOKEN")
        if url and token:
            server = ServerContext(url, token)
        if rules is None:
            rules = server.rules() if server else starter_rules()
        elif not hasattr(rules, "rules"):
            rules = load_rules(rules)
        if context is None:
            context = server.context(sid) if server else {"form": getattr(self, "form", None),
                                                           "risk_tier": self.risk_tier}
        ctx = {k: v for k, v in dict(context).items() if v is not None}
        self.flush(5)  # type: ignore[attr-defined]
        verdicts = [v for v in evaluate_events(rules, list(self.recent), {sid: ctx}) if v.system_id == sid]
        return ControlReport(verdicts)

    # -- windows
    def _send_due_windows(self, force: bool = False) -> None:
        with self._windows_lock:
            windows = list(self._windows)
        for w in windows:
            data = w.take(force)
            if data:
                self._journey_emit("rai.inference.window_summary", data)

    def summarize(self) -> None:
        """Send every inference window now, even if it has not ended (close() does this too)."""
        self._send_due_windows(force=True)

    # -- who
    def _owner(self) -> str:
        if self.owner:
            return self.owner
        try:
            return getpass.getuser()
        except Exception:
            return "unknown"

    def _actor(self) -> Actor:
        if _notebook_path() is not None or _in_ipython():
            return Actor("person", self._owner())
        return Actor("service", str(self.defaults.get("source")))

    def _high_risk(self) -> bool:
        return str(self.risk_tier or "").lower() in ("high", "high-risk", "high_risk")


_MISSING = object()


def _in_ipython() -> bool:
    try:
        from IPython import get_ipython  # noqa: PLC0415
        return get_ipython() is not None
    except Exception:
        return False


def _code_for(fn: Callable) -> CodeRef | None:
    """The code reference of a decorated function: its notebook, or its source file in the checkout."""
    if _notebook_path():
        return None     # worked out when the step starts
    try:
        src = inspect.getsourcefile(fn)
    except TypeError:
        src = None
    if not src or not Path(src).exists() or src.startswith("<"):
        return None
    return code_ref(src)


def _signature(fn: Callable) -> inspect.Signature | None:
    try:
        return inspect.signature(fn)
    except (TypeError, ValueError):
        return None


def _argument(sig: inspect.Signature | None, args: tuple, kwargs: dict, name: str) -> Any:
    if name in kwargs:
        return kwargs[name]
    if sig is None or name not in sig.parameters:
        return None
    try:
        return sig.bind_partial(*args, **kwargs).arguments.get(name)
    except TypeError:
        return None


def _plain_arguments(sig: inspect.Signature | None, args: tuple, kwargs: dict) -> dict:
    """The call's arguments that are plain values (hyper-parameters), by name; data and objects are left out."""
    plain = (str, int, float, bool, type(None))
    if sig is None:
        return {k: v for k, v in kwargs.items() if isinstance(v, plain)}
    try:
        bound = sig.bind_partial(*args, **kwargs)
    except TypeError:
        return {k: v for k, v in kwargs.items() if isinstance(v, plain)}
    out = {}
    for k, v in bound.arguments.items():
        if isinstance(v, plain):
            out[k] = v
        elif isinstance(v, Mapping) and all(isinstance(x, plain) for x in v.values()):
            out[k] = dict(v)
    return out


__all__ += ["from_return"]


class ControlReport(list):
    """Verdicts that print as one line each, and as a table in a notebook."""

    def __str__(self) -> str:
        return "\n".join(f"{v.control_id:<18} {v.verdict:<15} {v.reason}".rstrip() for v in self)

    def _repr_html_(self) -> str:
        import html
        rows = "".join(f"<tr><td>{html.escape(v.control_id)}</td><td>{html.escape(v.title)}</td>"
                       f"<td><b>{html.escape(v.verdict)}</b></td><td>{html.escape(v.reason)}</td></tr>" for v in self)
        return f"<table><tr><th>control</th><th>title</th><th>verdict</th><th>why</th></tr>{rows}</table>"

    def get(self, control_id: str):
        return next((v for v in self if v.control_id == control_id), None)
