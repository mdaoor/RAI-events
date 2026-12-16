"""The recorder on S3 buckets with Object Lock: moto here, and in CI also real MinIO and SeaweedFS
(RAI_TEST_S3="minio=http://localhost:9000,seaweedfs=http://localhost:8333", RAI_TEST_S3_ACCESS_KEY,
RAI_TEST_S3_SECRET_KEY)."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import uuid

import pytest

boto3 = pytest.importorskip("boto3")

from rai_events.backends.file import FileBackend  # noqa: E402
from rai_events.backends.memory import MemoryBackend  # noqa: E402
from rai_events.recorder import IntegrityError, Recorder, S3Store, anchor_pending, verify  # noqa: E402
from rai_events.recorder import chain as chains  # noqa: E402
from rai_events.recorder import layout  # noqa: E402

from test_recorder import ev, recorded_ids  # noqa: E402

KEY = os.environ.get("RAI_TEST_S3_ACCESS_KEY", "testing")
SECRET = os.environ.get("RAI_TEST_S3_SECRET_KEY", "testing")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def moto_endpoint():
    server_mod = pytest.importorskip("moto.server")
    port = _free_port()
    server = server_mod.ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    yield f"http://127.0.0.1:{port}"
    server.stop()


def _targets():
    out = ["moto"]
    for item in filter(None, os.environ.get("RAI_TEST_S3", "").split(",")):
        out.append(item.strip())
    return out


@pytest.fixture(params=_targets())
def s3(request, moto_endpoint):
    if request.param == "moto":
        endpoint, name = moto_endpoint, "moto"
        key, secret = "testing", "testing"
    else:
        name, endpoint = request.param.split("=", 1)
        key, secret = KEY, SECRET
    bucket = f"rai-evidence-{uuid.uuid4().hex[:12]}"
    store = S3Store(bucket, endpoint_url=endpoint, access_key=key, secret_key=secret)
    assert store.create_bucket() is True
    store.target = name
    store.endpoint = endpoint
    store.key, store.secret = key, secret
    return store


def test_bucket_has_object_lock(s3):
    probe = s3.probe()
    assert probe["object_lock"] is True, probe


def test_records_anchors_verifies_with_locks(s3):
    bus = MemoryBackend()
    events = [ev(i, "SYS-1") for i in range(12)] + [ev(50, "SYS-2", kind="control")]
    bus.publish(events)
    stats = Recorder(bus, s3, max_events=5).drain(idle=0.3)
    assert stats["recorded"] == 13
    anchor_pending(s3, "2099-01-01", max_days=1)
    report = verify(s3, system="SYS-1")
    assert report.ok, report.problems
    assert not report.warnings or "Object Lock" not in " ".join(report.warnings)
    key = layout.manifest_key("governance.governance.r0", 0)
    head = s3.head(key)
    assert head["lock_mode"] == "COMPLIANCE" and head["retain_until"] is not None
    with pytest.raises(IntegrityError):
        s3.put(key, b"rewritten")


def test_locked_evidence_cannot_be_deleted(s3):
    bus = MemoryBackend()
    bus.publish([ev(1, "SYS-1", kind="control")])
    Recorder(bus, s3).drain(idle=0.3)
    key = layout.manifest_key("governance.governance.r0", 0)
    version = s3.s3.head_object(Bucket=s3.bucket, Key=key).get("VersionId")
    if not version:
        pytest.skip(f"{s3.target} returns no version ids")
    with pytest.raises(Exception) as caught:
        s3.s3.delete_object(Bucket=s3.bucket, Key=key, VersionId=version)
    assert S3Store._code(caught.value) in ("AccessDenied", "InvalidRequest", "ObjectLocked"), caught.value
    assert s3.get(key)


def test_kill_dash_nine_and_restart_on_s3(s3, tmp_path):
    events = [ev(i, system=f"SYS-{i % 3}") for i in range(300)]
    FileBackend(tmp_path / "bus").publish(events)
    env = dict(os.environ, RAI_EVENTS_BACKEND="file", RAI_EVENTS_FILE_PATH=str(tmp_path / "bus"),
               RAI_EVENTS_EVIDENCE_STORE="s3", RAI_EVENTS_S3_BUCKET=s3.bucket, RAI_EVENTS_S3_ENDPOINT=s3.endpoint,
               RAI_EVENTS_S3_ACCESS_KEY=s3.key, RAI_EVENTS_S3_SECRET_KEY=s3.secret)
    cmd = [sys.executable, "-m", "rai_events.cli", "recorder", "--max-events", "9", "--max-age", "0.3", "--no-anchor"]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 60
    while time.time() < deadline and not any(chains.manifest_keys(s3, "experiment.operational.r0")):
        time.sleep(0.1)
    time.sleep(0.15)                       # somewhere inside the next segments
    proc.send_signal(signal.SIGKILL)
    proc.wait(10)
    done = subprocess.run(cmd + ["--once", "--idle", "0.5"], env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    ids = recorded_ids(s3)
    assert len(ids) == len(set(ids)), "an event was recorded twice"
    assert sorted(ids) == sorted(e["id"] for e in events), "an event was lost"
    anchor_pending(s3, "2099-01-01", max_days=1)
    report = verify(s3)
    assert report.ok, report.problems
