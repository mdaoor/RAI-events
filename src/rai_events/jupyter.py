"""IPython and Jupyter support (architecture.md 6.5).

    %load_ext rai_events                 # makes `rai` (RaiEvents.from_env()) in the notebook
    %rai status                          # system, backend, what was sent, held back and observed
    %rai system SYS-0042                 # set the system id when RAI_EVENTS_SYSTEM_ID is not set
    %rai flush                           # wait until everything queued is sent or spooled

    %%rai step evaluation --target churn-model:1.0 --suite holdout
    metrics = evaluate(model, test)
    {"auc": 0.82}                        # the cell's last value is read like a decorated function's return

The cell runs as a step (rai_events.journey.Step): `rai.experiment...` events, or `rai.step.*` for a name without
typed events. The cell's source and its last value are hashed (cell_sha256, output_sha256); neither is sent.
`--key value` options become step attributes; `--target name:version` becomes a ModelRef.
"""
from __future__ import annotations

import ast
import hashlib
import shlex
from typing import Any

from .journey import sha256_of

__all__ = ["load_ipython_extension", "unload_ipython_extension", "parse_options"]

_state: dict[str, Any] = {}


def parse_options(text: str) -> tuple[str, dict[str, Any]]:
    """'evaluation --target m:1 --passed true' -> ('evaluation', {'target': 'm:1', 'passed': True})."""
    words = shlex.split(text)
    if not words:
        raise ValueError("usage: %%rai step NAME [--key value ...]")
    name, rest, attrs = words[0], words[1:], {}
    i = 0
    while i < len(rest):
        word = rest[i]
        if not word.startswith("--"):
            raise ValueError(f"expected --key value, got {word!r}")
        key = word[2:].replace("-", "_")
        if i + 1 < len(rest) and not rest[i + 1].startswith("--"):
            attrs[key] = _value(rest[i + 1])
            i += 2
        else:
            attrs[key] = True
            i += 1
    return name, attrs


def _value(text: str) -> Any:
    low = text.lower()
    if low in ("true", "false"):
        return low == "true"
    for cast in (int, float):
        try:
            return cast(text)
        except ValueError:
            pass
    return text


def _run_cell(shell: Any, cell: str) -> Any:
    """Run the cell in the user's namespace; return its last expression's value, like a notebook would show."""
    source = shell.transform_cell(cell)
    tree = ast.parse(source)
    last = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last = ast.Expression(tree.body.pop().value)
    ns = shell.user_ns
    if tree.body:
        exec(compile(tree, "<rai step cell>", "exec"), ns)   # noqa: S102 - the user's own cell, as Jupyter runs it
    if last is not None:
        return eval(compile(last, "<rai step cell>", "eval"), ns)   # noqa: S307
    return None


def load_ipython_extension(shell: Any) -> None:
    from IPython.core.magic import Magics, line_cell_magic, magics_class  # noqa: PLC0415

    from .sdk import RaiEvents  # noqa: PLC0415

    rai = shell.user_ns.get("rai")
    if not isinstance(rai, RaiEvents):
        rai = _state.get("rai") or RaiEvents.from_env()
        shell.user_ns["rai"] = rai
    _state["rai"] = rai

    @magics_class
    class RaiMagics(Magics):
        @line_cell_magic
        def rai(self, line: str, cell: str | None = None) -> Any:
            r = _state["rai"]
            if cell is not None:
                words = line.split(None, 1)
                if not words or words[0] != "step":
                    print("usage: %%rai step NAME [--key value ...]")
                    return None
                name, attrs = parse_options(words[1] if len(words) > 1 else "")
                step = r.step(name, **attrs)
                step.attributes["cell_sha256"] = hashlib.sha256(cell.encode()).hexdigest()
                with step:
                    value = _run_cell(self.shell, cell)
                    if value is not None:
                        step.result(value)
                        digest = sha256_of(value)
                        if digest:
                            step.fields.setdefault("output_sha256", digest)
                _report(step)
                return value
            words = line.split()
            cmd = words[0] if words else "status"
            if cmd == "status":
                _status(r)
            elif cmd == "system" and len(words) == 2:
                r.defaults["systemid"] = words[1]
                print(f"rai: system id is {words[1]}")
            elif cmd == "flush":
                print("rai: everything sent or spooled" if r.flush() else "rai: still sending; try again")
            else:
                print("usage: %rai status | %rai system ID | %rai flush | %%rai step NAME [--key value ...]")
            return None

    shell.register_magics(RaiMagics)
    if not rai.defaults.get("systemid"):
        print("rai: no system id yet. Set RAI_EVENTS_SYSTEM_ID, or run %rai system <id>.")
    print(f"rai: ready, sending to the {getattr(rai.backend, 'name', type(rai.backend).__name__)} backend "
          f"as {rai.defaults['source']}")


def unload_ipython_extension(shell: Any) -> None:
    rai = _state.pop("rai", None)
    if rai is not None:
        rai.close()


def _report(step: Any) -> None:
    line = f"rai: step {step.name!r} recorded: {', '.join(step.sent) or 'nothing'}"
    if step.held:
        line += f" (held back {', '.join(step.held)}; see the warning above)"
    print(line)


def _status(r: Any) -> None:
    stats = r.stats()
    try:
        health = r.backend.health()
        health_text = "ok" if getattr(health, "ok", False) else f"down ({getattr(health, 'detail', '')})"
    except Exception as exc:   # a backend without health
        health_text = f"unknown ({type(exc).__name__})"
    print(f"system:   {r.defaults.get('systemid') or '(not set: %rai system <id>)'}")
    print(f"source:   {r.defaults.get('source')}   env: {r.defaults.get('env')}")
    print(f"backend:  {getattr(r.backend, 'name', type(r.backend).__name__)}, {health_text}")
    print(f"events:   {stats['emitted']} emitted, {stats['sent']} sent, {stats['queued']} queued, "
          f"{stats['spooled']} spooled, {stats['rejected']} held back")
    if r.observed:
        print("controls observed here:")
        for o in r.observed:
            print(f"  {o['control_id']}: {o['value']}")
    else:
        print("controls observed here: none yet (rai.observe or @rai.guard)")
    print("verdicts: the control evaluator answers once it runs (build phase 7)")

