"""rai-events command line.

    rai-events emit --type rai.killswitch.tested --data @drill.json --system-id SYS --env prod
    rai-events validate events.ndjson              # or - for stdin; one event per line, or a JSON array
    rai-events types [--stage inference]
    rai-events schema rai.training.completed
    rai-events codegen handover --design handover.design.json --out src/rai_events/handover/v3_10 [--check]
    rai-events recorder [--once] [--init-bucket]   # events from the bus into the evidence bucket
    rai-events verify --from 2026-12-01 --to 2026-12-11 [--system SYS]
    rai-events anchor [--date 2026-12-11] [--register]
    rai-events prove --system SYS --date 2026-12-11 --event EVENT_ID

emit uses the backend from RAI_EVENTS_BACKEND (default file in ./.rai-events) and waits for the send; if the sink is
down the event goes to the spool and emit says so (exit code 0, since the event is safe on disk), unless --strict.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .envelope import EventError, check, complete, store


def _json_arg(value: str) -> Any:
    if value.startswith("@"):
        name = value[1:]
        text = sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")
        return json.loads(text)
    return json.loads(value)


def _read_events(path: str) -> list[dict]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    stripped = text.lstrip()
    if stripped.startswith("["):
        return json.loads(stripped)
    if stripped.startswith("{") and "\n{" not in stripped.strip():
        return [json.loads(stripped)]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def cmd_emit(args: argparse.Namespace) -> int:
    from .sdk import RaiEvents
    data = _json_arg(args.data) if args.data else {}
    extra = {}
    for item in args.attr or []:
        key, _, value = item.partition("=")
        extra[key] = value
    overrides: dict[str, Any] = {"retries": args.retries}
    for key in ("source", "env", "systemid", "release", "sensitivity"):
        value = getattr(args, key)
        if value:
            overrides[key] = value
    rai = RaiEvents.from_env(**overrides)
    try:
        event_id = rai.emit(args.type, data, subject=args.subject, **extra)
        rai.flush(args.timeout)
    except EventError as exc:
        rai.close(0.1)
        for p in exc.problems:
            print(f"invalid: {p}", file=sys.stderr)
        return 2
    stats = rai.stats()
    rai.close(args.timeout)
    if stats["sent"]:
        print(event_id)
        return 0
    print(f"{event_id} spooled in {rai.spool} ({stats['last_error']})", file=sys.stderr)
    return 3 if args.strict else 0


def cmd_validate(args: argparse.Namespace) -> int:
    events = _read_events(args.file)
    bad = 0
    for n, event in enumerate(events, 1):
        problems = check(complete(event) if args.complete else event)
        label = f"{n}: {event.get('type', '?')} {event.get('id', '')}".rstrip()
        if problems:
            bad += 1
            for p in problems:
                print(f"{label}: {p}")
        elif args.verbose:
            print(f"{label}: ok")
    print(f"{len(events) - bad} of {len(events)} events valid", file=sys.stderr)
    return 1 if bad else 0


def cmd_types(args: argparse.Namespace) -> int:
    s = store()
    for t in s.types():
        info = s.info(t) or {}
        if args.stage and info.get("stage") != args.stage:
            continue
        print(f"{t}\t{info.get('stage')}\t{info.get('evidenceclass')}\t{info.get('version')}")
    return 0


def cmd_schema(args: argparse.Namespace) -> int:
    try:
        print(json.dumps(store().schema(args.type), indent=2, ensure_ascii=False))
    except KeyError as exc:
        print(exc.args[0], file=sys.stderr)
        return 2
    return 0


def cmd_codegen(args: argparse.Namespace) -> int:
    from .handover import codegen
    try:
        stale = codegen.write(args.design, args.out, check=args.check)
    except (OSError, ValueError, KeyError) as exc:
        print(f"codegen: {exc}", file=sys.stderr)
        return 2
    if args.check:
        for path in stale:
            print(f"stale: {path}", file=sys.stderr)
        if stale:
            print("the handover classes do not match the design: run rai-events codegen handover", file=sys.stderr)
        return 1 if stale else 0
    print(f"wrote {len(stale)} file(s) to {args.out}" if stale else f"{args.out} is up to date")
    return 0


def _recorder_parts(args: argparse.Namespace):
    import os

    from .backends import from_env as backend_from_env
    from .recorder import registrar_from_env, store_from_env
    env = dict(os.environ)
    if env.get("RAI_EVENTS_BACKEND", "file").strip().lower() == "valkey":
        # a live recorder holds events up to max_age before it acks; another must not take them over sooner
        env.setdefault("RAI_EVENTS_VALKEY_CLAIM_IDLE_MS", str(int(max(60.0, 2 * args.max_age) * 1000)))
    return backend_from_env(env), store_from_env(env), registrar_from_env(env)


def cmd_recorder(args: argparse.Namespace) -> int:
    import logging
    import signal
    import threading

    from .recorder import Recorder, S3Store, StoreError, store_from_env
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.init_bucket:
        store = store_from_env()
        if not isinstance(store, S3Store):
            print("--init-bucket needs RAI_EVENTS_EVIDENCE_STORE=s3", file=sys.stderr)
            return 2
        made = store.create_bucket()
        print(json.dumps(dict(store.probe(), created=made)))
        return 0
    backend, store, registrar = _recorder_parts(args)
    rec = Recorder(backend, store, group=args.group, stages=args.stage or None, instance=args.instance,
                   max_age=args.max_age, max_events=args.max_events, max_bytes=args.max_bytes, registrar=registrar,
                   allow_unlocked=args.allow_unlocked, anchor=not args.no_anchor)
    try:
        if args.once:
            stats = rec.drain(idle=args.idle)
            backend.close()
        else:
            stop = threading.Event()
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: stop.set())
            stats = rec.run(stop)
    except StoreError as exc:
        print(f"recorder: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(stats))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .recorder import store_from_env, verify
    report = verify(store_from_env(), args.date_from, args.date_to, args.system, check_lock=not args.no_lock_check)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        for p in report.problems:
            print(f"problem: {p}")
        for w in report.warnings:
            print(f"warning: {w}")
        c = report.counts
        print(f"{'ok' if report.ok else 'FAILED'}: {c['chains']} chains, {c['manifests']} manifests, "
              f"{c['segments']} segments, {c['events']} events, {c['anchors']} anchors, {c['digests']} digests, "
              f"{c['orphans']} orphans", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_anchor(args: argparse.Namespace) -> int:
    import datetime as _dt

    from .recorder import anchor_pending, build_anchor, registrar_from_env, store_from_env
    store, registrar = store_from_env(), registrar_from_env()
    if args.date:
        records = [build_anchor(store, args.date)]
    else:
        records = anchor_pending(store, _dt.datetime.now(_dt.timezone.utc).date().isoformat())
    for record in records:
        if record.get("written", True) or args.register:
            registrar.anchor(record)
        print(json.dumps({"date": record["date"], "sha256": record["sha256"], "written": record.get("written", True),
                          "manifests": len(record["anchor"]["manifests"]), "events": record["anchor"]["events"]}))
    if not records:
        print("no day waits for an anchor", file=sys.stderr)
    return 0


def cmd_prove(args: argparse.Namespace) -> int:
    from .recorder import prove, store_from_env
    try:
        result = prove(store_from_env(), args.system, args.date, args.event)
    except KeyError as exc:
        print(exc.args[0], file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["valid"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rai-events", description="RAI evidence events")
    ap.add_argument("--version", action="version", version=f"rai-events {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    e = sub.add_parser("emit", help="send one event")
    e.add_argument("--type", required=True)
    e.add_argument("--data", help="JSON, or @file, or @- for stdin")
    e.add_argument("--source", help="default RAI_EVENTS_SOURCE")
    e.add_argument("--env", help="dev, test, staging or prod (default RAI_EVENTS_ENV or dev)")
    e.add_argument("--system-id", dest="systemid")
    e.add_argument("--release")
    e.add_argument("--subject")
    e.add_argument("--sensitivity", choices=["public", "internal", "confidential"])
    e.add_argument("--attr", action="append", metavar="NAME=VALUE", help="extension attribute, repeatable")
    e.add_argument("--timeout", type=float, default=10.0)
    e.add_argument("--retries", type=int, default=3)
    e.add_argument("--strict", action="store_true", help="exit 3 when the event was spooled instead of sent")
    e.set_defaults(func=cmd_emit)

    v = sub.add_parser("validate", help="check events against the envelope and their schemas")
    v.add_argument("file", help="NDJSON, a JSON array or one event; - for stdin")
    v.add_argument("--complete", action="store_true", help="fill SDK-owned attributes before checking")
    v.add_argument("-v", "--verbose", action="store_true")
    v.set_defaults(func=cmd_validate)

    t = sub.add_parser("types", help="list event types")
    t.add_argument("--stage")
    t.set_defaults(func=cmd_types)

    s = sub.add_parser("schema", help="print the data schema of one type")
    s.add_argument("type")
    s.set_defaults(func=cmd_schema)

    g = sub.add_parser("codegen", help="generate the handover classes from a handover design")
    g.add_argument("what", choices=["handover"])
    g.add_argument("--design", required=True, help="handover.design.json, or the design.json kept beside the classes")
    g.add_argument("--out", required=True, help="package folder, e.g. src/rai_events/handover/v3_10")
    g.add_argument("--check", action="store_true", help="write nothing; exit 1 when the classes are stale")
    g.set_defaults(func=cmd_codegen)

    r = sub.add_parser("recorder", help="record events from the bus as evidence in the bucket")
    r.add_argument("--group", default="evidence-recorder")
    r.add_argument("--stage", action="append", help="only these stages (repeatable; default all but dlq)")
    r.add_argument("--instance", help="this recorder's name in chain ids (default RAI_EVENTS_RECORDER_INSTANCE or r0)")
    r.add_argument("--max-age", type=float, default=300.0, help="close a segment after this many seconds")
    r.add_argument("--max-events", type=int, default=10_000)
    r.add_argument("--max-bytes", type=int, default=8 * 1024 * 1024)
    r.add_argument("--once", action="store_true", help="record what is waiting, then exit")
    r.add_argument("--idle", type=float, default=2.0, help="with --once: stop after this many idle seconds")
    r.add_argument("--no-anchor", action="store_true", help="leave daily anchors to `rai-events anchor`")
    r.add_argument("--allow-unlocked", action="store_true", help="accept a store without Object Lock (development)")
    r.add_argument("--init-bucket", action="store_true", help="create the bucket with Object Lock on, then exit")
    r.set_defaults(func=cmd_recorder)

    vf = sub.add_parser("verify", help="check that the recorded evidence is complete and unchanged")
    vf.add_argument("--from", dest="date_from", help="first day, YYYY-MM-DD (default: everything)")
    vf.add_argument("--to", dest="date_to", help="last day, YYYY-MM-DD")
    vf.add_argument("--system", help="check this system's digests too")
    vf.add_argument("--no-lock-check", action="store_true")
    vf.add_argument("--json", action="store_true")
    vf.set_defaults(func=cmd_verify)

    an = sub.add_parser("anchor", help="write the daily anchors that are due")
    an.add_argument("--date", help="build (or read back) this day's anchor only")
    an.add_argument("--register", action="store_true", help="send the anchor to the RAI server even if it existed")
    an.set_defaults(func=cmd_anchor)

    pr = sub.add_parser("prove", help="Merkle proof that one event of a system is in the evidence")
    pr.add_argument("--system", required=True)
    pr.add_argument("--date", required=True)
    pr.add_argument("--event", required=True)
    pr.set_defaults(func=cmd_prove)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
