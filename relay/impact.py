"""Calculate editable active-work estimates from verified scenario traces."""

import json
from math import isfinite
from pathlib import Path

REPORT = Path(__file__).resolve().parents[1] / "evidence" / "business-impact.json"
DEFAULT_CASE = "textile-shift"
PATHS = ("ordinary", "relay")
PRESETS = ("conservative", "central", "unfavorable")
# Minutes are adjustable modeling inputs. They are not measured worker durations.
TASKS = {
    "read_event": ("Planner", "Read and check the incoming evidence", (1, 2, 1)),
    "check_constraints": ("Planner", "Check capacity, permissions and protected dates", (2, 3, 1)),
    "prepare_batch": ("Planner", "Prepare one batch of permitted reassignments", (2, 3, 1)),
    "save_batch": ("Planner", "Save the change or review in one batch", (1, 2, 1)),
    "save_textile_batch": ("Planner", "Enter the revised placement as one schedule update", (1, 2, 1)),
    "external_entry": ("Planner", "Copy the batch to a separate system when needed", (0, 0, 0)),
    "verify_batch": ("Planner", "Check the saved change against the commitments", (1, 2, 1)),
    "quick_entry": ("Planner", "Enter and check a routine update in one pass", (1.5, 2, 1)),
    "receipt_quick": ("Planner", "Review the receipt for a routine update", (2, 2, 3)),
    "receipt": ("Planner", "Review the receipt, changes and protected dates", (6, 4, 8)),
    "draft_review": ("Planner", "Draft and route the review request", (1, 2, 1)),
    "investigate": ("Planner", "Triage the unresolved constraint and request input", (5, 7, 9)),
    "handoff": ("Planner", "Send one batch handoff or review notice", (1, 1, 1)),
    "acknowledge": ("Receiving lead", "Check and acknowledge the batch or notice", (1, 1, 1)),
    "approval": ("Owner", "Record the supplied sign-off decision", (2, 3, 4)),
    "owner_review": ("Owner", "Triage a pending scope or approval exception", (3, 5, 6)),
}
MIX = {
    "shared-migration": 2,
    "ten-moves": 1,
    "qa-absence": 2,
    "routine-update": 4,
    "scope-request": 1,
    "approval-withdrawn": 1,
}
METRICS = ("delivery_delay_minutes", "machine_downtime_minutes", "crew_idle_minutes")
TEXTILE_TIME_SOURCE = "https://essay.utwente.nl/fileshare/file/92546/deBeurs_BA_BMS.pdf#page=30"


def load_report():
    return json.loads(REPORT.read_text(encoding="utf-8"))


def minutes_for(preset):
    if preset not in PRESETS:
        raise ValueError("Choose a listed estimate profile")
    index = PRESETS.index(preset)
    return {name: values[index] for name, (_, _, values) in TASKS.items()}


def activity_counts(case_id, kind, outcome, path):
    """Count active work units from a modeled handling path for one event."""
    active = {}
    if outcome == "observe":
        active["quick_entry" if path == "ordinary" else "receipt_quick"] = 1
    elif path == "ordinary":
        active.update(read_event=1, check_constraints=1, verify_batch=1)
        save = "save_textile_batch" if case_id == "textile-shift" else "save_batch"
        active[save] = 1
        if outcome == "recover":
            active["prepare_batch"] = 1
        if outcome == "review":
            active["draft_review"] = 1
    else:
        active["receipt"] = 1
        if outcome == "recover":
            active["external_entry"] = 1
    if outcome in ("recover", "review", "resolved"):
        active.update(handoff=1, acknowledge=1)
    if kind == "approval":
        active["approval"] = 1
    if outcome == "review":
        active["investigate"] = 1
        if kind in ("approval", "scope"):
            active["owner_review"] = 1
    return active


