"""The evidence recorder (phase 5): events from the bus into a write-once bucket, hash-chained and anchored daily.

    from rai_events.backends import from_env
    from rai_events.recorder import Recorder, store_from_env, verify

    Recorder(from_env(), store_from_env()).run()          # or: rai-events recorder
    print(verify(store_from_env(), "2026-12-01", "2026-12-11").as_dict())   # or: rai-events verify

Needs the extra `rai-events[recorder]` (boto3 and zstandard) for an S3 bucket; a folder store works without it,
for development only.
"""
from .anchor import anchor_pending, build_anchor
from .merkle import proof, root, verify_proof
from .recorder import Recorder, RecorderError
from .registrar import HttpRegistrar, MemoryRegistrar, NullRegistrar, Registrar, registrar_from_env
from .store import DirStore, IntegrityError, ObjectStore, S3Store, StoreError, store_from_env
from .verify import Report, prove, recorded_events, verify

__all__ = ["Recorder", "RecorderError", "ObjectStore", "S3Store", "DirStore", "StoreError", "IntegrityError",
           "store_from_env", "Registrar", "NullRegistrar", "MemoryRegistrar", "HttpRegistrar", "registrar_from_env",
           "verify", "prove", "recorded_events", "Report", "build_anchor", "anchor_pending", "root", "proof", "verify_proof"]
