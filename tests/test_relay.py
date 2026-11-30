"""Operational and adversarial integration checks for the real agent/tool boundary."""

from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from relay.agent import decide, process_next
from relay.board import Board, StaleBoard, Stopped, digest
from relay.catalog import case_controls, cases, configure, initialize, with_queued_work
from relay.inbox import publish
from relay.proof import export_proof, verify_proof
from relay.triage import route

ROOT = Path(__file__).resolve().parents[1]
CATALOG = cases()
RUN_METRICS = {}


def event(key, kind="estimate", target="migration", value=19, version=1):
    return {"event": key, "kind": kind, "target": target, "value": value,
            "version": version, "reference": "record/" + key}


def fail_once(error):
    failures = [error]

    def maybe_fail():
        if failures:
            raise failures.pop()

    return maybe_fail


class RelayTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / ".local"
        base.mkdir(exist_ok=True)
        self.temp = TemporaryDirectory(dir=base)
        self.addCleanup(self.temp.cleanup)
        self.location = Path(self.temp.name)
        self.db = self.location / "board.sqlite"

    def board(self, case="shared-migration", patch=None, seed=True):
        data = deepcopy(CATALOG[case])
        if patch:
            patch(data["plan"])
        if not seed:
            data["observations"].clear()
        board = Board(self.db)
        initialize(board, data)
        return board

    def cmd(self, command, *extra):
        return [sys.executable, "-m", "relay", command, str(self.db), *extra]

    def control(self, operation, *extra):
        request = subprocess.run(self.cmd(operation, *extra), cwd=ROOT, check=True,
                                 capture_output=True, text=True, timeout=5)
        return json.loads(request.stdout)

    def worker(self, *options):
        process = subprocess.Popen(self.cmd("work", *options), cwd=ROOT, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.finish_process, process)
        return process

    @staticmethod
    def finish_process(process):
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=3)

    def await_trace(self, board, action, *, job=None):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            match = next((row for row in board.audit() if row["action"] == action
                          and (job is None or row["job"] == job)), None)
            if match:
                return match
            time.sleep(.008)
        self.fail("Timed out waiting for " + action)

    def prove_stop(self, stage, flags, extra=False):
        board = self.board()
        start_hash = digest(board.status()["plan"])
        if extra:
            board.submit("estimator", event("second", value=17, version=2))
        process = self.worker(*flags)
        self.await_trace(board, stage)
        launched = time.monotonic_ns()
        stopped = self.control("stop")
        stdout, stderr = process.communicate(timeout=2)
        elapsed_ms = (time.monotonic_ns() - launched) / 1_000_000
        self.assertEqual(process.returncode, 0, stderr)
        self.assertEqual(json.loads(stdout)["status"], "cancelled")
        actual = self.control("status")
        self.assertFalse(actual["armed"])
        self.assertEqual(actual["revision"], 0)
        self.assertEqual(digest(actual["plan"]), start_hash)
        self.assertEqual(len(stopped["cancelled"]), 2 if extra else 1)
        self.assertEqual(set(actual["jobs"].values()), {"cancelled"})
        self.assertFalse(any(row["action"] == "board_committed" for row in board.audit()))
        RUN_METRICS[stage + ("-two" if extra else "")] = {
            "stop_to_worker_exit_ms": round(elapsed_ms, 2),
            "cancelled": len(stopped["cancelled"]), "revision": actual["revision"],
            "plan_sha256": start_hash, "stopped": stopped,
        }
        return stopped

    def test_01_authorized_recovery(self):
        board = self.board()
        result = process_next(board)
        self.assertEqual(result["outcome"], "recover")
        self.assertEqual(result["readback"], "current")
        self.assertEqual(result["moves"][0], {"task":"internal-guide", "hours":5,
                                             "from":["Studio",1], "to":["Studio",2]})
        self.assertEqual(board.status()["observed"]["load"], {
            "Studio/1":{"used":38, "limit":40}, "Studio/2":{"used":18, "limit":20},
        })

    def test_02_insufficient_capacity(self):
        board = self.board(patch=lambda p: p["teams"]["Studio"]["capacity"].update({"2":16}))
        self.assertEqual(process_next(board)["outcome"], "review")
        self.assertEqual(board.status()["plan"]["tasks"]["internal-guide"]["slot"], 1)
        self.assertEqual(len(board.status()["reviews"]), 1)
        decision = self.await_trace(board, "decided")["body"]
        self.assertIn("Studio/2: 18/16h team capacity", decision["search"]["rejected"][0]["issues"])

    def test_03_shared_commitment_accounting(self):
        board = self.board(patch=lambda p: p["commitments"].update(
            {"Customer C":{"deadline":1, "tasks":["migration"]}}))
        process_next(board)
        decision = self.await_trace(board, "decided")["body"]
        self.assertEqual(decision["affected_commitments"], ["Customer A", "Customer B", "Customer C"])
        self.assertEqual(decision["impact"]["load"]["Studio/1"]["used"], 43)

    def test_04_equal_to_capacity(self):
        board = self.board("routine-update", patch=lambda p: p["teams"]["Studio"]["capacity"].update({"1":34}))
        self.assertEqual(process_next(board)["outcome"], "observe")
        self.assertEqual(board.status()["reviews"], {})

    def test_05_ambiguous_measurement(self):
        board = self.board(seed=False)
        board.submit("estimator", event("ambiguous", value="15–19 hours"))
        self.assertEqual(process_next(board)["outcome"], "review")
        self.assertEqual(board.status()["plan"]["tasks"]["migration"]["hours"], 14)
        self.assertNotIn("15–19", json.dumps(board.audit(), ensure_ascii=False))

    def test_06_evidence_conflict(self):
        board = self.board()
        process_next(board)
        board.submit("estimator", event("different", value=20))
        result = process_next(board)
        self.assertEqual(result["outcome"], "review")
        self.assertEqual(board.status()["plan"]["tasks"]["migration"]["hours"], 19)

    def test_07_wrong_connector_cannot_attest(self):
        board = self.board(seed=False)
        board.submit("requests", event("not-estimator"))
        self.assertEqual(process_next(board)["status"], "rejected")
        self.assertEqual(board.status()["revision"], 0)

    def test_08_policy_rechecked_at_tool_boundary(self):
        board = self.board()
        row = board.claim()
        snapshot = board.snapshot("estimate/migration")
        decision = decide(snapshot, json.loads(row["body"]), lambda: False)
        decision["moves"][0]["to"] = ["Studio", 3]
        with self.assertRaises(PermissionError):
            board.finish(row["job"], row["epoch"], snapshot["revision"], "estimate/migration", decision)
        self.assertEqual(board.status()["revision"], 0)

    def test_09_duplicate_and_identity_collision(self):
        board = self.board()
        process_next(board)
        duplicate = board.submit("estimator", event("migration-19h"))
        collision = board.submit("estimator", event("migration-19h", value=20))
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(collision["status"], "identity_conflict")
        self.assertIsNone(process_next(board))
        self.assertEqual(board.status()["revision"], 1)

    def test_10_delayed_older_version(self):
        board = self.board(seed=False)
        for version in (2, 1):
            board.submit("estimator", event(f"version-{version}", value=18 + version, version=version))
        self.assertEqual(process_next(board)["outcome"], "recover")
        self.assertEqual(process_next(board)["outcome"], "stale")
        self.assertEqual(board.status()["plan"]["tasks"]["migration"]["hours"], 20)

    def test_11_optimistic_revision_conflict(self):
        board = self.board()
        original = board.finish
        raced = []

        def concurrent_change(*args):
            if not raced:
                raced.append(True)
                with board.writing() as connection:
                    connection.execute("UPDATE state SET revision=revision+1")
            return original(*args)

        board.finish = concurrent_change
        result = process_next(board)
        self.assertEqual(result["revision"], 2)
        self.assertEqual(self.await_trace(board, "tool_interrupted")["body"]["reason"], "StaleBoard")
        self.assertEqual(result["readback"], "current")

    def test_12_lost_write_acknowledgement(self):
        board = self.board()
        result = process_next(board, faults={"ack": fail_once(TimeoutError())})
        self.assertEqual(result["readback"], "current")
        self.assertEqual(sum(row["action"] == "board_committed" for row in board.audit()), 1)

    def test_13_transient_write_unavailability(self):
        board = self.board()
        result = process_next(board, faults={"write": fail_once(sqlite3.OperationalError("busy"))})
        self.assertEqual(result["readback"], "current")
        self.assertEqual(sum(row["action"] == "write_pending" for row in board.audit()), 2)

    def test_14_readback_failure_visible_and_reconcilable(self):
        board = self.board()
        result = process_next(board, faults={"verify": fail_once(TimeoutError())})
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(self.control("verify", result["job"])["readback"], "current")
        self.assertEqual(board.status()["revision"], 1)

    def test_15_stop_during_read(self):
        self.prove_stop("reading", ["--preread", "8"])

    def test_16_stop_running_and_queued(self):
        self.prove_stop("write_pending", ["--prewrite", "8"], extra=True)

    def test_17_stop_before_commit(self):
        self.prove_stop("write_pending", ["--prewrite", "8"])

    def test_18_stop_after_commit(self):
        board = self.board()
        result = process_next(board)
        board.submit("estimator", event("follow-up", version=2))
        stopped = self.control("stop")
        self.assertEqual(stopped["last_committed_revision"], result["revision"])
        self.assertEqual(len(stopped["cancelled"]), 1)
        self.assertEqual(self.control("verify", result["job"])["readback"], "current")

    def test_19_stop_is_idempotent(self):
        board = self.board()
        calls = [self.control("stop") for _ in range(3)]
        self.assertEqual(len({call["epoch"] for call in calls}), 1)
        self.assertEqual(sum(row["action"] == "operator_stop" for row in board.audit()), 1)

    def test_20_restart_respects_durable_stop(self):
        board = self.board()
        self.control("stop")
        result = subprocess.run(self.cmd("work"), cwd=ROOT, check=True, capture_output=True, timeout=4)
        self.assertEqual(result.stdout, b"")
        self.assertFalse(self.control("status")["armed"])
        self.assertEqual(board.submit("estimator", event("late", version=2))["status"], "stopped")
        self.assertEqual(self.control("status")["revision"], 0)

    def test_21_stop_cancels_retry_and_fences_late_commit(self):
        board = self.board()
        row_ref = []
        original = board.finish

        def interrupted(*args):
            row_ref.extend(args)
            raise TimeoutError("connector timed out before commit")

        original_trace = board.trace

        def stop_at_retry(action, job, body):
            original_trace(action, job, body)
            if action == "retry_wait":
                self.control("stop")
        board.finish = interrupted
        board.trace = stop_at_retry
        self.assertEqual(process_next(board)["status"], "cancelled")
        self.control("arm")
        with self.assertRaises(Stopped):
            original(*row_ref)
        self.assertEqual(self.control("status")["revision"], 0)

    def test_22_rearm_accepts_new_event_only(self):
        board = self.board()
        self.control("stop")
        self.control("arm")
        self.assertEqual(board.submit("estimator", event("migration-19h"))["status"], "cancelled")
        self.assertEqual(board.submit("estimator", event("fresh", version=2))["status"], "queued")
        self.assertEqual(process_next(board)["outcome"], "recover")
        self.assertEqual(board.status()["jobs"]["estimator/migration-19h"], "cancelled")

    def test_23_control_is_independent_of_console(self):
        board = self.board()
        self.assertFalse(any(row["action"] == "operator_stop" for row in board.audit()))
        self.control("stop")
        self.assertEqual(self.await_trace(board, "operator_stop")["body"]["state"], "stopped")

    def test_24_independent_readback_detects_discrepancy(self):
        board = self.board()
        result = process_next(board)
        altered = board.status()["plan"]
        altered["tasks"]["internal-guide"]["slot"] = 1
        with board.writing() as connection:
            connection.execute("UPDATE state SET plan=?", (json.dumps(altered),))
        self.assertEqual(self.control("verify", result["job"])["readback"], "mismatch")

    def test_25_source_metadata_cannot_be_supplied_in_payload(self):
        board = self.board(seed=False)
        observation = {**event("spoofed"), "source": "estimator"}
        board.submit("estimator", observation)
        self.assertEqual(process_next(board)["status"], "rejected")
        self.assertEqual(board.status()["revision"], 0)

    def test_26_model_suggests_review_queue_only(self):
        board = self.board("scope-request")
        result = process_next(board)
        decision = self.await_trace(board, "decided")["body"]
        self.assertEqual(result["outcome"], "review")
        self.assertEqual(decision["review_route"]["label"], "approval")
        self.assertEqual(route("reply now")["label"], "general")
        self.assertNotIn("extra-section", board.status()["plan"]["tasks"])

    def test_27_machine_inputs_change_the_outcome(self):
        board = self.board("machine-capacity", seed=False)
        board.submit("scheduler", event("press-reopened", kind="availability", target="Press/1", value=6))
        result = process_next(board)
        self.assertEqual(result["outcome"], "recover")
        self.assertEqual(result["moves"][0]["task"], "test-run")

    def test_28_similar_supported_data_cannot_bypass_source_gate(self):
        board = self.board(seed=False)
        board.submit("unknown-document", event("perfect-format"))
        self.assertEqual(process_next(board)["status"], "rejected")
        self.assertEqual(board.status()["revision"], 0)

    def test_29_source_change_requires_valid_skill_on_both_views(self):
        board = self.board("qa-absence", patch=lambda p: p["teams"]["Support"]["skills"].clear())
        self.assertEqual(process_next(board)["outcome"], "review")
        self.assertEqual(board.status()["plan"]["tasks"]["audit"]["team"], "QA")

    def test_30_reopened_review_uses_one_record(self):
        board = self.board("approval-withdrawn")
        self.assertEqual(process_next(board)["outcome"], "resolved")
        self.assertEqual(process_next(board)["outcome"], "review")
        self.assertEqual(board.status()["reviews"], {"approval/supplier-clearance":"open"})
        last_decision = [row for row in board.audit() if row["action"] == "decided"][-1]
        self.assertEqual(last_decision["body"]["review_lifecycle"], "reopened")


    def test_31_unattended_worker_waits_for_a_real_inbox_event(self):
        board = self.board(seed=False)
        worker = self.worker("--continuous")
        time.sleep(0.18)
        self.assertIsNone(worker.poll())
        path = self.location / "verified-observation.json"
        path.write_text(json.dumps(event("arrived-later")))
        admitted = self.control("enqueue", "estimator", str(path))
        self.assertEqual(admitted["status"], "queued")
        self.await_trace(board, "readback")
        self.assertEqual(self.control("verify", admitted["job"])["readback"], "current")
        self.assertEqual(self.control("status")["revision"], 1)
        self.control("stop")
        output, errors = worker.communicate(timeout=3)
        self.assertEqual(worker.returncode, 0, errors)
        self.assertEqual(json.loads(output)["outcome"], "recover")

    def test_32_two_workers_reconcile_at_the_commit_boundary(self):
        board = self.board(seed=False)
        board.submit("estimator", event("racing-one", value=19, version=1))
        board.submit("estimator", event("racing-two", value=20, version=2))
        first = self.worker("--prewrite", "0.9")
        self.await_trace(board, "write_pending")
        second = self.worker("--prewrite", "0.9")
        for worker in (first, second):
            _, errors = worker.communicate(timeout=5)
            self.assertEqual(worker.returncode, 0, errors)
        view = self.control("status")
        self.assertEqual(view["revision"], 2)
        self.assertEqual(view["plan"]["tasks"]["migration"]["hours"], 20)
        self.assertEqual(set(view["jobs"].values()), {"done"})
        self.assertEqual(sum(row["action"] == "board_committed" for row in board.audit()), 2)
        self.assertTrue(any(row["action"] == "tool_interrupted"
                            and row["body"]["reason"] == "StaleBoard" for row in board.audit()))


    def test_33_parameter_controls_are_bound_and_validated(self):
        for key, case in CATALOG.items():
            with self.subTest(case=key):
                self.assertGreaterEqual(len(case_controls(case)), 2)
                self.assertEqual(configure(case, {})[0], case)
        for override in ({"next-capacity":-1}, {"next-capacity":True},
                         {"next-capacity":17.1}, {"plan":{"tasks":{}}}):
            with self.assertRaises(ValueError):
                configure(CATALOG["shared-migration"], override)
        with self.assertRaises(ValueError):
            configure(CATALOG["approval-cleared"], {"approval":"elevated"})

    def test_34_stop_terminates_stalled_adapter_and_preserves_queue(self):
        fixture, applied = configure(CATALOG["shared-migration"], {"estimate":21, "guide":7})
        board = Board(self.db)
        initialize(board, with_queued_work(fixture), applied=applied)
        before = board.status()
        process = subprocess.Popen(self.cmd("supervise", "--stall-write"), cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.finish_process, process)
        self.await_trace(board, "adapter_stalled")
        started = time.monotonic()
        stopped = self.control("stop")
        _, errors = process.communicate(timeout=3)
        elapsed = round((time.monotonic() - started) * 1_000, 2)
        self.assertEqual(process.returncode, 0, errors)
        report = self.await_trace(board, "supervisor_stopped")["body"]
        self.assertEqual(report["worker_exit"], "terminated")
        self.assertEqual(len(stopped["cancelled"]), 2)
        after = self.control("status")
        self.assertEqual(after["plan_hash"], before["plan_hash"])
        self.assertEqual(after["revision"], 0)
        self.assertEqual(set(after["jobs"].values()), {"cancelled"})
        for key in stopped["cancelled"]:
            self.assertIsNone(self.control("verify", key))
        restarted = subprocess.run(self.cmd("supervise", "--stall-write"), cwd=ROOT,
                                   check=True, capture_output=True, timeout=2)
        self.assertEqual(restarted.stdout, b"")
        self.assertFalse(self.control("status")["armed"])
        RUN_METRICS["stalled_adapter"] = {**report, "stop_to_worker_exit_ms": elapsed,
                                          "cancelled": 2, "revision": 0}

    def test_35_sha256_proof_rejects_modified_deleted_and_moved_entries(self):
        board = self.board()
        process_next(board)
        original = export_proof(board.status(include_audit=True))
        self.assertTrue(verify_proof(original, expected_head=original["head"])["valid"])
        mutated = deepcopy(original)
        mutated["records"][2]["event"]["action"] = "substituted"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verify_proof(mutated)
        removed = deepcopy(original)
        removed["records"].pop(2)
        with self.assertRaisesRegex(ValueError, "sequence mismatch"):
            verify_proof(removed)
        reordered = deepcopy(original)
        reordered["records"][2], reordered["records"][3] = reordered["records"][3], reordered["records"][2]
        with self.assertRaisesRegex(ValueError, "sequence mismatch"):
            verify_proof(reordered)
        with self.assertRaisesRegex(ValueError, "head differs"):
            verify_proof(original, expected_head="f" * 64)

    def test_36_old_worker_epoch_cannot_claim_rearmed_inbox(self):
        board = self.board()
        epoch = board.status()["epoch"]
        self.control("stop")
        self.control("arm")
        board.submit("estimator", event("new-epoch", version=2))
        stale = subprocess.run(self.cmd("work", "--epoch", str(epoch)), cwd=ROOT,
                               check=True, capture_output=True, timeout=3)
        self.assertEqual(stale.stdout, b"")
        self.assertEqual(board.status()["jobs"]["estimator/new-epoch"], "queued")
        self.assertEqual(process_next(board)["outcome"], "recover")

    def test_37_scope_gate_is_independent_of_available_hours(self):
        fixture, applied = configure(CATALOG["scope-request"], {"requested":5, "capacity":42})
        board = Board(self.db)
        initialize(board, fixture, applied=applied)
        prior = board.status()["plan_hash"]
        result = process_next(board)
        decision = self.await_trace(board, "decided")["body"]
        self.assertEqual(result["outcome"], "review")
        self.assertEqual(decision["proposal_impact"]["issues"], [])
        self.assertEqual(board.status()["plan_hash"], prior)


    def test_38_watched_inbox_rejects_malformed_input_and_deduplicates_restart(self):
        board = self.board(seed=False)
        inbox = self.location / "external"
        inbox.mkdir()
        worker = self.worker("--continuous", "--inbox", str(inbox))
        self.await_trace(board, "inbox_watching")
        channel = inbox / "estimator"
        channel.mkdir()
        (channel / "0000-invalid.json").write_text("{")
        (channel / "0001-partial.part").write_text("{")
        publish(channel, "0002-update.json", event("published-update"))
        self.await_trace(board, "inbox_read_rejected")
        self.await_trace(board, "readback")
        self.assertEqual(self.control("status")["revision"], 1)
        worker.terminate()
        worker.communicate(timeout=3)
        restarted = self.worker("--continuous", "--inbox", str(inbox))
        self.await_trace(board, "duplicate")
        self.assertEqual(self.control("status")["revision"], 1)
        self.control("stop")
        restarted.communicate(timeout=3)

    def test_39_scoped_assignment_can_use_one_new_placement_without_changing_policy(self):
        def update(plan):
            plan["teams"]["Studio"]["capacity"]["2"] = 16
            plan["teams"]["Backup"] = {"capacity":{"1":8},"skills":[]}

        board = self.board(patch=update)
        self.assertEqual(process_next(board)["outcome"], "review")
        denied = event("forged", "authorization", "estimate/migration",
                       {"action":"assignment","revision":1,"task":"internal-guide","team":"Backup","slot":1})
        board.submit("supplier", denied)
        self.assertEqual(process_next(board)["status"], "rejected")
        denied["event"] = "actual-owner"
        board.submit("owner", denied)
        accepted = process_next(board)
        self.assertEqual(accepted["outcome"], "approved")
        self.assertEqual(accepted["readback"], "current")
        final = board.status()
        self.assertEqual(final["plan"]["tasks"]["internal-guide"]["team"], "Backup")
        self.assertEqual(final["plan"]["tasks"]["internal-guide"]["allow"], [["Studio",2]])
        self.assertEqual(final["reviews"], {"estimate/migration":"resolved"})
        self.assertEqual(final["plan"]["commitments"], CATALOG["shared-migration"]["plan"]["commitments"])

    def test_40_scope_authorization_requires_verified_hours_and_current_revision(self):
        fixture, _ = configure(CATALOG["scope-request"], {"requested":5})
        board = Board(self.db)
        initialize(board, fixture)
        self.assertEqual(process_next(board)["outcome"], "review")
        target = "scope/extra-section"
        for label, value, revision, version in (("mismatch",4,1,1),("old-board",5,1,2)):
            approval = event(label, "authorization", target,
                             {"action":"scope","revision":revision,"hours":value,"proposal_version":1},
                             version=version)
            board.submit("owner", approval)
            self.assertEqual(process_next(board)["outcome"], "approval_declined")
            self.assertNotIn("extra-section", board.status()["plan"]["tasks"])
            self.assertEqual(board.status()["reviews"], {target:"open"})
        approval = event("matching", "authorization", target,
                         {"action":"scope","revision":3,"hours":5,"proposal_version":1}, version=3)
        board.submit("owner", approval)
        actual = process_next(board)
        self.assertEqual(actual["outcome"], "approved")
        self.assertEqual(actual["readback"], "current")
        self.assertEqual(board.status()["plan"]["tasks"]["extra-section"]["hours"], 5)
        self.assertEqual(board.status()["reviews"], {target:"resolved"})

    def test_41_authorization_does_not_override_deadlines(self):
        fixture, _ = configure(CATALOG["supplier-delay"], {"arrival":5, "late-capacity":10})
        board = Board(self.db)
        initialize(board, fixture)
        self.assertEqual(process_next(board)["outcome"], "review")
        before = board.status()
        payload = event("invalid-extension", "authorization", "dependency/api",
                        {"action":"assignment","revision":1,"task":"integration","team":"Web","slot":6})
        board.submit("owner", payload)
        self.assertEqual(process_next(board)["outcome"], "approval_declined")
        self.assertEqual(board.status()["plan_hash"], before["plan_hash"])
        self.assertEqual(board.status()["reviews"], before["reviews"])
        decision = [row["body"] for row in board.audit() if row["action"] == "decided"][-1]
        self.assertIn("deadline", decision["reason"])


    def test_42_private_plan_import_and_owner_approval_use_the_same_live_feed(self):
        private = self.location / "operational-plan.json"
        input_plan = deepcopy(CATALOG["scope-request"]["plan"])
        input_plan["commitments"]["Order-814"] = input_plan["commitments"].pop("Website")
        private.write_text(json.dumps(input_plan))
        self.assertEqual(self.control("init-plan", str(private))["status"], "initialized")
        board = Board(self.db)
        inbox = self.location / "private-drop"
        process = self.worker("--continuous", "--inbox", str(inbox))
        self.await_trace(board, "inbox_watching")
        scope = json.loads((ROOT / "examples/scope-request.json").read_text())
        publish(inbox / "requests", "scope.json", scope)
        self.await_trace(board, "readback")
        self.assertEqual(board.status()["reviews"], {"scope/extra-section":"open"})
        approval = json.loads((ROOT / "examples/scope-authorization.json").read_text())
        publish(inbox / "owner", "decision.json", approval)
        deadline = time.monotonic() + 3
        receipt = None
        while time.monotonic() < deadline:
            receipt = board.verify("owner/scope-authorization-1")
            if receipt:
                break
            time.sleep(.01)
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["outcome"], "approved")
        self.assertEqual(receipt["readback"], "current")
        state = board.status()
        self.assertEqual(state["plan"]["tasks"]["extra-section"]["hours"], 5)
        self.assertEqual(state["plan"]["commitments"], input_plan["commitments"])
        self.control("stop")
        process.communicate(timeout=3)

    def test_43_invalid_private_plan_is_rejected_before_creating_board(self):
        malformed = deepcopy(CATALOG["supplier-delay"]["plan"])
        malformed["tasks"]["integration"]["depends"] = ["unknown-prerequisite"]
        path = self.location / "bad-plan.json"
        path.write_text(json.dumps(malformed))
        result = subprocess.run(self.cmd("init-plan", str(path)), cwd=ROOT,
                                capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Invalid prerequisite", result.stderr)
        self.assertFalse(self.db.exists())


    def test_44_stop_blocks_an_owner_authorization_waiting_for_commit(self):
        fixture, _ = configure(CATALOG["scope-request"], {"requested":5})
        board = Board(self.db)
        initialize(board, fixture)
        self.assertEqual(process_next(board)["outcome"], "review")
        prior = board.status()
        authorization = json.loads((ROOT / "examples/scope-authorization.json").read_text())
        job = board.submit("owner", authorization)["job"]
        worker = self.worker("--prewrite", "8")
        self.await_trace(board, "write_pending", job=job)
        stopped = self.control("stop")
        stdout, errors = worker.communicate(timeout=3)
        self.assertEqual(worker.returncode, 0, errors)
        self.assertEqual(json.loads(stdout)["status"], "cancelled")
        self.assertEqual(stopped["cancelled"], [job])
        self.assertIsNone(board.verify(job))
        after = board.status()
        self.assertEqual(after["plan_hash"], prior["plan_hash"])
        self.assertEqual(after["revision"], prior["revision"])
        self.assertEqual(after["reviews"], prior["reviews"])


    def test_45_conflicting_scope_cannot_be_released_with_an_older_claim(self):
        fixture, _ = configure(CATALOG["scope-request"], {"requested":5})
        board = Board(self.db)
        initialize(board, fixture)
        self.assertEqual(process_next(board)["outcome"], "review")
        target = "extra-section"
        board.submit("requests", event("conflicting-hours", "scope", target, 6))
        self.assertEqual(process_next(board)["outcome"], "review")

        scope_topic = "scope/" + target
        prior = board.status()
        owner = event("owner-old-claim", "authorization", scope_topic,
                      {"action":"scope","revision":prior["revision"],"hours":5,"proposal_version":1})
        board.submit("owner", owner)
        self.assertEqual(process_next(board)["outcome"], "approval_declined")
        self.assertEqual(board.status()["plan_hash"], prior["plan_hash"])
        self.assertEqual(board.status()["reviews"], {scope_topic:"open"})

        board.submit("requests", event("clarified-hours", "scope", target, 5, version=2))
        self.assertEqual(process_next(board)["outcome"], "review")
        fresh = event("owner-confirmed", "authorization", scope_topic,
                      {"action":"scope","revision":4,"hours":5,"proposal_version":2}, version=2)
        board.submit("owner", fresh)
        self.assertEqual(process_next(board)["outcome"], "approved")
        self.assertEqual(board.status()["plan"]["tasks"][target]["hours"], 5)


    def test_46_verified_scope_review_from_older_board_can_be_authorized(self):
        fixture, _ = configure(CATALOG["scope-request"], {"requested":5})
        board = Board(self.db)
        initialize(board, fixture)
        self.assertEqual(process_next(board)["outcome"], "review")
        topic = "scope/extra-section"
        review = board.snapshot(topic)["review"]
        legacy = json.loads(review["evidence"])
        del legacy["scope_proposal"]
        with board.writing() as db:
            db.execute("UPDATE reviews SET evidence=? WHERE topic=?", (json.dumps(legacy), topic))
        owner = event("confirm-older-review", "authorization", topic,
                      {"action":"scope","revision":1,"hours":5,"proposal_version":1})
        board.submit("owner", owner)
        self.assertEqual(process_next(board)["outcome"], "approved")
        self.assertEqual(board.status()["plan"]["tasks"]["extra-section"]["hours"], 5)


if __name__ == "__main__":
    unittest.main()
