"""Own a worker process and terminate it if an operator closes its epoch."""

import signal
import subprocess
import sys
import time

from relay.board import CLAIM_SECONDS

GRACE_SECONDS = 0.25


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
        while board.is_active(epoch):
            exit_code = child.poll()
            if exit_code is not None:
                if not exit_code or "running" not in board.status()["jobs"].values():
                    return exit_code
                deadline = time.monotonic() + CLAIM_SECONDS + GRACE_SECONDS
                while board.is_active(epoch) and not board.expired_claim(epoch, child.pid):
                    if time.monotonic() >= deadline:
                        return exit_code
                    time.sleep(0.03)
                if board.is_active(epoch):
                    board.trace("supervisor_worker_exit", None, {"returncode": exit_code, "epoch": epoch})
                    board.recover_expired(epoch, child.pid)
                    child = subprocess.Popen(command)
                continue
            expired = board.expired_claim(epoch, child.pid)
            if expired:
                reap(child)
                board.trace("supervisor_timeout", expired, {"worker_exit": "terminated", "epoch": epoch})
                board.recover_expired(epoch, child.pid)
                if board.is_active(epoch):
                    child = subprocess.Popen(command)
                continue
            time.sleep(0.02)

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
