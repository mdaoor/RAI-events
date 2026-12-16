"""RAI evidence events: CloudEvents for the whole AI lifecycle, recorded as evidence.

    from rai_events import RaiEvents
    from rai_events.blocks import ModelRef, Metric

    with RaiEvents.from_env() as rai:
        rai.emit("rai.training.completed", {"run_id": "r-812", "model": ModelRef("credit-gbm", "3.5.0"),
                                            "metrics": [Metric("auc", 0.823)]})
"""
__version__ = "0.1.0"

from .envelope import EventError, check, complete, make_event, store, validate_event  # noqa: E402
from .journey import RaiEventsWarning, Step, code_ref, current_step  # noqa: E402
from .sdk import QueueFull, RaiEvents, RaiEventsClient  # noqa: E402

__all__ = ["__version__", "RaiEvents", "RaiEventsClient", "QueueFull", "EventError", "make_event", "complete",
           "check", "validate_event", "store", "Step", "RaiEventsWarning", "code_ref", "current_step"]


def load_ipython_extension(shell):  # noqa: ANN001 - `%load_ext rai_events`
    from .jupyter import load_ipython_extension as load
    load(shell)


def unload_ipython_extension(shell):  # noqa: ANN001
    from .jupyter import unload_ipython_extension as unload
    unload(shell)
