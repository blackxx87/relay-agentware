"""Local connector transport shared by the judge demo and operational adapters."""

import json
import os
from pathlib import Path
import stat
import tempfile

from relay.board import digest
from relay.catalog import INPUT_LIMIT, parse_input
from relay.policy import SOURCES


def publish(directory, name, event):
    """Publish a complete JSON file with an atomic, same-directory rename."""
    directory.mkdir(exist_ok=True, parents=True)
    destination = directory / name
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.NamedTemporaryFile(dir=directory, prefix="pending-", suffix=".part",
                                     delete=False, mode="w", encoding="utf-8") as pending:
        try:
            json.dump(event, pending, allow_nan=False)
            pending.close()
            os.replace(pending.name, destination)
        finally:
            Path(pending.name).unlink(missing_ok=True)


def publish_batch(directory, observations):
    """Expose a complete first delivery to an already-watching inbox."""
    with tempfile.TemporaryDirectory(dir=directory.parent, prefix="delivery-") as staging:
        pending = Path(staging) / "inbox"
        for index, item in enumerate(observations, 1):
            publish(pending / item["source"], f"{index:04d}-update.json", item["event"])
        pending.rename(directory)


class FileInbox:
    def __init__(self, root):
        self.root = root
        if not root.parent.is_dir() or root.exists() and not root.is_dir():
            raise ValueError("Connector inbox needs an existing parent directory")
        self.seen = {}

    def scan(self, board, epoch):
        processed = 0
        for source in sorted(SOURCES):
            channel = self.root / source
            if channel.is_symlink() or not channel.is_dir():
                continue
            for path in sorted(channel.glob("*.json")):
                if not board.is_active(epoch):
                    return
                if path.name.startswith("."):
                    continue
                fingerprint = None
                try:
                    info = path.lstat()
                    fingerprint = info.st_ino, info.st_size, info.st_mtime_ns
                    if not stat.S_ISREG(info.st_mode) or self.seen.get(path) == fingerprint:
                        continue
                    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                    with os.fdopen(os.open(path, flags), "rb") as payload:
                        if not stat.S_ISREG(os.fstat(payload.fileno()).st_mode):
                            continue
                        event = parse_input(payload.read(INPUT_LIMIT + 1))
                except OSError:
                    continue
                except (ValueError, RecursionError) as error:
                    board.trace("inbox_read_rejected", None,
                                {"source":source, "file_digest":digest(path.name), "error":type(error).__name__})
                else:
                    board.submit(source, event, expected_epoch=epoch)
                if fingerprint is not None:
                    self.seen[path] = fingerprint
                processed += 1
                if processed == 16:
                    return
