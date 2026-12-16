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
    rai-events registry serve --db sqlite:///registry.db --people people.yaml [--with-gateway]
    rai-events registry export --format xregistry|folder --out PATH      # import takes the same formats
    rai-events registry producer loan-api --types 'acme.loan.*' --systems SYS --sources '*'
    rai-events gateway --registry https://registry.example --spool /var/spool/rai-events
    rai-events handover events credit.handover.yaml --old-git origin/main --gates G1,G2   # ai-handover in CI

emit uses the backend from RAI_EVENTS_BACKEND (default file in ./.rai-events) and waits for the send; if the sink is
down the event goes to the spool and emit says so (exit code 0, since the event is safe on disk), unless --strict.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .envelope import EventError, check, complete, iter_ndjson, store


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


def cmd_handover(args: argparse.Namespace) -> int:
    """`handover events NEW [--old FILE | --old-git REF]`: the events of one handover version, sent or printed."""
    from .handover import HandoverError
    from .handover.events import gate_results, handover_events
    from .integrations import ci
    ctx = ci.ci_context()
    try:
        new = ci.load(args.file)
        old = ci.load(args.old) if args.old else (ci.load_at_ref(args.file, args.old_git) if args.old_git else None)
        gates = {}
        if args.gates:
            try:
                gates = gate_results(new, [g.strip() for g in args.gates.split(",") if g.strip()])
            except HandoverError as exc:
                print(f"handover: gate results need ai-handover: {exc}. Install it, or leave out --gates",
                      file=sys.stderr)
                return 2
        version = args.version or ctx["version"]
        if not version:
            print("handover: give --version (the commit, or the handover's own version)", file=sys.stderr)
            return 2
        events = handover_events(new, old, handover_version=version, author=args.author or ctx["author"] or "unknown",
                                 source=args.source, env=args.env, gates=gates, ci_run_url=ctx["ci_run_url"],
                                 tool_version=f"rai-events {__version__}")
    except (OSError, ValueError) as exc:
        print(f"handover: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        for e in events:
            print(json.dumps(e, sort_keys=False))
        return 0
    from .sdk import RaiEvents
    rai = RaiEvents.from_env(source=args.source, env=args.env, retries=args.retries)
    for e in events:
        rai.emit(e)
    sent = rai.flush(args.timeout)
    stats = rai.stats()
    rai.close(args.timeout)
    print(f"{len(events)} event(s) for {new.system_id} (version {version}): "
          f"{stats['sent']} sent, {stats['spooled']} spooled", file=sys.stderr)
    failed = [g for g, r in gates.items() if not r["passed"]]
    if failed and args.fail_on_gates:
        print(f"handover: gate(s) not ready: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0 if sent or not args.strict else 3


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


def _rules_and_context(args: argparse.Namespace):
    import os

    from .controls import ServerContext, StaticContext, load_rules, starter_rules
    url = getattr(args, "server", None) or os.environ.get("RAI_EVENTS_CONTROLS_URL")
    token = os.environ.get("RAI_EVENTS_CONTROLS_TOKEN") or os.environ.get("RAI_EVENTS_TOKEN")
    server = ServerContext(url, token or "") if url else None
    if getattr(args, "rules", None):
        rules = load_rules(args.rules)
    elif server:
        rules = server.rules()
    else:
        rules = starter_rules()
    if server:
        return rules, server
    contexts = {}
    if getattr(args, "context", None):
        contexts = json.loads(_read_text(args.context))
    return rules, StaticContext(contexts, rules)


def _read_text(spec: str) -> str:
    if spec == "-":
        return sys.stdin.read()
    from pathlib import Path
    return Path(spec[1:] if spec.startswith("@") else spec).read_text(encoding="utf-8")


def cmd_controls(args: argparse.Namespace) -> int:
    from .controls import RuleError
    from .controls.service import evaluate_events
    try:
        rules, ctx = _rules_and_context(args)
    except RuleError as exc:
        for p in exc.problems:
            print(p, file=sys.stderr)
        return 1
    if args.action == "check":
        from .controls.coverage import check_rules, summary
        problems = check_rules(rules)
        for p in problems:
            print(p, file=sys.stderr)
        if args.json:
            print(json.dumps({"version": rules.version, "rules": summary(rules)}, indent=2))
        else:
            print(f"rules {rules.version}: {len(rules)} rules, {len(problems)} problems")
            for row in summary(rules):
                gate = f"blocks {row['block_gate']}" if row["block_gate"] else "reports only"
                print(f"  {row['id']:<18} {row['kind']:<12} {gate:<12} {row['observed']}")
        return 1 if problems else 0
    if args.action == "bundle":
        from .controls import bundle
        print(json.dumps(bundle([r.raw for r in rules], rules.version), indent=2, default=str))
        return 0
    events = list(iter_ndjson(_read_text(args.events).splitlines())) if args.events else []
    contexts = {}
    for e in events:
        sid = str(e.get("systemid") or (e.get("data") or {}).get("system_id") or "")
        if sid:
            contexts[sid] = ctx.context(sid)
    verdicts = evaluate_events(rules, events, contexts)
    if args.json:
        print(json.dumps([v.data() for v in verdicts], indent=2, default=str))
    else:
        for v in verdicts:
            print(f"{v.system_id}  {v.control_id:<18} {v.verdict:<15} {v.reason}".rstrip())
    return 1 if args.fail_on and any(v.verdict in args.fail_on for v in verdicts) else 0


def cmd_evaluator(args: argparse.Namespace) -> int:
    import logging
    import os
    import signal
    import threading

    from .backends import from_env as backend_from_env
    from .controls import ControlEvaluator, ContextError, SqliteFacts
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        rules, ctx = _rules_and_context(args)
    except ContextError as exc:
        print(f"evaluator: {exc}", file=sys.stderr)
        return 2
    facts = SqliteFacts(args.state or os.environ.get("RAI_EVENTS_EVALUATOR_STATE", "rai-evaluator.sqlite"))
    backend = backend_from_env()
    ev = ControlEvaluator(backend, ctx, rules=rules, facts=facts, group=args.group,
                          env=os.environ.get("RAI_EVENTS_ENV", "prod"), tick_every=args.tick)
    if args.once:
        stats = ev.drain(idle=args.idle)
        ev.tick()
        backend.close()
    else:
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        stats = ev.run(stop)
    facts.close()
    print(json.dumps(stats))
    return 0


def _registry(args: argparse.Namespace):  # noqa: ANN202
    from .registry import Registry
    return Registry(args.db or os.environ.get("RAI_REGISTRY_DB", "sqlite:///rai-registry.db"))


def _cli_person():  # noqa: ANN202
    """The command line acts as the operator who runs it: a schema admin who is not an approver."""
    from .registry import Person
    return Person(os.environ.get("RAI_REGISTRY_ACTOR") or f"cli:{getpass.getuser()}", {"schema_admin"})


def cmd_registry(args: argparse.Namespace) -> int:
    from .registry import People, RegistryError
    if args.action == "serve":
        import uvicorn
        from .registry import create_app
        reg = _registry(args)
        people = People.from_file(args.people or os.environ.get("RAI_REGISTRY_PEOPLE", "people.yaml"))
        gateway = None
        if args.with_gateway:
            from .backends import from_env
            from .gateway import Gateway, LocalSource, Spool
            gateway = Gateway(from_env(), LocalSource(reg), spool=Spool(args.spool) if args.spool else None)
        uvicorn.run(create_app(reg, people, gateway=gateway), host=args.host, port=args.port,
                    proxy_headers=True, forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))
        return 0
    reg = _registry(args)
    try:
        if args.action == "export":
            from .registry.xregistry import export_folder, export_xregistry
            if args.format == "folder":
                print(json.dumps({"written": export_folder(reg, args.out)}))
            else:
                text = json.dumps(export_xregistry(reg), indent=2)
                Path(args.out).write_text(text, encoding="utf-8") if args.out != "-" else print(text)
            return 0
        if args.action == "import":
            from .registry.xregistry import import_folder, import_xregistry
            if args.format == "folder":
                report = import_folder(reg, _cli_person(), args.path)
            else:
                report = import_xregistry(reg, _cli_person(), _json_arg("@" + args.path))
            print(json.dumps(report, indent=2))
            return 1 if report.get("refused") else 0
        if args.action == "producer":
            if args.revoke:
                print(json.dumps(reg.revoke_producer(_cli_person(), args.id)))
                return 0
            view, token = reg.create_producer(_cli_person(), args.id, name=args.name or "", sources=args.sources,
                                              types=args.types, systems=args.systems)
            print(json.dumps({"producer": view, "token": token}, indent=2))
            print("The token is shown once; only its SHA-256 is kept.", file=sys.stderr)
            return 0
        if args.action == "hash-token":
            import hashlib
            token = getpass.getpass("token: ") if not args.id else args.id
            print(hashlib.sha256(token.encode()).hexdigest())
            return 0
    except RegistryError as exc:
        print(f"{exc.detail}" + "".join(f"\n  - {p}" for p in exc.problems), file=sys.stderr)
        return 1
    return 2


def cmd_gateway(args: argparse.Namespace) -> int:
    import uvicorn

    from .backends import from_env
    from .gateway import Gateway, RemoteSource, Spool, create_app
    url = args.registry or os.environ.get("RAI_REGISTRY_URL")
    token = os.environ.get("RAI_REGISTRY_TOKEN")
    if not url or not token:
        print("set --registry (or RAI_REGISTRY_URL) and RAI_REGISTRY_TOKEN, a token with the service role",
              file=sys.stderr)
        return 2
    gateway = Gateway(from_env(), RemoteSource(url, token, ttl=args.ttl),
                      spool=Spool(args.spool) if args.spool else None)
    uvicorn.run(create_app(gateway), host=args.host, port=args.port, proxy_headers=True,
                forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))
    return 0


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

    hv = sub.add_parser("handover", help="send the events of a handover version (for ai-handover in CI)")
    hv.add_argument("what", choices=["events"])
    hv.add_argument("file", help="the handover file (YAML or JSON) as it is now")
    old = hv.add_mutually_exclusive_group()
    old.add_argument("--old", help="the version before, as a file")
    old.add_argument("--old-git", metavar="REF", help="the version before, read from git at this ref")
    hv.add_argument("--version", help="handover version (default: the CI commit)")
    hv.add_argument("--author", help="who changed it (default: the CI actor)")
    hv.add_argument("--gates", help="comma-separated gates to validate with ai-handover, e.g. G1,G2")
    hv.add_argument("--fail-on-gates", action="store_true", help="exit 1 when a validated gate is not ready")
    hv.add_argument("--source", default="/ai-handover/ci")
    hv.add_argument("--env", default="dev")
    hv.add_argument("--dry-run", action="store_true", help="print the events instead of sending them")
    hv.add_argument("--strict", action="store_true", help="exit 3 when the bus is down and events were spooled")
    hv.add_argument("--retries", type=int, default=3)
    hv.add_argument("--timeout", type=float, default=10.0)
    hv.set_defaults(func=cmd_handover)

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

    c = sub.add_parser("controls", help="check control rules, or evaluate events against them")
    c.add_argument("action", choices=["check", "eval", "bundle"])
    c.add_argument("--rules", help="a rules file or folder (default: the server's bundle, else the starter catalog)")
    c.add_argument("--events", help="with eval: NDJSON events, @file or - for stdin")
    c.add_argument("--context", help="with eval: JSON {system_id: context}, @file")
    c.add_argument("--server", help="RAI server URL for rules and contexts (default RAI_EVENTS_CONTROLS_URL)")
    c.add_argument("--json", action="store_true")
    c.add_argument("--fail-on", action="append", choices=["fail", "missing", "stale"],
                   help="exit 1 when any verdict is one of these (repeatable; for CI)")
    c.set_defaults(func=cmd_controls)

    ev = sub.add_parser("evaluator", help="evaluate controls as events arrive and publish the verdicts")
    ev.add_argument("--group", default="control-evaluator")
    ev.add_argument("--rules", help="rules file or folder instead of the server's bundle")
    ev.add_argument("--server", help="RAI server URL (default RAI_EVENTS_CONTROLS_URL)")
    ev.add_argument("--state", help="SQLite file for facts and last verdicts (default RAI_EVENTS_EVALUATOR_STATE)")
    ev.add_argument("--tick", type=float, default=3600.0, help="re-evaluate everything this often, in seconds")
    ev.add_argument("--once", action="store_true", help="evaluate what is waiting, then exit")
    ev.add_argument("--idle", type=float, default=2.0)
    ev.set_defaults(func=cmd_evaluator)

    rg = sub.add_parser("registry", help="the schema registry: serve its API and admin page, export, import, producers")
    rs = rg.add_subparsers(dest="action", required=True)
    for name, help_ in (("serve", "run the API and admin page"), ("export", "write the schemas out"),
                        ("import", "read schemas in as drafts"), ("producer", "add or revoke a producer token"),
                        ("hash-token", "print the SHA-256 of a token, for the people file")):
        a = rs.add_parser(name, help=help_)
        a.add_argument("--db", help="SQLAlchemy URL (default RAI_REGISTRY_DB or sqlite:///rai-registry.db)")
        if name == "serve":
            a.add_argument("--people", help="people file (default RAI_REGISTRY_PEOPLE or people.yaml)")
            a.add_argument("--host", default="127.0.0.1")
            a.add_argument("--port", type=int, default=8090)
            a.add_argument("--with-gateway", action="store_true", help="also take events on POST /v1/events")
            a.add_argument("--spool", help="with --with-gateway: spool folder for when the bus is down")
        elif name == "export":
            a.add_argument("--format", choices=["xregistry", "folder"], default="xregistry")
            a.add_argument("--out", default="-", help="file (xregistry) or folder; - prints xregistry JSON")
        elif name == "import":
            a.add_argument("--format", choices=["xregistry", "folder"], default="xregistry")
            a.add_argument("path")
        elif name == "producer":
            a.add_argument("id")
            a.add_argument("--name")
            a.add_argument("--sources", nargs="+", default=["*"])
            a.add_argument("--types", nargs="+", default=[])
            a.add_argument("--systems", nargs="+", default=[])
            a.add_argument("--revoke", action="store_true")
        else:
            a.add_argument("id", nargs="?", help="the token (default: asked without echo)")
    rg.set_defaults(func=cmd_registry)

    gw = sub.add_parser("gateway", help="take events over HTTP with producer tokens and publish them to the bus")
    gw.add_argument("--registry", help="registry URL (default RAI_REGISTRY_URL); token in RAI_REGISTRY_TOKEN")
    gw.add_argument("--host", default="127.0.0.1")
    gw.add_argument("--port", type=int, default=8091)
    gw.add_argument("--ttl", type=float, default=30.0, help="seconds between schema and producer refreshes")
    gw.add_argument("--spool", help="folder for accepted events while the bus is down")
    gw.set_defaults(func=cmd_gateway)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
