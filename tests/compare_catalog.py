"""Persist and compare every finite judge configuration with pinned Relay engines."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from itertools import product
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter_ns, sleep
from zipfile import ZIP_DEFLATED, ZipFile

from matrix_oracle import verify_step

ROOT = Path(__file__).resolve().parents[1]
BASE = "c2b2db14394a243a4b339718b692c6afa13a5fb4"
VERSIONS = ("baseline", "candidate")
CHUNK = 24
REPEATS = 6
OUTSIDE = "four-extra-destinations"


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def selections(controls):
    keys = sorted(controls)
    domains = (sorted(controls[key]["choices"]) if "choices" in controls[key]
               else range(controls[key]["min"], controls[key]["max"] + 1) for key in keys)
    for values in product(*domains):
        yield dict(zip(keys, values))


def fixture_catalog():
    from relay.console import case_catalog, console_cases

    cases = console_cases()
    public = case_catalog(cases)
    orders = {key: list(selections(spec["controls"])) for key, spec in public.items()}
    assert all(len(inputs) == len(set(map(encode, inputs))) for inputs in orders.values())
    return cases, public, orders


def outside_catalog(cases):
    from relay.catalog import configure

    fixture, _ = configure(cases["ten-moves"], {})
    fixture["plan"]["teams"]["Studio"]["capacity"]["3"] = 4
    for number in range(1, 5):
        task = fixture["plan"]["tasks"][f"internal-{number:02}"]
        task["allow"].append(["Studio", 3])
        task["deadline"] = 3
    return fixture


def fingerprint(fixture):
    from relay.board import digest

    return digest({name: fixture[name] for name in ("plan", "reviews", "observations")})


def independent_snapshot(path, job):
    with sqlite3.connect(path) as db:
        revision, raw_plan = db.execute("SELECT revision,plan FROM state WHERE id=1").fetchone()
        receipt, = db.execute("SELECT body FROM receipts WHERE job=?", (job,)).fetchone()
        reviews = dict(db.execute("SELECT topic,status FROM reviews"))
    return revision, json.loads(raw_plan), json.loads(receipt), reviews


def persist(fixture, path):
    from relay.agent import process_next
    from relay.board import Board
    from relay.catalog import initialize
    from relay.proof import export_proof, verify_proof

    board = Board(path)
    initialize(board, fixture)
    expected_plan = fixture["plan"]
    reviews = dict.fromkeys(fixture["reviews"], "open")
    assert board.status()["reviews"] == reviews
    elapsed = 0
    steps = []
    pending = []
    for index, observation in enumerate(fixture["observations"], 1):
        event = observation["event"]
        job = f"{observation['source']}/{event['event']}"
        start = perf_counter_ns()
        receipt = process_next(board)
        elapsed += perf_counter_ns() - start
        assert receipt["job"] == job and receipt["revision"] == index
        assert receipt["observed_revision"] == index and receipt["status"] == "committed"
        audit = board.audit()
        decision, = (row["body"] for row in audit if row["action"] == "decided" and row["job"] == job)
        expected_plan, oracle = verify_step(expected_plan, reviews, observation, receipt, decision)
        revision, saved, persisted, saved_reviews = independent_snapshot(path, job)
        assert revision == index and saved == expected_plan and saved_reviews == reviews
        assert persisted == {k: receipt[k] for k in ("status", "job", "revision", "outcome", "moves")}
        steps.append({
            "outcome":receipt["outcome"], "moves":len(receipt["moves"]), "reason":decision["reason"],
            "configurations": (decision["search"] or {}).get("checked", 0), "oracle":oracle,
            "revision":index, "plan_hash":receipt["plan_hash"],
        })
        pending.append((observation, job))

    for observation, job in pending:
        duplicate = board.submit(observation["source"], observation["event"])
        assert duplicate["job"] == job and duplicate["duplicate"] and duplicate["status"] == "done"
    assert process_next(board) is None
    view = board.status(include_audit=True)
    assert view["revision"] == len(steps)
    assert [row["job"] for row in view["audit"] if row["action"] == "board_committed"] == [j for _, j in pending]
    assert [row["job"] for row in view["audit"] if row["action"] == "readback"] == [j for _, j in pending]
    proof = export_proof(view)
    assert verify_proof(proof, expected_head=proof["head"])["revision"] == len(steps)
    return {"elapsed_ns":elapsed, "steps":steps, "proof":proof}


def worker():
    with TemporaryDirectory(prefix="relay-engine-") as folder:
        path = Path(folder) / "board.sqlite"
        for line in sys.stdin:
            fixture = json.loads(line)
            try:
                response = persist(fixture, path)
                print(encode(response), flush=True)
            finally:
                path.unlink(missing_ok=True)


@contextmanager
def engine(checkout):
    command = [sys.executable, str(Path(__file__).resolve()), "--worker"]
    with subprocess.Popen(command, cwd=checkout, text=True, encoding="utf-8", bufsize=1, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH":str(checkout),
                          "PYTHONDONTWRITEBYTECODE":"1"}) as process:
        def play(fixture):
            process.stdin.write(encode(fixture) + "\n")
            process.stdin.flush()
            result = process.stdout.readline()
            if not result:
                raise RuntimeError(f"Engine stopped without a result in {checkout}")
            return json.loads(result)

        try:
            yield play
        finally:
            process.stdin.close()


def paired(engines, fixture, turn):
    order = VERSIONS if turn % 2 == 0 else VERSIONS[::-1]
    return {label: engines[label](fixture) for label in order}



def group_summary(results):
    per_version = {}
    for version in VERSIONS:
        values = [pair[version]["elapsed_ns"] for pair in results]
        signatures = [pair[version]["steps"] for pair in results]
        assert all(value == signatures[0] for value in signatures)
        per_version[version] = {"samples_ns":values, "median_ns":median(values),
                                "min_ns":min(values), "max_ns":max(values)}
    return per_version


def comparison(pair):
    old, new = (pair[v] for v in VERSIONS)
    old_review = [step["outcome"] == "review" for step in old["steps"]]
    new_review = [step["outcome"] == "review" for step in new["steps"]]
    avoided = sum(before and not after for before, after in zip(old_review, new_review))
    added = sum(after and not before for before, after in zip(old_review, new_review))
    elapsed = new["elapsed_ns"] - old["elapsed_ns"]
    threshold = max(old["elapsed_ns"] / 10, 500_000)
    time_class = "faster" if elapsed < -threshold else "slower" if elapsed > threshold else "similar"
    return time_class, avoided, added


def verify_input_boundaries(console, public):
    checks = 0
    for key, data in public.items():
        invalid = [{"unknown-control": 0}]
        for name, spec in data["controls"].items():
            values = ("not-a-choice", 1) if "choices" in spec else (
                spec["min"] - 1, spec["max"] + 1, True, spec["min"] + 0.5)
            invalid.extend({name:value} for value in values)
        for overrides in invalid:
            try:
                console.run(key, "normal", overrides)
            except ValueError:
                checks += 1
            else:
                raise AssertionError((key, overrides))
    assert not list(console.output.iterdir())
    return checks


def await_condition(test, headline, duration=8):
    deadline = monotonic() + duration
    while monotonic() < deadline:
        result = test()
        if result:
            return result
        sleep(.02)
    raise AssertionError(headline)


def native_paths(archive, folder, public):
    from relay.console import Console, TEXTILE_CASE
    from relay.proof import verify_proof

    console = Console(folder)
    report = {"invalid_controls_rejected":verify_input_boundaries(console, public), "stop_and_rearm":{}, "native_sources":{}}
    try:
        for key in public:
            console.run(key, "stop-test", {})
            board, worker = console.board, console.worker
            initial = board.status()["plan_hash"]
            await_condition(lambda: any(row["action"] == "adapter_stalled" for row in board.audit()), key)
            console.control("stop")
            assert worker.wait(timeout=4) == 0
            stopped = console.proof()
            assert any(record["event"]["action"] == "supervisor_stopped" and
                       record["event"]["body"]["worker_exit"] == "terminated" for record in stopped["records"])
            expected = {**verify_proof(stopped, expected_head=stopped["head"])["stop"]}
            assert expected == {"cancelled_jobs":2, "stopped_at_revision":0, "plan_matches_initial":True,
                                "cancelled_jobs_stayed_cancelled":True}
            view = board.status()
            assert not view["armed"] and view["revision"] == 0 and view["plan_hash"] == initial
            assert list(view["jobs"].values()) == ["cancelled", "cancelled"]
            console.control("arm")
            after = board.status()
            assert after["armed"] and view["jobs"] == after["jobs"] and after["revision"] == 0
            proof = console.proof()
            assert verify_proof(proof, expected_head=proof["head"])["stop"] == expected
            report["stop_and_rearm"][key] = {"stopped_head":stopped["head"], "rearmed_head":proof["head"]}
            archive.writestr(f"stop/{key}.json", encode({"stopped":stopped, "rearmed":proof}))

        for key in ("flask-release", TEXTILE_CASE):
            console.run(key, "normal", {})
            assert console.worker.wait(timeout=7) == 0
            state = console.state()
            assert state["revision"] == 1 and state["worker"] == "finished"
            proof = console.proof()
            events = {row["event"]["action"]:row["event"]["body"] for row in proof["records"]}
            assert events["readback"]["readback"] == "current"
            assert "source_provenance" in events and verify_proof(proof, expected_head=proof["head"])["valid"]
            if key == TEXTILE_CASE:
                shift = events["textile_readback"]
                assert (shift["from_local_shift_time"], shift["to_local_shift_time"],
                        shift["unchanged_machine_assignments"], shift["overlaps"]) == ("17:45", "18:45", 12, 0)
            else:
                assert events["source_provenance"]["mode"] == "recorded public release"
            report["native_sources"][key] = proof["head"]
            archive.writestr(f"native/{key}.json", encode(proof))
    finally:
        console.close()
    return report


def revision(path):
    return subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


def record_case(archive, engines, cases, public, key, choices, start_turn):
    from relay.console import console_fixture

    details = {"configurations":len(choices), "outcomes":{version:Counter() for version in VERSIONS},
               "timing_class":Counter(), "reviews_avoided":0, "new_reviews":0}
    defaults = {name:spec["default"] for name, spec in public[key]["controls"].items()} if key in public else {}
    for start in range(0, len(choices), CHUNK):
        pack = []
        for offset, selection in enumerate(choices[start:start + CHUNK]):
            number = start + offset
            fixture, applied = console_fixture(cases, key, selection) if key in cases else (outside_catalog(cases), {})
            pair = paired(engines, fixture, start_turn + number)
            category, avoided, added = comparison(pair)
            details["timing_class"][category] += 1
            details["reviews_avoided"] += avoided
            details["new_reviews"] += added
            for version in VERSIONS:
                details["outcomes"][version].update(step["outcome"] for step in pair[version]["steps"])
            row = {"index":number, "inputs":selection, "display":applied, "fixture_hash":fingerprint(fixture),
                   "engines":pair, "timing_class":category, "reviews_avoided":avoided, "new_reviews":added}
            if selection == defaults:
                repeats = [pair]
                repeats.extend(paired(engines, fixture, start_turn + number + repeat)
                               for repeat in range(1, REPEATS))
                row["repeated"] = group_summary(repeats)
                row["replay_proofs"] = {version:[item[version]["proof"] for item in repeats[1:]] for version in VERSIONS}
                details["default_index"] = number
                details["default"] = row["repeated"]
            pack.append(row)
            if number % 1000 == 999:
                print(f"{key} {number+1}/{len(choices)}", flush=True)
        archive.writestr(f"rows/{key}/{start // CHUNK}.json", encode(pack))
    return details


def repeat_slow_samples(args, revisions, checkouts, cases):
    """Recheck the largest apparent slowdown in each scenario."""
    from relay.console import console_fixture

    with ZipFile(args.recheck) as archive, ExitStack() as stack:
        report = json.loads(archive.read("summary.json"))
        assert report["source_revisions"] == revisions
        slowest = {}
        for name in archive.namelist():
            if not name.startswith("rows/"):
                continue
            key = name.split("/")[1]
            for row in json.loads(archive.read(name)):
                if row["timing_class"] != "slower":
                    continue
                old, new = (row["engines"][v]["elapsed_ns"] for v in VERSIONS)
                difference = new - old
                if key not in slowest or difference > slowest[key][0]:
                    slowest[key] = (difference, row["index"], row["inputs"])
        engines = {label:stack.enter_context(engine(path)) for label, path in checkouts.items()}
        results = {}
        for key, (first, index, inputs) in sorted(slowest.items()):
            fixture = console_fixture(cases, key, inputs)[0] if key in cases else outside_catalog(cases)
            runs = [paired(engines, fixture, index + i) for i in range(REPEATS)]
            groups = group_summary(runs)
            counts = Counter(comparison(run)[0] for run in runs)
            median_delta = groups["candidate"]["median_ns"] - groups["baseline"]["median_ns"]
            repeats_slower = counts["slower"] >= 4 and median_delta > max(500_000, groups["baseline"]["median_ns"] / 10)
            results[key] = {
                "index":index, "inputs":inputs, "first_delta_ns":first, "paired_counts":dict(counts),
                "repeats_slower":repeats_slower, "measurements":groups,
            }
        with args.output.open("x") as output:
            json.dump({"source_revisions":revisions, "scenarios":results}, output, indent=2)


def generate(args):
    checkouts = {version: getattr(args, version).resolve() for version in VERSIONS}
    revisions = {name: revision(path) for name, path in checkouts.items()}
    if not args.scenario:
        assert revisions["baseline"] == BASE
    for checkout in checkouts.values():
        assert not subprocess.check_output(
            ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=no"], text=True
        ), checkout
    cases, public, orders = fixture_catalog()
    if args.recheck:
        repeat_slow_samples(args, revisions, checkouts, cases)
        return
    if args.scenario:
        key = args.scenario
        choices = orders[key] if key != OUTSIDE else [{}]
        if not 0 <= args.index < len(choices):
            raise ValueError("Configuration index outside this scenario")
        from relay.console import console_fixture
        fixture = console_fixture(cases, key, choices[args.index])[0] if key in cases else outside_catalog(cases)
        with ExitStack() as stack:
            engines = {label:stack.enter_context(engine(path)) for label, path in checkouts.items()}
            results = [paired(engines, fixture, args.index + i) for i in range(args.pairs)]
        with args.output.open("x") as output:
            json.dump({"source_revisions":revisions, "scenario":key, "index":args.index,
                       "inputs":choices[args.index], "fixture_hash":fingerprint(fixture),
                       "measurements":group_summary(results), "runs":results}, output, indent=2)
        return

    with TemporaryDirectory(prefix="relay-native-") as folder, \
            ZipFile(args.output, "x", compression=ZIP_DEFLATED, compresslevel=4) as archive, ExitStack() as stack:
        engines = {label:stack.enter_context(engine(path)) for label, path in checkouts.items()}
        summary = {"schema":1, "chunk":CHUNK, "source_revisions":revisions, "catalog":public, "scenarios":{}}
        number = 0
        for key, choices in [*orders.items(), (OUTSIDE, [{}])]:
            details = record_case(archive, engines, cases, public, key, choices, number)
            summary["scenarios"][key] = details
            number += len(choices)
            print(f"{key} complete ({len(choices)} configurations)", flush=True)
        summary["native"] = native_paths(archive, Path(folder), public)
        archive.writestr("summary.json", encode(summary))
    validate(args.output)


def verify_run(proof, run, fixture):
    from relay.board import digest
    from relay.proof import verify_proof

    events = [record["event"] for record in proof["records"]]
    assert verify_proof(proof, expected_head=proof["head"])["revision"] == len(run["steps"])
    assert events[0]["body"]["plan_hash"] == digest(fixture["plan"])
    action = lambda name: [event for event in events if event["action"] == name]
    queued, commits, reads = (action(name) for name in ("queued", "board_committed", "readback"))
    assert [item["body"]["digest"] for item in queued] == [digest(item["event"]) for item in fixture["observations"]]
    assert [item["job"] for item in queued] == [item["job"] for item in commits] == [item["job"] for item in reads]
    assert len(reads) == len(run["steps"])
    for committed, checked, step in zip(commits, reads, run["steps"]):
        receipt = checked["body"]
        assert receipt["revision"] == step["revision"] == receipt["observed_revision"]
        assert receipt["readback"] == "current" and receipt["outcome"] == step["outcome"]
        assert len(receipt["moves"]) == step["moves"]
        assert receipt["plan_hash"] == step["plan_hash"] == committed["body"]["plan_hash"]
    assert events[-1]["body"]["plan_hash"] == run["steps"][-1]["plan_hash"]


def validate(file):
    from relay.console import console_fixture
    from relay.proof import verify_proof

    cases, public, orders = fixture_catalog()
    with ZipFile(file) as archive:
        def read(name):
            return json.loads(archive.read(name))

        names = set(archive.namelist())
        assert len(names) == len(archive.namelist())
        report = read("summary.json")
        names.remove("summary.json")
        assert report["catalog"] == public and report["chunk"] == CHUNK and report["schema"] == 1
        assert set(report["scenarios"]) == {*orders, OUTSIDE}
        total, proof_count = 0, 0
        for key, choices in [*orders.items(), (OUTSIDE, [{}])]:
            summary = report["scenarios"][key]
            assert summary["configurations"] == len(choices)
            defaults = {name:spec["default"] for name, spec in public[key]["controls"].items()} if key in public else {}
            assert choices[summary["default_index"]] == defaults
            outcomes = {version:Counter() for version in VERSIONS}
            timing, revised = Counter(), Counter()
            for start in range(0, len(choices), CHUNK):
                name = f"rows/{key}/{start // CHUNK}.json"
                pack = read(name)
                names.remove(name)
                assert len(pack) == min(CHUNK, len(choices) - start)
                for index, row in enumerate(pack, start):
                    assert row["index"] == index and row["inputs"] == choices[index]
                    fixture, applied = console_fixture(cases, key, choices[index]) if key in cases else (outside_catalog(cases), {})
                    assert row["fixture_hash"] == fingerprint(fixture) and row["display"] == applied
                    assert set(row["engines"]) == set(VERSIONS)
                    time_class, avoided, added = comparison(row["engines"])
                    assert (time_class, avoided, added) == (row["timing_class"],row["reviews_avoided"],row["new_reviews"])
                    timing[time_class] += 1
                    revised.update({"reviews_avoided":avoided, "new_reviews":added})
                    for version, run in row["engines"].items():
                        assert run["elapsed_ns"] > 0
                        assert len(run["steps"]) == len(fixture["observations"])
                        outcomes[version].update(step["outcome"] for step in run["steps"])
                        proofs = [run["proof"], *row.get("replay_proofs", {}).get(version, [])]
                        if index == summary["default_index"]:
                            assert row["repeated"] == summary["default"] and len(proofs) == REPEATS
                        else:
                            assert len(proofs) == 1
                        for proof in proofs:
                            verify_run(proof, run, fixture)
                            proof_count += 1
                    total += 1
            assert timing == summary["timing_class"] and outcomes == summary["outcomes"]
            assert all(summary[k] == v for k, v in revised.items())
        assert set(report["native"]["stop_and_rearm"]) == set(public)
        for key, heads in report["native"]["stop_and_rearm"].items():
            name = f"stop/{key}.json"
            proof_pair = read(name)
            names.remove(name)
            for label, proof in proof_pair.items():
                checked = verify_proof(proof, expected_head=heads[f"{label}_head"])
                assert checked["armed"] == (label == "rearmed") and checked["stop"]["cancelled_jobs_stayed_cancelled"]
                proof_count += 1
        assert set(report["native"]["native_sources"]) == {"flask-release","textile-shift"}
        for key, head in report["native"]["native_sources"].items():
            name = f"native/{key}.json"
            assert verify_proof(read(name), expected_head=head)["revision"] == 1
            names.remove(name)
            proof_count += 1
        assert not names, names
    print(f"Verified {len(orders)} scenarios, {total - 1} console configurations, 1 extra case and {proof_count} receipts.",
          flush=True)


def main():
    if sys.argv[1:] == ["--worker"]:
        worker()
        return
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--recheck", type=Path)
    parser.add_argument("--scenario")
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--pairs", type=int, default=REPEATS, help="paired repeats for one selected configuration")
    args = parser.parse_args()
    if not 2 <= args.pairs <= 100:
        parser.error("--pairs must be between 2 and 100")
    if args.validate:
        validate(args.validate)
    else:
        if not all((args.baseline, args.candidate, args.output)):
            parser.error("--baseline, --candidate and --output are required when reproducing cases")
        generate(args)


if __name__ == "__main__":
    main()
