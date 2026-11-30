"""Independent checks for the finite Relay evidence matrix."""

from collections import defaultdict
from copy import deepcopy
from itertools import product

AUTHORIZED_SOURCE = {
    "estimate": "estimator", "capacity": "staffing", "availability": "scheduler",
    "dependency": "supplier", "approval": "owner", "incident": "owner", "scope": "requests",
}


def constraints_hold(plan, placements):
    tasks = plan["tasks"]
    team_hours = defaultdict(int)
    equipment_hours = defaultdict(int)
    for name, task in tasks.items():
        team, slot = placements[name]
        team_policy = plan["teams"][team]
        if not 1 <= slot <= task["deadline"] or (
                "skill" in task and task["skill"] not in team_policy["skills"]):
            return False
        if any(placements[parent][1] >= slot for parent in task.get("depends", ())) or (
                not all(plan["gates"][gate] for gate in task.get("gates", ()))):
            return False
        team_hours[team, slot] += task["hours"]
        if team_hours[team, slot] > team_policy["capacity"].get(str(slot), 0):
            return False
        if "resource" in task:
            resource = task["resource"]
            equipment_hours[resource, slot] += task["hours"]
            if equipment_hours[resource, slot] > plan["resources"][resource].get(str(slot), 0):
                return False
    return all(placements[name][1] <= commitment["deadline"]
               for commitment in plan["commitments"].values() for name in commitment["tasks"])


def optimum(plan):
    """Enumerate the finite Cartesian product and rank valid assignments."""
    tasks = plan["tasks"]
    placements = {name: (task["team"], task["slot"]) for name, task in tasks.items()}
    if constraints_hold(plan, placements):
        return ()
    choices = {
        name: sorted({tuple(route) for route in task.get("allow", ())} | {placements[name]})
        for name, task in sorted(tasks.items()) if task.get("allow")
    }
    limit = plan.get("recovery", {}).get("max_moves", 2)
    best = None
    for assignments in product(*choices.values()):
        moves = tuple((name, *target) for name, target in zip(choices, assignments)
                      if target != placements[name])
        if len(moves) > limit or best and len(moves) > best[0]:
            continue
        if not constraints_hold(plan, {**placements, **dict(zip(choices, assignments))}):
            continue
        rank = (len(moves), sum(tasks[name]["hours"] for name, _, _ in moves),
                sum(placements[name][0] != team for name, team, _ in moves),
                sum(abs(placements[name][1] - slot) for name, _, slot in moves), moves)
        if best is None or rank < best:
            best = rank
    return None if best is None else best[-1]


def apply_event(plan, event):
    """Apply only authorized evidence fields defined by the tested scenario kinds."""
    kind, target, value = (event[key] for key in ("kind", "target", "value"))
    plan = deepcopy(plan)
    if kind == "estimate":
        plan["tasks"][target]["hours"] = value
    elif kind == "dependency":
        assert plan["tasks"][target]["milestone"]
        plan["tasks"][target]["slot"] = value
    elif kind in ("availability", "capacity"):
        name, _, slot = target.rpartition("/")
        capacity = plan["resources"][name] if kind == "availability" else plan["teams"][name]["capacity"]
        assert slot in capacity
        capacity[slot] = value
    elif kind == "approval":
        plan["gates"][target] = value
    elif kind == "incident":
        assert target not in plan["tasks"]
        plan["tasks"][target] = {**plan["intake"][target], "hours": value}
    else:
        raise AssertionError(f"Untested event kind: {kind}")
    return plan


def verify_step(plan, reviews, observation, receipt, decision):
    event = observation["event"]
    kind = event["kind"]
    topic = f"{kind}/{event['target']}"
    assert observation["source"] == AUTHORIZED_SOURCE[kind]
    assert decision["source_reference"] == event["reference"] and decision["source_version"] == event["version"]
    assert receipt["outcome"] == decision["outcome"] and receipt["moves"] == decision["moves"]
    assert receipt["readback"] == "current"
    if kind == "scope":
        assert (event["target"] in plan["intake"] and event["target"] not in plan["tasks"]
                and decision["outcome"] == "review" and decision["search"] is None)
        assert decision["reason"] == "proposed work requires approval before it can enter the plan"
        assert receipt["moves"] == []
        next_plan = plan
        comparison = "approval_required"
    else:
        next_plan = apply_event(plan, event)
        ideal = optimum(next_plan)
        search = decision["search"]
        actual = tuple((m["task"], *m["to"]) for m in receipt["moves"])
        if decision["outcome"] == "review":
            assert ideal != () and not actual
            status = search["status"]
            if status == "budget_exhausted":
                assert search["checked"] == 5_000
                assert decision["reason"] == "search budget exhausted before a safe minimum could be verified"
                comparison = "budget_review_feasible" if ideal else "budget_review"
            else:
                assert ideal is None and status in {"infeasible", "move_limit"}
                expected = ("no safe recovery exists in the allowed assignments" if status == "infeasible"
                            else f"no safe recovery within the {search['move_limit']}-move policy")
                assert decision["reason"] == expected
                comparison = "infeasible"
        else:
            assert actual == ideal
            expected = "recover" if ideal else ("resolved" if reviews.get(topic) == "open" else "observe")
            assert decision["outcome"] == expected
            if ideal:
                assert search["status"] == "optimal"
            else:
                assert search is None
            for move in receipt["moves"]:
                task = next_plan["tasks"][move["task"]]
                assert move["to"] in task["allow"]
                assert move["from"] == [task["team"], task["slot"]] and move["hours"] == task["hours"]
                task["team"], task["slot"] = move["to"]
            assert not decision["after"]["issues"]
            comparison = "optimum"
    if decision["outcome"] == "review":
        lifecycle = {"open": "updated", "resolved": "reopened"}.get(reviews.get(topic), "opened")
        assert decision["review_lifecycle"] == lifecycle
        reviews[topic] = "open"
    elif decision["outcome"] in {"resolved", "recover"} and topic in reviews:
        reviews[topic] = "resolved"
    return next_plan, comparison
