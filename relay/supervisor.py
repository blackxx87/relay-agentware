"""Own a worker process and terminate it if an operator closes its epoch."""

import signal
import subprocess
import sys
import time

from relay.board import CLAIM_SECONDS

GRACE_SECONDS = 0.25
RESTART_DELAY = 0.10
MAX_RESTARTS = 2
STABLE_SECONDS = 30


def reap(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def interrupt(_signal, _frame):
    raise KeyboardInterrupt


def supervise(board, *, stall=False, inbox=None):
    state = board.status()
    if not state["armed"]:
        return 0
    epoch = state["epoch"]
    command = [sys.executable, "-m", "relay", "work", str(board.path), "--epoch", str(epoch)]
    if stall:
        command.append("--stall-write")
    if inbox is not None:
        command.extend(["--inbox", str(inbox), "--continuous"])
    previous = signal.signal(signal.SIGTERM, interrupt)
    child = None
    try:
        child = subprocess.Popen(command)
        child_started = time.monotonic()
        restarts = 0
        exit_seen = None
        while board.is_active(epoch):
            exit_code = child.poll()
            expired = board.expired_claim(epoch, child.pid)
            if exit_code is None and not expired:
                time.sleep(0.02)
                continue
            if not board.is_active(epoch):
                break

            if exit_code is not None:
                owned = board.worker_claim(epoch, child.pid)
                if owned and not expired:
                    now = time.monotonic()
                    exit_seen = exit_seen if exit_seen is not None else now
                    if now - exit_seen >= CLAIM_SECONDS + GRACE_SECONDS:
                        board.trace("supervisor_claim_wait_exhausted", owned["job"], {"epoch": epoch})
                        return exit_code or 1
                    time.sleep(0.03)
                    continue
                if not owned and inbox is None:
                    return exit_code
                board.trace("supervisor_worker_exit", None, {"returncode": exit_code, "epoch": epoch})
            else:
                reap(child)
                board.trace("supervisor_timeout", expired, {"worker_exit": "terminated", "epoch": epoch})

            if expired:
                board.recover_expired(epoch, child.pid)
            if not board.is_active(epoch):
                break
            if time.monotonic() - child_started >= STABLE_SECONDS:
                restarts = 0
            if restarts >= MAX_RESTARTS:
                board.trace("supervisor_restart_exhausted", None,
                            {"epoch": epoch, "restarts": restarts, "returncode": child.returncode})
                return child.returncode or 1

            restarts += 1
            time.sleep(RESTART_DELAY)
            if not board.is_active(epoch):
                break
            child = subprocess.Popen(command)
            child_started = time.monotonic()
            exit_seen = None

        started = time.monotonic()
        try:
            child.wait(timeout=GRACE_SECONDS)
            outcome = "cooperative"
        except subprocess.TimeoutExpired:
            reap(child)
            outcome = "terminated"
        board.trace("supervisor_stopped", None, {
            "worker_exit": outcome, "epoch": epoch, "returncode": child.returncode,
            "elapsed_ms": round((time.monotonic() - started) * 1_000, 2),
        })
        return 0
    except KeyboardInterrupt:
        board.stop()
        raise
    finally:
        if child:
            reap(child)
        signal.signal(signal.SIGTERM, previous)
