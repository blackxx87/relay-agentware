"""Reproduce an attributed Jira effort sample and its synthetic-capacity replay."""

import argparse
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from examples.business_impact import simulate
from relay.board import digest
from relay.catalog import cases
from relay.impact import PATHS, labor, minutes_for

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "evidence" / "josse-sample.json"
DATASET = "https://zenodo.org/records/7022735"
DATABASE = "JOSSE_18092020.sqlite3"
SOURCE_NAMES = {"Apache":"ASF JIRA", "JBoss":"JBoss Issue Tracker", "Spring":"Spring JIRA"}
RULE = (
    "Take the first two issue keys in ASCII order across the supplied raw exports for each tracker. "
    "Require a resolution timestamp and native Jira Original Estimate and Time Spent that each "
    "represent one to 40 whole hours. Match issue key and spent seconds to a single referenced row "
    "in the curated JOSSE database. Selection does not use the direction or result of the replay."
)
ELIGIBLE_KEY = re.compile(r"[A-Z][A-Z0-9]+-[0-9]+", re.ASCII)


def file_hash(path):
    with path.open("rb") as content:
        digest = sha256()
        while chunk := content.read(1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()


def curated_rows(source):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as database:
        indexed = {}
        unique = set()
        for key, seconds, url in database.execute('SELECT id,actual_effort,reference FROM "case"'):
            if url and url.rsplit("/", 1)[-1] == key:
                if key in indexed:
                    unique.add(key)
                indexed[key] = (seconds, url)
        return {key:entry for key, entry in indexed.items() if key not in unique}


def select_sample(folder):
    database = folder / DATABASE
    curated = curated_rows(database)
    sources = {DATABASE:file_hash(database)}
    selected = []
    csv.field_size_limit(128 * 1024 * 1024)
    for ecosystem, label in SOURCE_NAMES.items():
        eligible = {}
        files = sorted(folder.glob("*_" + label + " *.csv"))
        if not files:
            raise ValueError(f"Missing native exports for {ecosystem}")
        for path in files:
            sources[path.name] = file_hash(path)
            with path.open(encoding="utf-8-sig", newline="") as source:
                lines = (line.replace("\0", "") for line in source)
                for ordinal, row in enumerate(csv.DictReader(lines, quoting=csv.QUOTE_ALL, restval=""), 1):
                    key = row["Issue key"]
                    if key not in curated or not ELIGIBLE_KEY.fullmatch(key) or not row["Resolved"]:
                        continue
                    values = [row[field] for field in ("Original Estimate", "Time Spent")]
                    if not all(value.isdigit() for value in values):
                        continue
                    original, actual = map(int, values)
                    if not all(3600 <= value <= 40 * 3600 and value % 3600 == 0 for value in (original, actual)):
                        continue
                    recorded, reference = curated[key]
                    if actual == recorded:
                        eligible.setdefault(key, {
                            "tracker":ecosystem, "issue":key, "reference":reference, "csv":path.name,
                            "data_row":ordinal, "resolved_source_timestamp":row["Resolved"],
                            "original_estimate_seconds":original, "time_spent_seconds":actual,
                        })
        if len(eligible) < 2:
            raise ValueError(f"Expected two eligible rows across the {ecosystem} exports")
        selected.extend(eligible[key] for key in sorted(eligible)[:2])
    return {"dataset":DATASET, "license":"CC BY 4.0", "authors":"Mohammed Alhamed and Tim Storer",
            "rule":RULE, "source_sha256":sources, "issues":selected}


def fixture_for(row):
    fixture = deepcopy(cases()["shared-migration"])
    estimate = row["original_estimate_seconds"] // 3600
    actual = row["time_spent_seconds"] // 3600
    key = row["issue"]
    plan = fixture["plan"]
    plan["tasks"]["migration"]["hours"] = estimate
    base = sum(task["hours"] for task in plan["tasks"].values() if task["slot"] == 1)
    plan["teams"]["Studio"]["capacity"]["1"] = base + 2
    fixture["provenance"] = row
    fixture["observations"] = [{
        "source":"estimator", "event":{"event":key + "-completed-effort", "kind":"estimate",
            "target":"migration", "value":actual, "version":1, "reference":"josse/" + key + "/time-spent"},
    }]
    return fixture


def replay(sample):
    rows = {}
    with TemporaryDirectory(prefix="relay-josse-") as folder:
        for item in sample["issues"]:
            key = item["issue"]
            fixture = fixture_for(item)
            runs = {path:simulate(fixture, key, path, Path(folder) / (key + "-" + path + ".sqlite"),
                                  import_plan=True) for path in PATHS}
            active = labor(runs, minutes_for("central"))
            rows[key] = {"source":item, "fixture_hash":digest(fixture),
                         "estimate_hours":item["original_estimate_seconds"] // 3600,
                         "recorded_effort_hours":item["time_spent_seconds"] // 3600,
                         "simulated_week_1_capacity_hours":fixture["plan"]["teams"]["Studio"]["capacity"]["1"],
                         "modeled_minutes":{name:active[name] for name in ("ordinary", "relay", "difference")},
                         **runs}
    return {"source":sample["dataset"], "selection":sample["rule"],
            "calendar_assumption":"The close event is replayed while the synthetic planning window is open. "
            "Week 1 has two hours of spare capacity at import. The fixed deadlines, work and permissions "
            "are from the synthetic Shared migration case.",
            "issues":rows}


def select_from_zip(archive):
    with TemporaryDirectory(prefix="relay-josse-data-") as tmp, ZipFile(archive) as source:
        root = Path(tmp)
        prefix = "josse/dataset_replication/raw_data/"
        for member in source.namelist():
            if member.startswith(prefix) and member.endswith(".csv"):
                target = root / Path(member).name
                target.write_bytes(source.read(member))
        (root / DATABASE).write_bytes(source.read("josse/" + DATABASE))
        return select_sample(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-zip", type=Path)
    parser.add_argument("--source-directory", type=Path)
    args = parser.parse_args()
    if args.source_zip and args.source_directory:
        parser.error("Choose one source")
    if args.source_zip:
        result = select_from_zip(args.source_zip)
    elif args.source_directory:
        result = select_sample(args.source_directory)
    else:
        result = replay(json.loads(SAMPLE.read_bytes()))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
