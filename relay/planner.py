"""Evaluate the board and find the smallest authorized recovery."""

from collections import defaultdict
from copy import deepcopy
from itertools import combinations, product

MAX_MOVE_TASKS = 10
LEGACY_MOVE_TASKS = 2
MAX_ALTERNATIVES = 5_000
CANCEL_BATCH = 16


def move_limit(plan):
    return plan.get("recovery", {}).get("max_moves", LEGACY_MOVE_TASKS)


def inspect(plan):
    load = defaultdict(int)
    machines = defaultdict(int)
    issues = []
    commitments = {}
    for key, task in sorted(plan["tasks"].items()):
        slot = task["slot"]
        team = task["team"]
        load[team, slot] += task["hours"]
        if task.get("resource"):
            machines[task["resource"], slot] += task["hours"]
        if not 1 <= slot <= task["deadline"]:
            issues.append(f"{key}: slot {slot} falls outside its deadline {task['deadline']}")
        if task.get("skill") and task["skill"] not in plan["teams"][team]["skills"]:
            issues.append(f"{key}: {team} lacks {task['skill']}")
        for parent in task.get("depends", []):
            if plan["tasks"][parent]["slot"] >= slot:
                issues.append(f"{key}: must follow {parent}")
        for gate in task.get("gates", []):
            if not plan["gates"][gate]:
                issues.append(f"{key}: {gate} approval pending")

    for key, commitment in sorted(plan["commitments"].items()):
        done = max(plan["tasks"][task]["slot"] for task in commitment["tasks"])
        commitments[key] = {"finish": done, "promised": commitment["deadline"]}
        if done > commitment["deadline"]:
            issues.append(f"{key}: completion {done} exceeds promise {commitment['deadline']}")

    ledger = {}
    for team, policy in sorted(plan["teams"].items()):
        for slot in sorted({int(slot) for slot in policy["capacity"]}
                           | {s for t, s in load if t == team}):
            used = load[team, slot]
            ceiling = policy["capacity"].get(str(slot), 0)
            ledger[f"{team}/{slot}"] = {"used": used, "limit": ceiling}
            if used > ceiling:
                issues.append(f"{team}/{slot}: {used}/{ceiling}h team capacity")

    equipment = {}
    for resource, capacity in sorted(plan["resources"].items()):
        slots = {int(slot) for slot in capacity} | {slot for key, slot in machines if key == resource}
        for slot in sorted(slots):
            used, ceiling = machines[resource, slot], capacity.get(str(slot), 0)
            equipment[f"{resource}/{slot}"] = {"used": used, "limit": ceiling}
            if used > ceiling:
                issues.append(f"{resource}/{slot}: {used}/{ceiling}h equipment capacity")

    return {"issues": issues, "load": ledger, "equipment": equipment,
            "commitments": commitments, "approvals": dict(plan["gates"]),
            "milestones": {key: task["slot"] for key, task in plan["tasks"].items()
                           if task.get("milestone")}}


def affected_commitments(plan, task_ids):
    touched = set(task_ids)
    while True:
        dependants = {name for name, task in plan["tasks"].items()
                      if touched.intersection(task.get("depends", []))}
        if dependants <= touched:
            break
        touched.update(dependants)
    return sorted(name for name, commitment in plan["commitments"].items()
                  if touched.intersection(commitment["tasks"]))


def available_moves(plan, check):
    for index, (key, task) in enumerate(sorted(plan["tasks"].items())):
        if index and index % CANCEL_BATCH == 0:
            check()
        choices = []
        routes = sorted({tuple(route) for route in task.get("allow", [])})
        for route_index, (team, slot) in enumerate(routes):
            if route_index and route_index % CANCEL_BATCH == 0:
                check()
            if (team, slot) == (task["team"], task["slot"]):
                continue
            if task.get("skill") and task["skill"] not in plan["teams"][team]["skills"]:
                continue
            choices.append((key, team, slot))
        if choices:
            yield choices


