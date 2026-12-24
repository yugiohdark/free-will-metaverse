"""Shared bounded IO mechanics; callers retain trust, evidence and retry policy.

No child logs or external exception text are turned into operator-facing errors.
Snapshot policy is explicit: publisher place files may have hardlinks, unlike
worker outputs, source inputs and credentials. Process cleanup belongs to callers:
worker adapters own a process group; YouTube encoders must stay inside that group.
"""
from __future__ import annotations

import os
from pathlib import Path
import selectors
import stat
import subprocess
import time


class FileError(ValueError):
    """Fixed internal reason; callers translate it into their own error contract."""


def open_directory(path: Path, *, dir_fd=None) -> int:
    """Walk every component without following links; never consume a caller's fd."""
    path = Path(path)
    if ".." in path.parts or (dir_fd is not None and path.is_absolute()):
        raise FileError("traversal")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if dir_fd is None:
        path = path.absolute()
    fd = os.open(path.anchor, flags) if dir_fd is None else os.dup(dir_fd)
    try:
        for part in (path.parts[1:] if dir_fd is None else path.parts):
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def check_path(path):
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise FileError("symlink")


def executable(path, *, owner=False, forbidden_mode=0):
    """Check an explicit executable without changing the caller's trust policy."""
    directory = open_directory(path.parent)
    try:
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o111
                or info.st_mode & forbidden_mode or (owner and info.st_uid not in {0, os.getuid()})):
            raise FileError("executable")
    finally:
        os.close(directory)
    return str(path)


def _identity(info):
    return tuple(getattr(info, field, None) for field in (
        "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink", "st_mode", "st_uid"))


def read_snapshot(path, limit, *, dir_fd=None, min_bytes=1, single_link=True,
                  owner=False, forbidden_mode=0, private_check=None, verify_path=False):
    """Read one bounded, stable regular-file snapshot through no-follow descriptors.

    Relative descriptor reads intentionally survive renames of the directory.
    verify_path additionally rejects pathname replacement (the publisher contract).
    Windows retains reparse checks; owner-only DACL validation is supplied by caller.
    """
    path = Path(path)
    if ".." in path.parts:
        raise FileError("traversal")
    if dir_fd is None:
        path = path.absolute()
    if verify_path or os.name != "posix":
        check_path(path)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise FileError("type")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    if os.name == "posix":
        directory = open_directory(path.parent, dir_fd=dir_fd)
        try:
            fd = os.open(path.name, flags, dir_fd=directory)
        finally:
            os.close(directory)
    else:
        fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise FileError("type")
        if single_link and before.st_nlink != 1:
            raise FileError("links")
        if not min_bytes <= before.st_size <= limit:
            raise FileError("size")
        if ((owner and before.st_uid != os.getuid()) or before.st_mode & forbidden_mode
                or (private_check is not None and not private_check(fd))):
            raise FileError("permissions")
        chunks, remaining = [], limit + 1
        while remaining:
            chunk = os.read(fd, min(remaining, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        after = os.fstat(fd)
        if len(data) != before.st_size or _identity(before) != _identity(after):
            raise FileError("changed")
        if verify_path:
            check_path(path)
            if _identity(after) != _identity(path.lstat()):
                raise FileError("changed")
        return data
    finally:
        os.close(fd)


def unique_object(pairs, error=ValueError):
    result = {}
    for key, value in pairs:
        if key in result:
            raise error()
        result[key] = value
    return result


def exchange(process, *, deadline, max_stdout, max_output, timeout_error, limit_error,
             payload=None, clock=time.monotonic):
    """Pump bounded pipes concurrently, then wait within the same absolute deadline.

    This neither spawns nor terminates processes. stderr is counted but discarded;
    a child ignoring stdin cannot prevent stdout/stderr draining or the deadline.
    """
    output, total, sent = bytearray(), 0, 0
    with selectors.DefaultSelector() as selector:
        for pipe, events in ((process.stdin if payload is not None else None, selectors.EVENT_WRITE),
                             (process.stdout, selectors.EVENT_READ), (process.stderr, selectors.EVENT_READ)):
            if pipe is not None:
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, events)
        while selector.get_map():
            remaining = deadline - clock()
            if remaining <= 0:
                raise timeout_error()
            for key, _ in selector.select(min(remaining, 0.1)):
                pipe = key.fileobj
                if pipe is process.stdin:
                    try:
                        sent += os.write(pipe.fileno(), payload[sent:sent + 4096])
                    except BrokenPipeError:
                        sent = len(payload)
                    if sent == len(payload):
                        selector.unregister(pipe)
                        pipe.close()
                else:
                    chunk = os.read(pipe.fileno(), 4096)
                    if not chunk:
                        selector.unregister(pipe)
                        continue
                    total += len(chunk)
                    if pipe is process.stdout:
                        output.extend(chunk)
                    if total > max_output or len(output) > max_stdout:
                        raise limit_error()
    try:
        process.wait(timeout=max(0.001, deadline - clock()))
    except subprocess.TimeoutExpired:
        raise timeout_error() from None
    return output
