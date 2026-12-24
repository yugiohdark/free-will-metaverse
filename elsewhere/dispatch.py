"""Cross-process dispatch fence for the supported Linux/macOS local-disk runtime.

No claim of an OS sandbox. This only orders provider calls against completed
privacy revocations. Lock files contain no data; callers must use a trusted directory.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import threading
import time

from .errors import Denied

_local = threading.local()


@contextmanager
def dispatch_guard(db_path: Path, agent_id: str, timeout: float = 120):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", agent_id):
        raise Denied("Invalid resident for dispatch")
    try:
        import fcntl
    except ImportError:
        raise Denied("Native dispatch fencing requires Linux/macOS with local file locks") from None
    directory = db_path.parent / (db_path.name + ".dispatch")
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / (agent_id + ".lock")
    key = str(path.resolve())
    held = getattr(_local, "held", set())
    if key in held:
        raise Denied("Provider operations cannot invoke operator privacy controls")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    acquired = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Denied(
                        "Dispatch still in flight; privacy state changed but drain not confirmed"
                    ) from None
                time.sleep(0.02)
        _local.held = held | {key}
        yield
    finally:
        if acquired:
            _local.held = held
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