def move_priority(plan, moves):
    tasks = plan["tasks"]
    return (
        len(moves),
        sum(tasks[key]["hours"] for key, _, _ in moves),
        sum(tasks[key]["team"] != team for key, team, _ in moves),
        sum(abs(tasks[key]["slot"] - slot) for key, _, slot in moves),
        moves,
    )


def capacity_lower_bound(plan, options, assessment, check):
    """Minimum moves needed by each overloaded bucket, ignoring incoming work."""
    if len(options) < 2:
        return 1
    overloaded = {
        (group, key): item["used"] - item["limit"]
        for group in ("load", "equipment") for key, item in assessment[group].items()
        if item["used"] > item["limit"]
    }
    relief = defaultdict(list)
    for index, choices in enumerate(options if overloaded else ()):
        if index and index % CANCEL_BATCH == 0:
            check()
        task = plan["tasks"][choices[0][0]]
        team, slot = task["team"], task["slot"]
        team_key = "load", f"{team}/{slot}"
        if team_key in overloaded:
            relief[team_key].append(task["hours"])
        if task.get("resource") and any(destination != slot for _, _, destination in choices):
            equipment_key = "equipment", f"{task['resource']}/{slot}"
            if equipment_key in overloaded:
                relief[equipment_key].append(task["hours"])

    lower = 1
    for index, (key, deficit) in enumerate(overloaded.items()):
        if index and index % CANCEL_BATCH == 0:
            check()
        for count, units in enumerate(sorted(relief[key], reverse=True), 1):
            if count % CANCEL_BATCH == 0:
                check()
            deficit -= units
            if deficit <= 0:
                lower = max(lower, count)
                break
        # An unrelievable bucket is still recorded by the normal diagnostics.
    return lower


def recover(plan, cancelled=lambda: False, *, assessment=None):
    """Return a plan only when fully checked and optimal in the searched space."""
    def check():
        if cancelled():
            raise InterruptedError("execution gate closed during search")

    check()
    options = list(available_moves(plan, check))
    lower = capacity_lower_bound(plan, options, assessment if assessment is not None else inspect(plan), check)
    checked = 0
    rejected = []
    nearest = None
    limit = move_limit(plan)
    for count in range(lower, min(limit, len(options)) + 1):
        best = None
        feasible = 0
        for group in combinations(options, count):
            for moves in product(*group):
                if checked >= MAX_ALTERNATIVES:
                    return None, [], {"checked": checked, "status": "budget_exhausted",
                                      "move_limit": limit, "lower_bound": lower, "rejected": rejected}
                if checked and checked % CANCEL_BATCH == 0:
                    check()
                checked += 1
                candidate = deepcopy(plan)
                for key, team, slot in moves:
                    candidate["tasks"][key].update(team=team, slot=slot)
                assessment = inspect(candidate)
                reasons = assessment["issues"]
                if reasons:
                    example = {"moves": moves, "issues": reasons}
                    if len(rejected) < 4:
                        rejected.append(example)
                    overflow = sum(max(0, item["used"] - item["limit"])
                                   for group in ("equipment", "load")
                                   for item in assessment[group].values())
                    proximity = (len(reasons), overflow, -count)
                    if nearest is None or proximity < nearest[0]:
                        nearest = (proximity, example)
                    continue
                feasible += 1
                rank = move_priority(plan, moves)
                if best is None or rank < best[0]:
                    best = (rank, candidate, moves)

        if best:
            rank, candidate, moves = best
            changes = [
                {"task": key, "hours": plan["tasks"][key]["hours"],
                 "from": [plan["tasks"][key]["team"], plan["tasks"][key]["slot"]],
                 "to": [team, slot]}
                for key, team, slot in moves
            ]
            return candidate, changes, {"checked": checked, "feasible_at_best_size": feasible,
                                         "status": "optimal", "move_limit": limit, "lower_bound": lower,
                                         "winning_rank": rank[:4], "rejected": rejected}
    status = "move_limit" if len(options) > limit else "infeasible"
    if nearest and nearest[1] not in rejected:
        rejected.append(nearest[1])
    return None, [], {"checked": checked, "status": status, "move_limit": limit, "lower_bound": lower, "rejected": rejected}
