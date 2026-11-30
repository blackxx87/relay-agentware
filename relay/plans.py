"""Validate an operational plan at the local board import boundary."""

from relay.planner import MAX_MOVE_TASKS
from relay.policy import is_int, valid_name

SECTIONS = {"teams", "resources", "gates", "tasks", "commitments", "intake"}


def validate_capacity(capacity):
    return isinstance(capacity, dict) and all(
        isinstance(slot, str) and slot.isascii() and slot.isdecimal() and len(slot) <= 3
        and str(int(slot)) == slot and is_int(int(slot), 1, 365) and is_int(hours, 0, 10_000)
        for slot, hours in capacity.items()
    )


def named_list(value, domain=None):
    return isinstance(value, list) and all(
        valid_name(item) and (domain is None or item in domain) for item in value)


def validate_plan(plan):
    if not isinstance(plan, dict) or not SECTIONS <= plan.keys() \
            or any(not isinstance(plan[key], dict) for key in SECTIONS):
        raise ValueError("Plan requires teams, resources, gates, tasks, commitments and intake objects")

    if "recovery" in plan:
        policy = plan["recovery"]
        if not isinstance(policy, dict) or policy.keys() != {"max_moves"} \
                or not is_int(policy["max_moves"], 1, MAX_MOVE_TASKS):
            raise ValueError(f"Recovery policy requires max_moves from 1 to {MAX_MOVE_TASKS}")

    teams, resources, gates = (plan[section] for section in ("teams", "resources", "gates"))
    for key, team in teams.items():
        if not valid_name(key) or not isinstance(team, dict) or not named_list(team.get("skills")) \
                or not validate_capacity(team.get("capacity")):
            raise ValueError(f"Invalid team definition for {key!r}")
    for key, capacity in resources.items():
        if not valid_name(key) or not validate_capacity(capacity):
            raise ValueError(f"Invalid equipment capacity for {key!r}")
    for key, status in gates.items():
        if not valid_name(key) or type(status) is not bool:
            raise ValueError(f"Invalid approval gate for {key!r}")

    tasks = plan["tasks"]
    for table in (tasks, plan["intake"]):
        for key, task in table.items():
            if not valid_name(key) or not isinstance(task, dict):
                raise ValueError(f"Invalid task definition for {key!r}")
            team = task.get("team")
            if not valid_name(team) or team not in teams or not is_int(task.get("slot"), 1, 365) \
                    or not is_int(task.get("deadline"), 1, 365) \
                    or not is_int(task.get("hours"), 0, 10_000):
                raise ValueError(f"Task {key!r} needs a known team, slot, deadline and hours")
            if not named_list(task.get("depends", []), tasks) \
                    or not named_list(task.get("gates", []), gates):
                raise ValueError(f"Invalid prerequisite in task {key!r}")
            if "skill" in task and not valid_name(task["skill"]):
                raise ValueError(f"Invalid skill in task {key!r}")
            if "resource" in task and (not valid_name(task["resource"]) or task["resource"] not in resources):
                raise ValueError(f"Unknown equipment in task {key!r}")
            if "milestone" in task and type(task["milestone"]) is not bool:
                raise ValueError(f"Invalid milestone in task {key!r}")
            if not isinstance(task.get("allow", []), list) or any(
                not isinstance(choice, (list, tuple)) or len(choice) != 2
                or not valid_name(choice[0]) or choice[0] not in teams or not is_int(choice[1], 1, 365)
                for choice in task.get("allow", [])
            ):
                raise ValueError(f"Invalid allowed placement in task {key!r}")

    for key, commitment in plan["commitments"].items():
        if not isinstance(commitment, dict) or not is_int(commitment.get("deadline"), 1, 365) \
                or not commitment.get("tasks") or not named_list(commitment["tasks"], tasks):
            raise ValueError(f"Invalid commitment for {key!r}")
