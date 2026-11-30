"""Loopback-only demo controls and a read-only view of the agent's evidence."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
from threading import Lock

from relay.board import Board
from relay.catalog import case_controls, cases, configure, initialize, with_queued_work
from relay.proof import export_proof

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/console.css": ("console.css", "text/css; charset=utf-8"),
    "/console.js": ("console.js", "text/javascript; charset=utf-8"),
}


class Console:
    def __init__(self, output):
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.cases = cases()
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

            fixture, applied = configure(self.cases[scenario], overrides)
            run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=self.output))
            board = Board(run_dir / "board.sqlite")
            drill = mode == "stop-test"
            initialize(board, with_queued_work(fixture) if drill else fixture, applied=applied)
            command = ["supervise", str(board.path), "--stall-write"] if drill else [
                "work", str(board.path), "--prewrite", "0.7", "--preread", "0.30"
            ]
            try:
                worker = subprocess.Popen(
                    [sys.executable, "-m", "relay", *command],
                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                board.stop()
                raise
            self.board, self.worker = board, worker
            self.scenario, self.mode = scenario, mode
            return {"scenario": scenario, "mode": mode}

    def state(self):
        with self.state_lock:
            if not self.board:
                return {"armed": True, "worker": "idle", "audit": []}
            status = self.board.status(include_audit=True)
            exit_code = self.worker.poll()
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
            return export_proof(self.board.status(include_audit=True))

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

        def reply(self, body, content_type="application/json", code=200):
            if content_type == "application/json":
                body = json.dumps(body, ensure_ascii=True).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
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
                if self.path in ASSETS:
                    name, content_type = ASSETS[self.path]
                    self.reply((ROOT / "relay" / "web" / name).read_bytes(), content_type)
                elif self.path == "/api/state":
                    self.reply(console.state())
                elif self.path == "/api/proof":
                    proof = console.proof()
                    self.reply(proof or {"error": "Finish a run before exporting evidence"},
                               code=200 if proof else 409)
                elif self.path == "/api/cases":
                    self.reply({key: {**{k: case[k] for k in ("label", "domain", "intro")},
                                      "controls": case_controls(case)}
                                for key, case in console.cases.items()})
                elif self.path == "/api/evidence":
                    file = ROOT / "tests" / "results.json"
                    self.reply(json.loads(file.read_text()) if file.exists() else {})
                else:
                    self.reply({"error": "Not found"}, code=404)
            except (OSError, sqlite3.Error):
                self.reply({"error": "Evidence is temporarily unavailable"}, code=503)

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