def task_rows(run, rates):
    counts = {}
    for step in run["events"]:
        for name, count in step["active_units"].items():
            counts[name] = counts.get(name, 0) + count
    return [{"id":name, "role":TASKS[name][0], "activity":TASKS[name][1],
             "count":count, "minutes_each":rates[name], "minutes_total":count * rates[name]}
            for name, count in counts.items()]


def labor(case, rates):
    rows = {path:task_rows(case[path], rates) for path in PATHS}
    totals = {path:sum(line["minutes_total"] for line in rows[path]) for path in PATHS}
    relay_receipt = sum(line["minutes_total"] for line in rows["relay"]
                        if line["id"] in ("receipt", "receipt_quick"))
    return {
        "activities":rows, "ordinary":totals["ordinary"], "relay":totals["relay"],
        "difference":totals["ordinary"] - totals["relay"],
        "break_even_receipt_minutes":totals["ordinary"] - (totals["relay"] - relay_receipt),
    }


def checked_values(values, allowed, *, counts=False):
    if not isinstance(values, dict) or values.keys() - allowed.keys():
        raise ValueError("Unrecognized assumption or scenario")
    for value in values.values():
        if counts:
            valid = type(value) is int and 0 <= value <= 1000
        else:
            valid = (type(value) in (int, float) and 0 <= value <= 240 and isfinite(value))
        if not valid:
            raise ValueError("Enter a whole count from 0 to 1,000" if counts else
                             "Enter active minutes from 0 to 240")
    return values


def modeled_period(cases, counts, rates):
    incident_count = sum(counts.values())
    totals = dict.fromkeys(PATHS, 0)
    metrics = {metric:{"ordinary":0, "relay":0, "unknown":0} for metric in METRICS}
    for name, count in counts.items():
        if not count:
            continue
        case = cases[name]
        estimate = labor(case, rates)
        for path in PATHS:
            totals[path] += count * estimate[path]
        for name, values in metrics.items():
            amounts = {path:case[path]["operational"][name] for path in PATHS}
            if None in amounts.values():
                values["unknown"] += count
            else:
                for path in PATHS:
                    values[path] += count * amounts[path]
    for values in metrics.values():
        values["difference"] = values["ordinary"] - values["relay"]
    return {"incidents":incident_count, **totals, "difference":totals["ordinary"]-totals["relay"],
            "operational_known_subtotals":metrics}


def calculate(report, settings):
    if not isinstance(settings, dict) or settings.keys() - {"case", "preset", "minutes", "counts"}:
        raise ValueError("Use case, preset, minutes and counts")
    cases = report["cases"]
    case_id = settings.get("case", DEFAULT_CASE)
    if not isinstance(case_id, str) or case_id not in cases:
        raise ValueError("Choose a listed scenario")
    rates = minutes_for(settings.get("preset", "central"))
    rates.update(checked_values(settings.get("minutes", {}), rates))
    counts = settings.get("counts", MIX)
    checked_values(counts, cases, counts=True)
    case = cases[case_id]
    return {
        "case":case_id, "label":case["label"], "basis":case["basis"], "note":case["note"],
        "time_assumption_source":case.get("time_assumption_source"),
        "paths":{path:{key:case[path][key] for key in ("events", "operational", "head")} for path in PATHS},
        "rates":rates, "counts":counts, "labor":labor(case, rates),
        "profiles":{preset:labor(case, minutes_for(preset))["difference"] for preset in PRESETS},
        "period":modeled_period(cases, counts, rates),
        "period_profiles":{preset:modeled_period(cases, counts, minutes_for(preset))["difference"]
                           for preset in PRESETS},
    }


def model_controls(report):
    return {
        "tasks":{name:{"role":role, "activity":activity} for name, (role, activity, _) in TASKS.items()},
        "presets":{preset:minutes_for(preset) for preset in PRESETS},
        "counts":MIX, "cases":{name:case["label"] for name, case in report["cases"].items()},
        "initial":calculate(report, {}),
    }
