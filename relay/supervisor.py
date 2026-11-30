"""Own a worker process and terminate it if an operator closes its epoch."""

import signal
import subprocess
import sys
import time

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
                return exit_code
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
