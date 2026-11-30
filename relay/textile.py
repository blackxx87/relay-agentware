"""Project and independently verify a published textile shift in Relay."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from relay.board import Board, digest

DOI = "10.5281/zenodo.4106746"
INPUT_SHA = "5cecb2eb95437d6b789726f302860cefb446731af9eadba2a8379af5644ed169"
OUTPUT_SHA = "b2a9d8d12f705d55c75d60ead3f8dfb963114ae0282e57ba41cbd499922ef041"
MACHINE = "MAQ118"
DAY = 2
PERIOD_MINUTES = 5
HOUR = 60 // PERIOD_MINUTES
TARGET_START = 322
TARGET_PRODUCT = "SMOOTH STRAP(A)"
CASE_ID = "textile-shift"
SOURCE_URL = f"https://doi.org/{DOI}"
SOURCE_CREDIT = "Mota et al. (2020) · Zenodo"
SOURCE_ARCHIVE = Path(__file__).resolve().parents[1] / "examples" / "textile-source.zip"
INPUT_MEMBER = "Input_JSON_Schedule_Optimization.json"
OUTPUT_MEMBER = "Output_JSON_Schedule_Optimization.json"


def load_source(raw, name, expected):
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"Source digest does not match the pinned release: {name}")
    return json.loads(raw)


def source_runs(source, schedule):
    """Resolve published mode aliases using the whole power profile on this machine."""
    profiles = {row["id"]: row["power"] for row in source["task_modes"]}
    tasks = {row["id"]: set(row["task_modes"]) for row in source["tasks"]}
    machine = next(row for row in source["machines"] if row["id"] == MACHINE)
    assignments = next(row["assignments"] for row in schedule["cell_schedules"][0]["machines"]
                       if row["machine"] == MACHINE)
    power = next(row["energy"] for row in schedule["statistics"]["energyPerTimeFrameMachine"]
                 if row["machineId"] == MACHINE)
    if len(power) != source["configuration"]["time_window"]:
        raise ValueError("Machine trace and source calendar differ")
    for record in assignments:
        start = record["start"]
        index = start - 1
        modes = [
            key for key in machine["task_modes"]
            if key in tasks[record["task"]] and power[index:index + len(profiles[key])] == profiles[key]
        ]
        if len(modes) != 1:
            raise ValueError(f"Machine assignment at period {start} has ambiguous duration")
        mode = modes[0]
        yield {"start": start, "periods": len(profiles[mode]), "mode": mode,
               "published_mode": record["task_mode"], "task": record["task"],
               "product_finished": record.get("product_finished")}


def verify_intervals(runs):
    ordered = sorted(runs, key=lambda run: run["start"])
    for previous, current in zip(ordered, ordered[1:]):
        if previous["start"] + previous["periods"] > current["start"]:
            raise ValueError("Published or recovered runs overlap on the machine")


def time_label(period, day_start):
    minutes = 7 * 60 + (period - day_start) * PERIOD_MINUTES
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def project_plan(source, schedule):
    config = source["configuration"]
    start = config["time_leap"][DAY - 2] + 1
    end = config["time_leap"][DAY - 1] + 1
    if (end - start) * PERIOD_MINUTES != 16 * 60:
        raise ValueError("Expected the published 07:00 to 23:00 shift")
    window_runs = [row for row in source_runs(source, schedule)
                   if row["start"] < end and row["start"] + row["periods"] > start]
    verify_intervals(window_runs)
    target = next(row for row in window_runs if row["start"] == TARGET_START)
    product = next(row for row in source["products"] if row["id"] == TARGET_PRODUCT)
    if (target["periods"] != HOUR or target["product_finished"] != TARGET_PRODUCT
            or product["tasks"] != [{"task": target["task"], "runs": 1}]
            or any(target["task"] in constraint["parameter"].values()
                   for constraint in source["constraints"])):
        raise ValueError("The selected job is no longer independent of the other production constraints")

    choices = []
    occupied = {period for row in window_runs for period in range(row["start"], row["start"] + row["periods"])}
    for candidate in range(TARGET_START + HOUR, end - HOUR + 1, HOUR):
        if not occupied.intersection(range(candidate, candidate + HOUR)):
            choices.append(candidate)
        if len(choices) == 2:
            break
    if not choices:
        raise ValueError("No full one-hour alternative is available on this machine")

    tasks = {}

    def slot(period):
        return period - start + 1

    capacity = {str(slot(period)): 1 for period in choices}
    for row in window_runs:
        period = row["start"]
        if row["periods"] != HOUR or period < start or period + HOUR > end:
            continue
        key = f"run-{period}"
        capacity[str(slot(period))] = 1
        tasks[key] = {"team": MACHINE, "resource": MACHINE, "slot": slot(period),
                      "hours": 1, "deadline": slot(end - HOUR)}
    key = f"run-{TARGET_START}"
    tasks[key]["allow"] = [[MACHINE, slot(period)] for period in choices]
    plan = {"teams": {MACHINE: {"capacity": dict(capacity), "skills": []}},
            "resources": {MACHINE: capacity}, "tasks": tasks, "gates": {}, "intake": {},
            "commitments": {"finish-within-source-shift": {"tasks": [key], "deadline": slot(end - HOUR)}},
            "recovery": {"max_moves": 1}}
    event = {"event": "textile-window-outage", "kind": "availability",
             "target": f"{MACHINE}/{slot(TARGET_START)}", "value": 0, "version": 1,
             "reference": "zenodo/4106746/sandbox-outage"}
    source_info = {
        "record": SOURCE_URL,
        "source_files_sha256": {"input": INPUT_SHA, "output": OUTPUT_SHA},
        "machine": MACHINE, "day": DAY, "shift": ["07:00", "23:00"],
        "period_minutes": PERIOD_MINUTES, "shift_first_period": start,
        "shift_end_period_exclusive": end, "published_runs": window_runs,
        "board_runs": sorted(tasks), "selected_product": TARGET_PRODUCT, "selected_run": key,
        "authorized_start_periods": choices,
        "simulation": "A one-hour machine outage blocks the original window. Alternate windows and the end-of-shift bound are replay policy.",
    }
    return plan, event, source_info


def confirm_repair(plan, actual, source):
    moved_key = source["selected_run"]
    expected_resources = deepcopy(plan["resources"])
    expected_resources[MACHINE][str(plan["tasks"][moved_key]["slot"])] = 0
    if actual["resources"] != expected_resources or actual["commitments"] != plan["commitments"]:
        raise ValueError("Persisted resource restriction or shift bound differs from the replay")
    if actual["tasks"].keys() != plan["tasks"].keys():
        raise ValueError("Persisted board has different operations")
    for key, old in plan["tasks"].items():
        expected = dict(old)
        if key == moved_key:
            expected["slot"] = source["authorized_start_periods"][0] - source["shift_first_period"] + 1
        if actual["tasks"][key] != expected:
            raise ValueError(f"Unexpected change in stored operation {key}")
    before = next(row for row in source["published_runs"] if f"run-{row['start']}" == moved_key)
    after = source["shift_first_period"] + actual["tasks"][moved_key]["slot"] - 1
    original = before["start"]
    if not original + before["periods"] <= after < source["shift_end_period_exclusive"]:
        raise ValueError("Stored placement violates the simulated outage")
    replaced = [row for row in source["published_runs"] if row["start"] != original]
    verify_intervals([*replaced, {**before, "start": after}])
    if after + before["periods"] > source["shift_end_period_exclusive"]:
        raise ValueError("Stored operation crosses the shift")
    return {"move": moved_key, "task": before["task"], "duration_minutes": before["periods"] * source["period_minutes"],
            "from_period": original, "to_period": after,
            "from_local_shift_time": time_label(original, source["shift_first_period"]),
            "to_local_shift_time": time_label(after, source["shift_first_period"]),
            "checked_machine_assignments": len(source["published_runs"]),
            "unchanged_machine_assignments": len(replaced), "overlaps": 0,
            "unchanged_schedule": [
                {"task": row["task"], "product": row["product_finished"],
                 "start": time_label(row["start"], source["shift_first_period"]),
                 "end": time_label(row["start"] + row["periods"], source["shift_first_period"])}
                for row in sorted(replaced, key=lambda row: row["start"])
            ]}




def textile_case(input_path=None, schedule_path=None):
    """Build the same isolated case from bundled or explicitly supplied source files."""
    if input_path is None and schedule_path is None:
        with ZipFile(SOURCE_ARCHIVE) as archive:
            source = load_source(archive.read(INPUT_MEMBER), INPUT_MEMBER, INPUT_SHA)
            schedule = load_source(archive.read(OUTPUT_MEMBER), OUTPUT_MEMBER, OUTPUT_SHA)
    elif input_path is not None and schedule_path is not None:
        source = load_source(input_path.read_bytes(), input_path.name, INPUT_SHA)
        schedule = load_source(schedule_path.read_bytes(), schedule_path.name, OUTPUT_SHA)
    else:
        raise ValueError("Supply both the input and schedule files to override the bundled sources")

    plan, event, provenance = project_plan(source, schedule)
    return {
        "label": "Textile shift", "domain": "Industrial schedule", "group": "Engineering proofs",
        "intro": f"Recover a published {MACHINE} shift after a simulated one-hour machine outage",
        "data": "Published production schedule · Simulated outage",
        "plan": plan, "reviews": {}, "observations": [{"source": "scheduler", "event": event}],
        "provenance": provenance,
    }


def trace_source(board, fixture):
    provenance = fixture["provenance"]
    board.trace("source_provenance", None, {
        "record": provenance["record"], "projection_sha256": digest(provenance),
        "base_plan_sha256": digest(fixture["plan"]), "mode": "published schedule; simulated outage",
    })


def verify_shift(board, fixture):
    """Read the committed plan and check the full published shift around it."""
    view = board.status()
    observation = fixture["observations"][0]
    job = f"{observation['source']}/{observation['event']['event']}"
    receipt = board.verify(job)
    if (not receipt or receipt["readback"] != "current" or receipt["outcome"] != "recover"
            or len(receipt["moves"]) != 1 or view["revision"] != 1
            or receipt["plan_hash"] != view["plan_hash"]):
        raise ValueError("The production-board write could not be independently verified")

    provenance = fixture["provenance"]
    shift_check = confirm_repair(fixture["plan"], view["plan"], provenance)
    day_start = provenance["shift_first_period"]
    board.trace("textile_readback", job, {
        **shift_check, "machine": provenance["machine"], "product": provenance["selected_product"],
        "source": provenance["record"], "source_credit": SOURCE_CREDIT,
        "authorized_starts": [time_label(period, day_start) for period in provenance["authorized_start_periods"]],
        "revision": receipt["revision"], "plan_hash": receipt["plan_hash"],
    })
    return receipt, shift_check
