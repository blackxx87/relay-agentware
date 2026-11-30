"""Command-line entry points for the agent, its sandbox and its operator."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
import time

from relay.agent import process_next, readback
from relay.board import Board
from relay.catalog import CATALOG, cases, initialize, read_input
from relay.proof import export_proof, verify_proof
from relay.inbox import FileInbox


def show(value):
    print(json.dumps(value, ensure_ascii=True, sort_keys=True), flush=True)


def observed_loop(board, args):
    epoch = args.epoch if args.epoch is not None else board.status()["epoch"]
    inbox = FileInbox(args.inbox) if args.inbox else None
    if inbox and not args.continuous:
        raise ValueError("--inbox requires --continuous")
    remaining = args.drain

    def stall_write():
        board.trace("adapter_stalled", None, {"stage": "before board transaction"})
        Event().wait()

    faults = {"write": stall_write} if args.stall_write else None
    if inbox:
        board.trace("inbox_watching", None, {"transport":"connector JSON", "epoch":epoch})
    for job in board.unverified_receipts():
        show(readback(board, job, {}))
    while board.is_active(epoch):
        if inbox:
            inbox.scan(board, epoch)
        result = process_next(board, prewrite=args.prewrite, preread=args.preread,
                              faults=faults, expected_epoch=epoch)
        if result:
            show(result)
            if remaining:
                remaining -= 1
                if not remaining:
                    return
        if result is None:
            if not args.continuous:
                return
            time.sleep(0.10)


def demo(args):
    catalog = cases(args.catalog)
    targets = list(catalog) if args.scenario == "all" else [args.scenario]
    args.output.mkdir(parents=True, exist_ok=True)
    for key in targets:
        case = catalog[key]
        board = Board(args.output / (key + ".sqlite"))
        initialize(board, case)
        outcome = []
        while result := process_next(board):
            outcome.append(result)
        listing = board.status()
        report = {
            "scenario": key, "label": case["label"], "outcomes": outcome,
            "observed": listing["observed"], "reviews": listing["reviews"],
        }
        (args.output / (key + ".trace.json")).write_text(
            json.dumps(board.audit(), indent=2, ensure_ascii=True) + "\n", encoding="utf-8",
        )
        show(report)


def tail(board, follow):
    cursor = 0
    while True:
        for entry in board.audit(cursor):
            show(entry)
            cursor = entry["seq"]
        if not follow:
            break
        time.sleep(0.20)


def build_parser():
    parser = argparse.ArgumentParser(prog="python3 -m relay")
    commands = parser.add_subparsers(dest="command", required=True)
    cases_args = commands.add_parser("cases", help="list the twelve operational cases")
    demo_args = commands.add_parser("demo", help="run a case or all cases on fresh boards")
    demo_args.add_argument("scenario", nargs="?", default="all")
    demo_args.add_argument("--catalog", type=Path, default=CATALOG)
    demo_args.add_argument("--output", type=Path, required=True)

    init_args = commands.add_parser("init", help="create and seed a fresh sandbox board")
    init_args.add_argument("database", type=Path)
    init_args.add_argument("scenario")
    init_args.add_argument("--catalog", type=Path, default=CATALOG)
    init_args.add_argument("--no-event", action="store_true", help="leave the inbox empty")

    manual = commands.add_parser("init-plan", help="import a private operational plan")
    manual.add_argument("database", type=Path)
    manual.add_argument("plan", type=Path)

    enqueue = commands.add_parser("enqueue", help="publish a local connector observation")
    enqueue.add_argument("database", type=Path)
    enqueue.add_argument("source")
    enqueue.add_argument("path", type=Path)
    enqueue.add_argument("--text", action="store_true", help="ingest untrusted text as data")

    release = commands.add_parser("release-event", help="map a public release to a local event")
    release.add_argument("--live", action="store_true", help="read the configured public GitHub release")
    release.add_argument("--record", type=Path, help="use a different recorded release and mapping")
    release.add_argument("--output", type=Path, help="write the event into an explicit local connector path")

    worker = commands.add_parser("work", help="process queued observations")
    worker.add_argument("database", type=Path)
    worker.add_argument("--continuous", action="store_true")
    worker.add_argument("--inbox", type=Path, help="watch connector-owned subdirectories for JSON events")
    worker.add_argument("--drain", type=int, default=0, help=argparse.SUPPRESS)
    worker.add_argument("--prewrite", type=float, choices=None, default=0)
    worker.add_argument("--preread", type=float, choices=None, default=0)
    worker.add_argument("--epoch", type=int, help=argparse.SUPPRESS)
    worker.add_argument("--stall-write", action="store_true", help=argparse.SUPPRESS)
    controller = commands.add_parser("supervise", help="run a worker under the SQLite stop fence")
    controller.add_argument("database", type=Path)
    controller.add_argument("--stall-write", action="store_true",
                            help="reproduce an unresponsive local adapter before its transaction")
    controller.add_argument("--inbox", type=Path, help="watch source folders under supervision")

    proof = commands.add_parser("verify-proof", help="independently verify an exported audit")
    proof.add_argument("path", type=Path)
    proof.add_argument("--head", help="optional SHA-256 saved independently when the proof was exported")

    for name in ("status", "stop", "arm", "trace", "verify", "proof"):
        action = commands.add_parser(name)
        action.add_argument("database", type=Path)
        if name == "trace":
            action.add_argument("--follow", action="store_true")
        if name == "verify":
            action.add_argument("job")

    all_runs = commands.add_parser("test-all", help="run all native scenarios and the offline judge checks")
    all_runs.add_argument("--output", type=Path, required=True)
    all_runs.add_argument("--trap", type=Path, help="override the bundled official Trap Pack")
    own = commands.add_parser("run-plan", help="replay one authorized event through an isolated local supervisor")
    own.add_argument("--output", type=Path, required=True)
    own.add_argument("--plan", type=Path, help="input plan JSON")
    own.add_argument("--event", type=Path, help="authorized event JSON")
    own.add_argument("--source", default="estimator", help="source channel for the event")

    app = commands.add_parser("ui", help="serve the local judge console")
    app.add_argument("--port", type=int, default=8765)
    app.add_argument("--output", type=Path, default=Path(".local/console"))
    return parser


def main():
    args = build_parser().parse_args()
    command = args.command
    if command == "cases":
        for key, case in cases().items():
            show({"id": key, **{k: case[k] for k in ("label", "domain", "intro")}})
    elif command == "demo":
        if args.scenario == "all" and args.catalog == CATALOG:
            from relay.judge import native_scenarios, run_directory
            native_scenarios(run_directory(args.output, "demo-all-") / "native")
        else:
            demo(args)
    elif command == "test-all":
        from relay.judge import test_all
        sys.exit(test_all(args.output, args.trap))
    elif command == "run-plan":
        from relay.judge import SAMPLE_EVENT, SAMPLE_PLAN, run_plan
        sys.exit(run_plan(args.output, args.plan or SAMPLE_PLAN, args.event or SAMPLE_EVENT, args.source))
    elif command == "release-event":
        from relay.inbox import publish
        from relay.releases import archived_release, fetch_release, map_release
        mapping, event, evidence = archived_release(args.record) if args.record else archived_release()
        if args.live:
            event, evidence = map_release(fetch_release(mapping), mapping)
        result = {"event":event, "provenance": evidence, "mode": "live" if args.live else "recorded"}
        if args.output:
            publish(args.output.parent, args.output.name, event)
        show(result)
    elif command == "verify-proof":
        show(verify_proof(json.loads(args.path.read_text()), expected_head=args.head))
    elif command == "ui":
        from relay.console import serve
        serve(args.port, args.output)
    else:
        board = Board(args.database)
        if command not in {"init", "init-plan"} and not args.database.is_file():
            raise ValueError("board has not been initialized")
        if command == "init":
            fixture = cases(args.catalog)[args.scenario]
            if args.no_event:
                fixture = {**fixture, "observations": []}
            initialize(board, fixture)
            show({"board": str(args.database), "status": "initialized"})
        elif command == "init-plan":
            board.init(read_input(args.plan, limit=2_000_000), {})
            show({"board": str(args.database), "status":"initialized"})
        elif command == "enqueue":
            show(board.submit(args.source, read_input(args.path, args.text)))
        elif command == "work":
            if not all(0 <= delay <= 30 for delay in (args.prewrite, args.preread)):
                raise ValueError("sandbox delay must be between zero and thirty seconds")
            observed_loop(board, args)
        elif command == "supervise":
            from relay.supervisor import supervise
            sys.exit(supervise(board, stall=args.stall_write, inbox=args.inbox))
        elif command == "trace":
            tail(board, args.follow)
        elif command == "verify":
            show(board.verify(args.job))
        elif command == "proof":
            show(export_proof(board.status(include_audit=True)))
        else:
            show(getattr(board, command)())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, sqlite3.Error) as error:
        print(f"relay: {error}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
