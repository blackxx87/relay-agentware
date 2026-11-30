"""Loopback-only demo controls and a read-only view of the agent's evidence."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit
from zipfile import BadZipFile

from relay.board import Board
from relay.catalog import case_controls, configure, initialize, judge_cases, with_queued_work
from relay.impact import PATHS as IMPACT_PATHS, REPORT as IMPACT_REPORT
from relay.impact import calculate as calculate_impact, load_report as load_impact, model_controls
from relay.inbox import publish_batch
from relay.matrix_evidence import MATRIX, control_proof, public_summary, selected_pair
from relay.proof import export_proof
from relay.releases import archived_release
from relay.textile import CASE_ID as TEXTILE_CASE, textile_case, trace_source, verify_shift

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/console.css": ("console.css", "text/css; charset=utf-8"),
    "/console.js": ("console.js", "text/javascript; charset=utf-8"),
}
COMPARISON_DIR = ROOT / "evidence" / "version-comparison"
COMPARISON_PROOFS = COMPARISON_DIR / "results" / "four-extra-destinations"
EVIDENCE_DOWNLOADS = {
    "/evidence/comparison/baseline.json": COMPARISON_PROOFS / "baseline-1" / "proof.json",
    "/evidence/comparison/candidate.json": COMPARISON_PROOFS / "candidate-1" / "proof.json",
    "/evidence/comparison/method.md": COMPARISON_DIR / "README.md",
    "/evidence/comparison/runs.json": COMPARISON_DIR / "results" / "runs.json",
    "/evidence/business-impact.json": IMPACT_REPORT,
    "/evidence/josse-replay.json": ROOT / "evidence" / "josse-replay.json",
    "/evidence/josse-sample.json": ROOT / "evidence" / "josse-sample.json",
}


def publish_demo(board, inbox, observations):
    epoch = board.status()["epoch"]
    try:
        deadline = time.monotonic() + 5
        while board.is_active(epoch):
            if any(entry["action"] == "inbox_watching" for entry in board.audit()):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("watcher did not start")
            time.sleep(0.03)
        else:
            return
        time.sleep(0.65)
        if board.is_active(epoch):
            publish_batch(inbox, observations)
    except (OSError, sqlite3.Error):
        board.trace("demo_connector_failed", None, {"transport":"local JSON"})
        board.stop()


def console_cases():
    return {**judge_cases(), TEXTILE_CASE: textile_case()}


def case_catalog(cases):
    return {
        key: {**{name: case[name] for name in ("label", "domain", "intro")},
              "group": case.get("group", "Scenario catalog"),
              "data": case.get("data", "Recorded public GitHub release · Sandbox plan"
                               if key == "flask-release" else "Synthetic sandbox data"),
              "controls": case_controls(case)}
        for key, case in cases.items()
    }


def console_fixture(cases, scenario, overrides):
    fixture, applied = configure(cases[scenario], overrides)
    if scenario == "flask-release":
        _, event, provenance = archived_release()
        fixture["observations"] = [{"source": "supplier", "event": event}]
        fixture["provenance"] = provenance
    return fixture, applied


class Console:
    def __init__(self, output):
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.cases = console_cases()
        self.state_lock = Lock()
        self.board = None
        self.scenario = None
        self.mode = None
        self.worker = None

    def run(self, scenario, mode, overrides):
        with self.state_lock:
            if self.worker and self.worker.poll() is None:
                raise ValueError("A worker is already active")
            if self.board and not self.board.status()["armed"]:
                raise ValueError("Re-arm the agent before starting a new run")
            if not isinstance(scenario, str) or scenario not in self.cases:
                raise ValueError("Choose a listed scenario")
            if mode not in ("normal", "stop-test"):
                raise ValueError("Choose a supported run mode")

            fixture, applied = console_fixture(self.cases, scenario, overrides)
            run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=self.output))
            board = Board(run_dir / "board.sqlite")
            drill = mode == "stop-test"
            run_fixture = with_queued_work(fixture) if drill else fixture
            inbox = run_dir / "inbox"
            initialize(board, {**fixture, "observations":[]}, applied=applied)
            if scenario == "flask-release":
                board.trace("source_provenance", None, {**fixture["provenance"], "mode":"recorded public release"})
            elif scenario == TEXTILE_CASE:
                trace_source(board, fixture)
            if drill:
                command = ["supervise", str(board.path), "--stall-write", "--inbox", str(inbox)]
            else:
                command = ["work", str(board.path), "--inbox", str(inbox), "--continuous",
                           "--drain", str(len(run_fixture["observations"])), "--prewrite", "0.35"]
            try:
                worker = subprocess.Popen(
                    [sys.executable, "-m", "relay", *command],
                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                board.stop()
                raise
            Thread(target=publish_demo, args=(board, inbox, run_fixture["observations"]),
                   daemon=True).start()
            self.board, self.worker = board, worker
            self.scenario, self.mode = scenario, mode
            return {"scenario": scenario, "mode": mode}

    def completed_status(self, exit_code):
        status = self.board.status(include_audit=True)
        if (self.scenario == TEXTILE_CASE and self.mode == "normal" and exit_code == 0
                and "done" in status["jobs"].values()
                and not any(entry["action"] in {"textile_readback", "textile_readback_failed"}
                            for entry in status["audit"])):
            try:
                verify_shift(self.board, self.cases[TEXTILE_CASE])
            except ValueError as exc:
                self.board.trace("textile_readback_failed", None, {"reason": str(exc)})
            status = self.board.status(include_audit=True)
        return status

    def state(self):
        with self.state_lock:
            if not self.board:
                return {"armed": True, "worker": "idle", "audit": []}
            exit_code = self.worker.poll()
            status = self.completed_status(exit_code)
            lifecycle = "running" if exit_code is None else "finished" if exit_code == 0 else "error"
            return {
                "scenario": self.scenario, "mode": self.mode, "worker": lifecycle,
                "armed": status["armed"], "epoch": status["epoch"], "revision": status["revision"],
                "jobs": status["jobs"], "reviews": status["reviews"], "observed": status["observed"],
                "plan_hash": status["plan_hash"],
                "audit": status["audit"],
                "proof_head": export_proof(status)["head"] if exit_code == 0 else None,
            }

    def proof(self):
        with self.state_lock:
            if not self.board or self.worker.poll() != 0:
                return None
            return export_proof(self.completed_status(0))

    def control(self, action):
        with self.state_lock:
            if not self.board:
                raise ValueError("Start a scenario first")
            if action == "arm" and self.worker.poll() is None:
                raise ValueError("Wait for the cancelled worker to exit before re-arming")
            return self.board.stop() if action == "stop" else self.board.arm()

    def close(self):
        with self.state_lock:
            if self.worker and self.worker.poll() is None:
                try:
                    self.board.stop()
                    self.worker.wait(timeout=3)
                except (subprocess.TimeoutExpired, sqlite3.Error):
                    self.worker.terminate()
                    try:
                        self.worker.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.worker.kill()
                        self.worker.wait()


def handler(console, port):
    host = f"127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, body, content_type="application/json", code=200, *, download=None):
            if content_type == "application/json":
                body = json.dumps(body, ensure_ascii=True).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self'; "
                             "connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != host:
                self.reply({"error": "Use the printed local console address"}, code=403)
                return
            try:
                requested = urlsplit(self.path)
                path = requested.path
                if path in ASSETS:
                    name, content_type = ASSETS[path]
                    self.reply((ROOT / "relay" / "web" / name).read_bytes(), content_type)
                elif path in EVIDENCE_DOWNLOADS:
                    file = EVIDENCE_DOWNLOADS[path]
                    content_type = "application/json; charset=utf-8" if file.suffix == ".json" else "text/plain; charset=utf-8"
                    self.reply(file.read_bytes(), content_type, download=path.rsplit("/", 1)[-1])
                elif path == "/api/impact":
                    self.reply(model_controls(load_impact()))
                elif path == "/api/impact/proof":
                    values = parse_qs(requested.query)
                    case = values.get("case", [""])[0]
                    mode = values.get("mode", [""])[0]
                    scenarios = load_impact()["cases"]
                    if case not in scenarios or mode not in IMPACT_PATHS:
                        raise ValueError("Choose a listed case and workflow")
                    self.reply(scenarios[case][mode]["proof"], download=f"{case}-{mode}-impact.json")
                elif path == "/api/matrix":
                    self.reply(public_summary())
                elif path == "/api/matrix/row":
                    self.matrix_row(parse_qs(requested.query))
                elif path == "/api/matrix/control":
                    values = parse_qs(requested.query)
                    case = values.get("scenario", [""])[0]
                    label = values.get("proof", [""])[0]
                    self.reply(control_proof(case, label), download=f"{case}-{label}.json")
                elif path == "/evidence/catalog-comparison.zip":
                    self.reply(MATRIX.read_bytes(), "application/zip", download=MATRIX.name)
                elif path == "/api/state":
                    self.reply(console.state())
                elif path == "/api/proof":
                    proof = console.proof()
                    expected = parse_qs(requested.query).get("head")
                    if not proof:
                        self.reply({"error": "Finish a run before exporting evidence"}, code=409)
                    elif expected and expected != [proof["head"]]:
                        self.reply({"error": "The selected proof changed. Open the current run to download it."},
                                   code=409)
                    else:
                        self.reply(proof, download="relay-audit.json")
                elif path == "/api/cases":
                    self.reply(case_catalog(console.cases))
                elif path == "/api/evidence":
                    file = ROOT / "tests" / "results.json"
                    self.reply(json.loads(file.read_text()) if file.exists() else {})
                else:
                    self.reply({"error": "Not found"}, code=404)
            except ValueError as error:
                self.reply({"error": str(error)}, code=400)
            except (OSError, sqlite3.Error, BadZipFile):
                self.reply({"error": "Evidence is temporarily unavailable"}, code=503)

        def matrix_row(self, values):
            case = values.get("scenario", [""])[0]
            index = int(values.get("index", [""])[0])
            version = values.get("proof", [""])[0]
            row = selected_pair(case, index)
            if version in {"baseline", "candidate"}:
                self.reply(row["engines"][version]["proof"], download=f"{case}-{index}-{version}.json")
                return
            if version:
                raise ValueError("Choose baseline or candidate")
            row.pop("replay_proofs", None)
            for measurement in row["engines"].values():
                measurement["head"] = measurement.pop("proof")["head"]
            self.reply(row)

        def do_POST(self):
            origin = "http://" + host
            if (self.headers.get("Host") != host or self.headers.get("Origin") != origin
                    or self.headers.get("Content-Type") != "application/json"):
                self.reply({"error": "Control requires this local console"}, code=403)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 2 <= size <= 1024:
                    raise ValueError("Invalid request size")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Expected an object")
                if self.path == "/api/run":
                    self.reply(console.run(body.get("scenario"), body.get("mode"), body.get("inputs", {})))
                elif self.path == "/api/impact":
                    self.reply(calculate_impact(load_impact(), body))
                elif self.path in ("/api/stop", "/api/arm"):
                    self.reply(console.control(self.path.split("/")[-1]))
                else:
                    self.reply({"error": "Not found"}, code=404)
            except ValueError as error:
                self.reply({"error": str(error)}, code=400)
            except (OSError, sqlite3.Error):
                self.reply({"error": "Agent controls are temporarily unavailable"}, code=503)

    return Handler


def serve(port, output):
    if not 1024 <= port <= 65_535:
        raise ValueError("choose a port from 1024 to 65535")
    console = Console(output)
    with ThreadingHTTPServer(("127.0.0.1", port), handler(console, port)) as server:
        print(f"Relay judge console: http://127.0.0.1:{port}/", flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        finally:
            console.close()
