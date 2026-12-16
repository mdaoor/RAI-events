"""Write-once object stores for evidence: any S3 API with Object Lock (SeaweedFS, MinIO, AWS S3), or a folder.

Every write is put-if-absent: writing a key that exists with the same bytes is a no-op, with other bytes it raises
IntegrityError, the alarm the plan asks for. Each object carries its sha256 as metadata so a later check needs no
second read.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
from pathlib import Path
from typing import Iterator, Protocol, runtime_checkable

__all__ = ["ObjectStore", "StoreError", "IntegrityError", "S3Store", "DirStore", "store_from_env"]


class StoreError(RuntimeError):
    """The store failed or refused. `retryable` says whether trying again can help."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class IntegrityError(StoreError):
    """A key already holds different bytes. Evidence is never overwritten, so this needs a person to look."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False)


@runtime_checkable
class ObjectStore(Protocol):
    name: str

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream",
            lock_mode: str | None = None, retain_until: _dt.datetime | None = None) -> bool:
        """Store the bytes once. True when written now, False when the same bytes were already there."""

    def get(self, key: str) -> bytes:
        """The bytes under key; KeyError when there are none."""

    def head(self, key: str) -> dict | None:
        """{size, sha256, lock_mode, retain_until} or None when the key does not exist."""

    def list(self, prefix: str, start_after: str | None = None) -> Iterator[str]:
        """Keys under prefix in lexicographic order, after start_after."""

    def list_dirs(self, prefix: str) -> list[str]:
        """The next path parts under prefix (each ends with /)."""

    def probe(self) -> dict:
        """{object_lock: bool, versioning: str, ...} for the start-up check."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class S3Store:
    """An S3 bucket through boto3 (extra `rai-events[recorder]`). The same code serves SeaweedFS, MinIO and AWS."""

    name = "s3"

    def __init__(self, bucket: str, endpoint_url: str | None = None, region: str | None = None,
                 access_key: str | None = None, secret_key: str | None = None, client=None,
                 timeout: float | str = 30.0) -> None:
        self.bucket = bucket
        if client is None:
            try:
                import boto3
                from botocore.config import Config
            except ImportError as exc:
                raise StoreError('the S3 store needs: pip install "rai-events[recorder]"', retryable=False) from exc
            config = Config(connect_timeout=float(timeout), read_timeout=float(timeout),
                            retries={"max_attempts": 3, "mode": "standard"}, s3={"addressing_style": "path"},
                            request_checksum_calculation="when_required",
                            response_checksum_validation="when_required")
            client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region or "us-east-1",
                                  aws_access_key_id=access_key or None, aws_secret_access_key=secret_key or None,
                                  config=config)
        self.s3 = client

    @staticmethod
    def _code(exc: Exception) -> str:
        return str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))

    def _fail(self, exc: Exception, what: str) -> StoreError:
        code = self._code(exc)
        return StoreError(f"S3 {what} failed: {exc}", retryable=code not in ("AccessDenied", "NoSuchBucket",
                                                                               "InvalidRequest", "InvalidArgument"))

    def create_bucket(self) -> bool:
        """Make the bucket with Object Lock and versioning on (they can only be set when it is made).
        False when it already existed."""
        try:
            self.s3.create_bucket(Bucket=self.bucket, ObjectLockEnabledForBucket=True)
            return True
        except Exception as exc:
            if self._code(exc) in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                return False
            raise self._fail(exc, "create bucket") from exc

    def head(self, key: str) -> dict | None:
        try:
            r = self.s3.head_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            if self._code(exc) in ("404", "NoSuchKey", "NotFound"):
                return None
            raise self._fail(exc, f"head {key}") from exc
        until = r.get("ObjectLockRetainUntilDate")
        return {"size": r.get("ContentLength"), "sha256": (r.get("Metadata") or {}).get("sha256"),
                "lock_mode": r.get("ObjectLockMode"), "retain_until": until}

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream",
            lock_mode: str | None = None, retain_until: _dt.datetime | None = None) -> bool:
        sha = _sha(data)
        found = self.head(key)
        if found is not None:
            if found.get("sha256") == sha:
                return False
            if found.get("sha256") is None and _sha(self.get(key)) == sha:
                return False
            raise IntegrityError(f"{key} already holds other bytes (stored sha256 {found.get('sha256')}, new {sha})")
        args = {"Bucket": self.bucket, "Key": key, "Body": data, "ContentType": content_type,
                "Metadata": {"sha256": sha},
                "ContentMD5": base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()}
        if lock_mode and retain_until:
            args.update(ObjectLockMode=lock_mode, ObjectLockRetainUntilDate=retain_until)
        try:
            self.s3.put_object(**args)
        except Exception as exc:
            raise self._fail(exc, f"put {key}") from exc
        return True

    def get(self, key: str) -> bytes:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:
            if self._code(exc) in ("404", "NoSuchKey", "NotFound"):
                raise KeyError(key) from exc
            raise self._fail(exc, f"get {key}") from exc

    def list(self, prefix: str, start_after: str | None = None) -> Iterator[str]:
        args = {"Bucket": self.bucket, "Prefix": prefix}
        if start_after:
            args["StartAfter"] = start_after
        while True:
            try:
                r = self.s3.list_objects_v2(**args)
            except Exception as exc:
                raise self._fail(exc, f"list {prefix}") from exc
            for item in r.get("Contents", []):
                yield item["Key"]
            if not r.get("IsTruncated"):
                return
            args.pop("StartAfter", None)
            args["ContinuationToken"] = r["NextContinuationToken"]

    def list_dirs(self, prefix: str) -> list[str]:
        out: list[str] = []
        args = {"Bucket": self.bucket, "Prefix": prefix, "Delimiter": "/"}
        while True:
            try:
                r = self.s3.list_objects_v2(**args)
            except Exception as exc:
                raise self._fail(exc, f"list {prefix}") from exc
            out.extend(p["Prefix"] for p in r.get("CommonPrefixes", []))
            if not r.get("IsTruncated"):
                return sorted(out)
            args["ContinuationToken"] = r["NextContinuationToken"]

    def probe(self) -> dict:
        try:
            lock = self.s3.get_object_lock_configuration(Bucket=self.bucket)
            enabled = lock.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") == "Enabled"
        except Exception as exc:
            if self._code(exc) in ("NoSuchBucket", "AccessDenied"):
                raise self._fail(exc, "Object Lock check") from exc
            enabled = False
        try:
            versioning = self.s3.get_bucket_versioning(Bucket=self.bucket).get("Status", "Off")
        except Exception:
            versioning = "unknown"
        return {"store": "s3", "bucket": self.bucket, "object_lock": enabled, "versioning": versioning}


