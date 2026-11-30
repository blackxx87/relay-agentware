"""Compare two Relay checkouts on identical local inputs. Uses only Python's standard library."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cli(repo, *args):
    result = subprocess.run(
        [sys.executable, "-m", "relay", *map(str, args)], cwd=repo, check=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": ""},
        capture_output=True, text=True, timeout=30,
    )
    return json.loads(result.stdout)


def cases(repo):
    examples = repo / "examples"
    migration = json.loads((examples / "scenarios.json").read_bytes())["shared-migration"]
    base = json.loads((examples / "challenges.json").read_bytes())["ten-moves"]
    expanded = deepcopy(base)
    expanded["plan"]["teams"]["Studio"]["capacity"]["3"] = 4
    for n in range(1, 5):
        task = expanded["plan"]["tasks"][f"internal-{n:02}"]
        task["allow"].append(["Studio", 3])
        task["deadline"] = 3
    impossible = deepcopy(base)
    impossible["plan"]["teams"]["Studio"]["capacity"]["2"] = 17
    return {"software-migration": migration, "ten-moves": base,
            "four-extra-destinations": expanded, "insufficient-capacity": impossible}


def measure(repo, folder, plan, event, source, job):
    folder.mkdir(parents=True)
    database = folder / "board.sqlite"
    cli(repo, "init-plan", database, plan)
    cli(repo, "enqueue", database, source, event)
    start = time.perf_counter_ns()
    cli(repo, "work", database)
    receipt = cli(repo, "verify", database, job)
    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
    assert receipt["readback"] == "current"
    proof = cli(repo, "proof", database)
    save(folder / "proof.json", proof)
    checked = cli(repo, "verify-proof", folder / "proof.json", "--head", proof["head"])
    assert checked["valid"] and checked["revision"] == receipt["revision"]
    events = [v["event"] for v in proof["records"]]
    decision = next(e["body"] for e in events if e["action"] == "decided")
    assert sum(e["action"] == "board_committed" for e in events) == 1
    outcome = receipt["outcome"]
    if outcome == "recover":
        assert not decision["after"]["issues"]
    return {"outcome": outcome, "moves": len(receipt["moves"]), "allocations": decision["search"]["checked"],
            "policy_result": decision["search"]["status"], "elapsed_ms": elapsed_ms,
            "plan_hash": receipt["plan_hash"], "proof_head": proof["head"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="fresh directory")
    args = parser.parse_args()
    repos = {k: getattr(args, k).resolve() for k in ("baseline", "candidate")}
    out = args.output.resolve()
    out.mkdir()
    rows = []
    for name, fixture in cases(repos["candidate"]).items():
        case_dir = out / name
        case_dir.mkdir()
        plan, event = case_dir / "plan.json", case_dir / "event.json"
        observation, = fixture["observations"]
        save(plan, fixture["plan"])
        save(event, observation["event"])
        source = observation["source"]
        job = source + "/" + observation["event"]["event"]
        for repeat in range(1, 7):
            order = ("baseline", "candidate") if repeat % 2 else ("candidate", "baseline")
            for label in order:
                run = measure(repos[label], case_dir / f"{label}-{repeat}", plan, event, source, job)
                rows.append({"case": name, "version": label, "repeat": repeat, **run})
        for label in repos:
            group = [r for r in rows if r["case"] == name and r["version"] == label]
            assert len({(r["outcome"], r["moves"], r["allocations"], r["plan_hash"]) for r in group}) == 1
    summary = []
    for name in dict.fromkeys(r["case"] for r in rows):
        for label in repos:
            group = [r for r in rows if r["case"] == name and r["version"] == label]
            summary.append({k: group[0][k] for k in ("case", "version", "outcome", "moves", "allocations", "policy_result", "plan_hash")} |
                           {"runs": len(group), "median_elapsed_ms": round(statistics.median(r["elapsed_ms"] for r in group), 2)})
    save(out / "summary.json", summary)
    save(out / "runs.json", rows)
    for row in summary:
        print(row["case"], row["version"], row["outcome"], row["moves"], row["allocations"], row["median_elapsed_ms"])


if __name__ == "__main__":
    main()
