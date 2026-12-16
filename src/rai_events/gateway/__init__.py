"""The ingest gateway: producers POST CloudEvents with a token; the gateway checks the token's grants and the schema,
sets authid, and publishes to the bus. `pip install rai-events[gateway]`.
"""
from .core import (BATCH, STRUCTURED, BundleStore, Gateway, GatewayError, LocalSource, RemoteSource, Result, Spool, grants,
                   read_events)

__all__ = ["Gateway", "GatewayError", "BundleStore", "LocalSource", "RemoteSource", "Spool", "Result", "read_events",
           "STRUCTURED", "BATCH", "grants", "create_app"]


def create_app(*args, **kwargs):  # noqa: ANN001, ANN201
    from .app import create_app as _create
    return _create(*args, **kwargs)