class DirStore:
    """A folder, for development and tests. It refuses overwrites like the bucket does, but nothing stops a person
    from deleting files, so the recorder only accepts it with allow_unlocked=True."""

    name = "dir"

    def __init__(self, path: str | os.PathLike) -> None:
        self.root = Path(path)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if key.startswith("/") or ".." in key.split("/"):
            raise StoreError(f"unsafe key {key!r}", retryable=False)
        return self.root / "objects" / key

    def _meta(self, key: str) -> Path:
        return self.root / "meta" / (key + ".json")

    def head(self, key: str) -> dict | None:
        path = self._path(key)
        if not path.is_file():
            return None
        meta = json.loads(self._meta(key).read_text()) if self._meta(key).is_file() else {}
        until = meta.get("retain_until")
        return {"size": path.stat().st_size, "sha256": meta.get("sha256"), "lock_mode": meta.get("lock_mode"),
                "retain_until": _dt.datetime.fromisoformat(until) if until else None}

    def put(self, key: str, data: bytes, *, content_type: str = "application/octet-stream",
            lock_mode: str | None = None, retain_until: _dt.datetime | None = None) -> bool:
        path = self._path(key)
        sha = _sha(data)
        if path.is_file():
            if _sha(path.read_bytes()) == sha:
                return False
            raise IntegrityError(f"{key} already holds other bytes")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        meta = self._meta(key)
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"sha256": sha, "content_type": content_type, "lock_mode": lock_mode,
                                    "retain_until": retain_until.isoformat() if retain_until else None}))
        os.replace(tmp, path)
        return True

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise KeyError(key)
        return path.read_bytes()

    def list(self, prefix: str, start_after: str | None = None) -> Iterator[str]:
        base = self.root / "objects"
        folder = base / prefix.rsplit("/", 1)[0] if "/" in prefix else base
        if not folder.is_dir():
            return
        keys = sorted(str(p.relative_to(base)).replace(os.sep, "/") for p in folder.rglob("*")
                      if p.is_file() and not p.name.endswith(".tmp"))
        for key in keys:
            if key.startswith(prefix) and (start_after is None or key > start_after):
                yield key

    def list_dirs(self, prefix: str) -> list[str]:
        out = set()
        for key in self.list(prefix):
            rest = key[len(prefix):]
            if "/" in rest:
                out.add(prefix + rest.split("/", 1)[0] + "/")
        return sorted(out)

    def probe(self) -> dict:
        return {"store": "dir", "path": str(self.root), "object_lock": False, "versioning": "Off"}


def store_from_env(environ: dict[str, str] | None = None) -> ObjectStore:
    """RAI_EVENTS_EVIDENCE_STORE=s3 (default) or dir. For s3: RAI_EVENTS_S3_BUCKET (default rai-evidence),
    RAI_EVENTS_S3_ENDPOINT, RAI_EVENTS_S3_REGION, RAI_EVENTS_S3_ACCESS_KEY, RAI_EVENTS_S3_SECRET_KEY (or the usual
    AWS_* variables). For dir: RAI_EVENTS_EVIDENCE_PATH."""
    env = os.environ if environ is None else environ
    kind = env.get("RAI_EVENTS_EVIDENCE_STORE", "s3").strip().lower()
    if kind == "dir":
        return DirStore(env.get("RAI_EVENTS_EVIDENCE_PATH", ".rai-evidence"))
    if kind != "s3":
        raise StoreError(f"unknown evidence store {kind!r}: use s3 or dir", retryable=False)
    return S3Store(bucket=env.get("RAI_EVENTS_S3_BUCKET", "rai-evidence"),
                   endpoint_url=env.get("RAI_EVENTS_S3_ENDPOINT"), region=env.get("RAI_EVENTS_S3_REGION"),
                   access_key=env.get("RAI_EVENTS_S3_ACCESS_KEY"), secret_key=env.get("RAI_EVENTS_S3_SECRET_KEY"))
