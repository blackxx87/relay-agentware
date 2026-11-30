"""Regression checks for the simulation's units, evidence and sensitivity."""

import json
from pathlib import Path
import unittest

from examples.business_impact import reproduce
from examples.josse_replay import SAMPLE, replay
from relay.console import console_cases
from relay.impact import PATHS, calculate, load_report
from relay.proof import verify_proof

ROOT = Path(__file__).resolve().parents[1]


class ImpactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load_report()

    def test_equal_outage_with_a_separate_active_work_estimate(self):
        result = calculate(self.report, {})
        labor = result["labor"]
        self.assertEqual((result["case"], labor["ordinary"], labor["relay"], labor["difference"]),
                         ("textile-shift", 14, 6, 8))
        for path in PATHS:
            metrics = result["paths"][path]["operational"]
            self.assertEqual((metrics["delivery_delay_minutes"], metrics["machine_downtime_minutes"]), (0, 60))
            self.assertIsNone(metrics["crew_idle_minutes"])
            self.assertEqual(metrics["operation"]["unchanged_machine_assignments"], 12)
            self.assertEqual(metrics["operation"]["to_local_shift_time"], "18:45")
        save, = (line for line in labor["activities"]["ordinary"] if line["id"] == "save_textile_batch")
        self.assertEqual((save["count"], save["minutes_each"]), (1, 2))

    def test_batch_once_and_tie_or_negative_with_review_and_external_work(self):
        default = calculate(self.report, {"case":"ten-moves"})
        self.assertEqual(len(default["paths"]["ordinary"]["events"][0]["moves"]), 10)
        rows = {item["id"]:item["count"] for item in default["labor"]["activities"]["ordinary"]}
        self.assertEqual((rows["save_batch"], rows["prepare_batch"]), (1, 1))
        self.assertEqual(calculate(self.report, {"minutes":{"external_entry":8}})["labor"]["difference"], 0)
        self.assertEqual(calculate(self.report, {"preset":"unfavorable"})["labor"]["difference"], -3)
        self.assertEqual(calculate(self.report, {"case":"routine-update"})["labor"]["difference"], 0)

    def test_period_preserves_unknown_indicators(self):
        result = calculate(self.report, {})
        period = result["period"]
        self.assertEqual((period["incidents"], period["ordinary"], period["relay"], period["difference"]),
                         (11, 145, 86, 59))
        self.assertEqual(period["operational_known_subtotals"]["delivery_delay_minutes"]["unknown"], 1)
        result = calculate(self.report, {"counts":{"textile-shift":2,"machine-capacity":1}})
        downtime = result["period"]["operational_known_subtotals"]["machine_downtime_minutes"]
        self.assertEqual(downtime, {"ordinary":120, "relay":120, "unknown":1, "difference":0})
        for settings in ({"minutes":{"receipt":float("nan")}}, {"counts":{"textile-shift":True}},
                         {"minutes":{"receipt":241}}, {"case":"unlisted"}, {"counts":{"made-up":1}}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                calculate(self.report, settings)

    def test_all_saved_workflows_replay_with_identical_outcomes_and_plans(self):
        self.assertEqual(set(self.report["cases"]), set(console_cases()))
        new = reproduce()["cases"]
        for key, saved in self.report["cases"].items():
            self.assertEqual(saved["fixture_hash"], new[key]["fixture_hash"])
            for path in PATHS:
                measured = new[key][path]
                self.assertEqual(measured["events"], saved[path]["events"])
                self.assertEqual(measured["operational"], saved[path]["operational"])
                self.assertEqual(measured["final_plan_hash"], saved[path]["final_plan_hash"])
                checked = verify_proof(saved[path]["proof"], expected_head=saved[path]["head"])
                self.assertEqual(checked["revision"], len(measured["events"]))

    def test_jira_import_keeps_logged_effort_out_of_the_opening_estimate(self):
        source = json.loads(SAMPLE.read_bytes())
        self.assertEqual(len(source["issues"]), 6)
        results = replay(source)["issues"]
        saved = json.loads((ROOT / "evidence" / "josse-replay.json").read_bytes())["issues"]
        variants = set()
        for key, result in results.items():
            for path in PATHS:
                record = result[path]
                variants.add(record["events"][0]["outcome"])
                self.assertEqual(record["final_plan_hash"], saved[key][path]["final_plan_hash"])
                audit = [line["event"] for line in record["proof"]["records"]]
                initial = next(step for step in audit if step["action"] == "estimate_imported")
                arrival = next(step for step in audit if step["action"] == "queued")
                self.assertLess(initial["seq"], arrival["seq"])
                self.assertEqual(initial["body"]["initial_estimate_seconds"], result["estimate_hours"] * 3600)
                self.assertEqual(verify_proof(record["proof"], expected_head=record["head"])["revision"], 1)
        self.assertIn("observe", variants)
