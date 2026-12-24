"""Trusted-operator-only Roblox place uploader; never an agent-protocol tool.

Run ``python -m elsewhere.place_publish --help``. Default behavior is LOCAL ONLY.
Review an isolated build workspace before live use; this CLI is not a sandbox or
an authorization boundary against code running as the operator. Keep credentials
outside model/agent workspaces. No environment/argv API-key values are accepted.

Protocol source (retrieved 2026-12-24, last_updated 2026-12-18):
https://create.roblox.com/docs/cloud/guides/usage-place-publishing.md
PATCH assets/v1/assets/{placeId}, then GET assets/v1/operations/{operationId}.
User-owned keys need universe:publish for publishing, universe-places:write for
save-only. EditableImage, EditableMesh, PartOperation, SurfaceAppearance and
BaseWrap changes require Studio according to the guide.

Limits below are local safety limits, not Roblox service limits. Socket timeouts
and a polling deadline are enforced; OS DNS resolution is not a hard wall-clock
bounded operation. Windows requires an owner-only key DACL (validated via ctypes)
and rejects reparse points; unlike POSIX dir_fd traversal, Windows path-component
checks are not atomic against hostile concurrent directory replacement. Operate
only in a trusted local filesystem. Windows live behavior needs platform testing.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable


HOST = "apis.roblox.com"
MAX_PLACE_BYTES = 16 * 1024 * 1024
MAX_KEY_BYTES = 4096
MAX_RESPONSE_BYTES = 64 * 1024
MAX_TIMEOUT = 30.0
MAX_POLL_SECONDS = 300.0
MAX_POLLS = 60
_ID = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
_OPERATION = re.compile(r"operations/[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_REQUEST_PATH = re.compile(r"/assets/v1/(?:assets/[1-9][0-9]{0,19}|operations/[A-Za-z0-9_-]{1,128})\Z")
UNCERTAIN = "Outcome uncertain; inspect Roblox before any manual retry. No upload was retried."


class PublishError(Exception):
    """Only fixed, locally authored messages may enter this exception."""


@dataclass(frozen=True)
class Options:
    file: Path
    place_id: str
    published: bool
    live: bool = False
    confirm_place_id: str | None = None
    key_file: Path | None = None
    timeout: float = 15.0
    poll_seconds: float = 120.0
    poll_interval: float = 2.0
    max_polls: int = 30


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _validate(options: Options) -> None:
    if not _valid_id(options.place_id):
        raise PublishError("Place ID must be an exact positive decimal ID (no URL or leading zero).")
    if type(options.published) is not bool or type(options.live) is not bool:
        raise PublishError("An explicit publish or save-unpublished mode is required.")
    for value, lower, upper in (
        (options.timeout, 0.1, MAX_TIMEOUT),
        (options.poll_seconds, 0.1, MAX_POLL_SECONDS),
        (options.poll_interval, 0.1, 30.0),
    ):
        if type(value) not in (int, float) or not math.isfinite(value) or not lower <= value <= upper:
            raise PublishError("Network or polling limits are outside the allowed finite bounds.")
    if type(options.max_polls) is not int or not 1 <= options.max_polls <= MAX_POLLS:
        raise PublishError("Poll count is outside the allowed bounds.")
    if options.live:
        if options.confirm_place_id != options.place_id or not options.key_file:
            raise PublishError("Live use requires a private key file and an exact --confirm-place-id match.")
    elif options.key_file is not None or options.confirm_place_id is not None:
        raise PublishError("Dry-run does not accept credentials or live target confirmation.")


def _check_path(path: Path) -> None:
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise PublishError("Symlinks and Windows reparse points are not allowed in file paths.")


def _windows_private(fd: int) -> bool:
    """Fail closed: current-user ownership and only owner allow ACEs, no NULL DACL.

    This deliberately rejects broader ACLs, even Administrators/SYSTEM grants.
    Uses the opened handle, not a second lookup of the filename.
    """
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt

    adv = c.WinDLL("advapi32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    ptr = c.c_void_p
    adv.GetSecurityInfo.argtypes = [w.HANDLE, c.c_int, w.DWORD] + [c.POINTER(ptr)] * 5
    adv.GetSecurityInfo.restype = w.DWORD
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    adv.OpenProcessToken.restype = w.BOOL
    adv.GetTokenInformation.argtypes = [w.HANDLE, c.c_int, ptr, w.DWORD, c.POINTER(w.DWORD)]
    adv.GetTokenInformation.restype = w.BOOL
    adv.EqualSid.argtypes = [ptr, ptr]
    adv.EqualSid.restype = w.BOOL
    adv.GetAce.argtypes = [ptr, w.DWORD, c.POINTER(ptr)]
    adv.GetAce.restype = w.BOOL
    adv.IsValidAcl.argtypes = [ptr]
    adv.IsValidAcl.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.LocalFree.argtypes = [ptr]
    kernel.LocalFree.restype = ptr
    owner, dacl, descriptor = ptr(), ptr(), ptr()
    token = w.HANDLE()
    try:
        if adv.GetSecurityInfo(msvcrt.get_osfhandle(fd), 1, 5, c.byref(owner), None,
                               c.byref(dacl), None, c.byref(descriptor)):
            return False
        if not owner or not dacl or not adv.IsValidAcl(dacl):
            return False
        if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 8, c.byref(token)):
            return False
        needed = w.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, c.byref(needed))
        if not 0 < needed.value <= 65536:
            return False
        buffer = c.create_string_buffer(needed.value)
        if not adv.GetTokenInformation(token, 1, buffer, len(buffer), c.byref(needed)):
            return False
        user_sid = c.cast(buffer, c.POINTER(ptr))[0]
        if not adv.EqualSid(owner, user_sid):
            return False
        # ACL header: revision byte, reserved byte, size WORD, ACE count WORD.
        count = c.c_ushort.from_address(dacl.value + 4).value
        for index in range(count):
            ace = ptr()
            if not adv.GetAce(dacl, index, c.byref(ace)):
                return False
            kind = c.c_ubyte.from_address(ace.value).value
            if kind == 1:  # Standard deny ACE cannot grant access.
                continue
            if kind != 0 or not adv.EqualSid(ptr(ace.value + 8), owner):
                return False
        return True
    finally:
        if token:
            kernel.CloseHandle(token)
        if descriptor:
            kernel.LocalFree(descriptor)


def _read_file(path: Path, limit: int, *, private: bool = False) -> bytes:
    """Bounded snapshot, regular files only, no symlink components.

    POSIX opens each directory relative to an already opened directory descriptor
    with O_NOFOLLOW, preventing symlink swap races including parent components.
    """
    fd = directory = None
    try:
        path = Path(path)
        if ".." in path.parts:
            raise PublishError("Parent traversal is not allowed in file paths.")
        path = path.absolute()
        _check_path(path)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise PublishError("Input must be a regular file, not a directory or special device.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        if os.name == "posix":
            directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
            for part in path.parts[1:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(path.name, flags, dir_fd=directory)
        else:
            fd = os.open(path, flags)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            raise PublishError("Input must be a nonempty regular file within the local size limit.")
        if private:
            if before.st_nlink != 1:
                raise PublishError("Key file must not have multiple hard links.")
            if os.name == "posix":
                secure = before.st_uid == os.getuid() and before.st_mode & 0o077 == 0
            elif os.name == "nt":
                secure = _windows_private(fd)
            else:
                secure = False
            if not secure:
                raise PublishError("Key file must be owner-only and owned by the current operator.")
        chunks = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(fd, min(remaining, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        after = os.fstat(fd)
        _check_path(path)
        current = path.lstat()
        def identity(info):
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if identity(before) != identity(after) or identity(after) != identity(current) or len(data) != before.st_size:
            raise PublishError("File changed during the bounded read; use a stable reviewed file.")
        return data
    except PublishError:
        raise
    except Exception:
        raise PublishError("Unable to safely read the local file; check type, permissions and path.") from None
    finally:
        if fd is not None:
            os.close(fd)
        if directory is not None:
            os.close(directory)


def _read_key(path: Path) -> str:
    data = _read_file(path, MAX_KEY_BYTES, private=True)
    # Permit one conventional terminal newline, never embedded header whitespace.
    data = data.removesuffix(b"\r\n") if data.endswith(b"\r\n") else data.removesuffix(b"\n")
    if not data or any(byte < 33 or byte > 126 for byte in data):
        raise PublishError("Key file must contain one nonempty printable ASCII token.")
    return data.decode("ascii")


def _multipart(place_id: str, published: bool, suffix: str, data: bytes) -> tuple[bytes, str]:
    boundary = "elsewhere-" + secrets.token_hex(24)
    # A random boundary collision is rejected rather than ambiguously encoded.
    if boundary.encode("ascii") in data:
        raise PublishError("Multipart boundary collision; no request was sent.")
    request = json.dumps({"assetId": int(place_id), "assetType": "Place", "published": published})
    media = "application/xml" if suffix == ".rbxlx" else "application/octet-stream"
    prefix = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"request\"\r\n"
        f"Content-Type: application/json\r\n\r\n{request}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"fileContent\"; filename=\"place{suffix}\"\r\n"
        f"Content-Type: {media}\r\n\r\n"
    ).encode("ascii")
    return prefix + data + f"\r\n--{boundary}--\r\n".encode("ascii"), f"multipart/form-data; boundary={boundary}"


def _https_request(method: str, path: str, headers: dict[str, str], body: bytes | None,
                   timeout: float) -> tuple[int, bytes]:
    """One request, fixed TLS host, no proxies, redirects, logging or retries."""
    if not _REQUEST_PATH.fullmatch(path) or method not in ("PATCH", "GET"):
        raise PublishError("Unsafe request path or method rejected.")
    connection = watchdog = response = None
    try:
        # No configurable host/context, and default certificate + hostname validation.
        connection = http.client.HTTPSConnection(HOST, timeout=timeout, context=ssl.create_default_context())
        deadline = time.monotonic() + timeout
        connection.connect()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        wire = connection.sock
        wire.settimeout(remaining)

        def expire():
            # Also interrupt trickled headers/body; a socket inactivity timeout
            # alone would allow a peer to prolong a request by sending tiny chunks.
            try:
                wire.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        watchdog = threading.Timer(remaining, expire)
        watchdog.daemon = True
        watchdog.start()
        connection.request(method, path, body=body, headers=headers)
        if time.monotonic() >= deadline:
            raise TimeoutError
        wire.settimeout(max(0.001, deadline - time.monotonic()))
        response = connection.getresponse()
        # In particular, never follow a Location header or read an error body.
        if not 200 <= response.status < 300:
            return response.status, b""
        chunks = []
        size = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            # Keep the original socket even if HTTPResponse takes ownership.
            wire.settimeout(remaining)
            chunk = response.read1(min(8192, MAX_RESPONSE_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise PublishError("Roblox response exceeded the local size limit.")
            if response.isclosed():
                break
        if getattr(response, "length", None) not in (None, 0):
            raise PublishError("Roblox response was incomplete.")
        return response.status, b"".join(chunks)
    except PublishError:
        raise
    except Exception:
        raise PublishError("Network request failed; details suppressed to protect credentials.") from None
    finally:
        if watchdog is not None:
            watchdog.cancel()
            watchdog.join()
        if response is not None:
            response.close()
        if connection is not None:
            connection.close()


def _object(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise PublishError("Invalid or oversized Roblox response.")
    try:
        # Duplicate keys are ambiguous: do not let an attacker choose parser semantics.
        def pairs(items):
            result = {}
            for key, value in items:
                if key in result:
                    raise ValueError
                result[key] = value
            return result
        value = json.loads(raw, object_pairs_hook=pairs)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except Exception:
        raise PublishError("Malformed Roblox response; contents suppressed.") from None


def _request(transport, method, path, headers, body, timeout) -> dict:
    try:
        status, raw = transport(method, path, headers, body, timeout)
    except Exception:
        raise PublishError("Network request failed; details suppressed to protect credentials.") from None
    if type(status) is not int or not 200 <= status < 300:
        raise PublishError("Roblox returned a non-success HTTP status; redirects are forbidden.")
    return _object(raw)


def run(options: Options, *, transport: Callable | None = None,
        clock: Callable = time.monotonic, sleep: Callable = time.sleep) -> dict:
    """Operator entry point. Injectable transport is for synthetic offline tests only."""
    _validate(options)
    suffix = Path(options.file).suffix.lower()
    if suffix not in (".rbxl", ".rbxlx"):
        raise PublishError("Place input must have a .rbxl or .rbxlx extension.")
    data = _read_file(options.file, MAX_PLACE_BYTES)
    result = {
        "place_id": options.place_id,
        "action": "publish" if options.published else "save-unpublished",
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if not options.live:
        return {**result, "status": "local-dry-run", "network_used": False,
                "roblox_verified": False,
                "notice": "Local file checks only; no Roblox validation, upload or publication occurred."}
    body, content_type = _multipart(options.place_id, options.published, suffix, data)
    key = _read_key(options.key_file)
    headers = {"x-api-key": key, "Content-Type": content_type, "Accept": "application/json"}
    request = transport or _https_request
    # From here onward a failure can follow a successful server-side write. Never
    # repeat PATCH, even on 429/5xx, broken connection, invalid JSON or interruption.
    try:
        initial = _request(request, "PATCH", f"/assets/v1/assets/{options.place_id}",
                           headers, body, options.timeout)
        operation = initial.get("path")
        if not isinstance(operation, str) or not _OPERATION.fullmatch(operation):
            raise PublishError("Roblox returned an unsafe operation path.")
        deadline = clock() + options.poll_seconds
        for index in range(options.max_polls):
            if index:
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                sleep(min(options.poll_interval, remaining))
            remaining = deadline - clock()
            if remaining <= 0:
                break
            status = _request(request, "GET", f"/assets/v1/{operation}",
                              {"x-api-key": key, "Accept": "application/json"},
                              None, min(options.timeout, remaining))
            if clock() >= deadline:
                break
            if "path" in status and status["path"] != operation:
                raise PublishError("Roblox operation identity did not match the upload.")
            if "error" in status:
                raise PublishError("Roblox reported an operation error; details suppressed.")
            done = status.get("done")
            if type(done) is not bool:
                raise PublishError("Roblox operation response lacked a valid completion state.")
            if not done:
                continue
            asset = status.get("response")
            if (not isinstance(asset, dict)
                    or asset.get("path") != f"assets/{options.place_id}"
                    or asset.get("isPublished") is not options.published
                    or not _valid_id(asset.get("revisionId"))):
                raise PublishError("Completed operation did not confirm the exact target, mode and revision.")
            return {**result, "status": "completed", "network_used": True,
                    "roblox_verified": True, "revision_id": asset["revisionId"],
                    "published": options.published}
        raise PublishError("Operation polling reached its time or attempt limit.")
    except PublishError as exc:
        raise PublishError(f"{exc} {UNCERTAIN}") from None
    except (Exception, KeyboardInterrupt):
        raise PublishError(f"Live operation interrupted or failed. {UNCERTAIN}") from None
    finally:
        # Best effort reference cleanup, NOT a secure memory-erasure guarantee.
        headers.clear()
        key = None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes attacker-controlled arguments, including accidental
        # pasted credentials. Never echo argv, paths, response data or exception text.
        self.exit(2, "Invalid publisher arguments; use --help. Argument values suppressed.\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="python -m elsewhere.place_publish", allow_abbrev=False,
        description="Trusted operator only; isolate/review the workspace first. Default: no-network local dry-run.",
        epilog="Private key: owner-only file (POSIX 0600; Windows owner-only DACL). "
               "Never put API keys in argv, environment, model context or agent workspaces. "
               "No upload retries. Limits: 16 MiB file; 30s/request; 300s and 60 polls maximum. "
               "DNS may exceed the socket timeout. Dry-run does not verify Roblox place validity.",
    )
    parser.add_argument("file", type=Path)
    parser.add_argument("--place-id", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--publish", action="store_true", help="publish the uploaded version")
    mode.add_argument("--save-unpublished", action="store_true", help="save a version WITHOUT publishing it")
    live = parser.add_mutually_exclusive_group()
    live.add_argument("--live", action="store_true", help="explicitly authorize one real upload")
    live.add_argument("--dry-run", action="store_true", help="local only (the default)")
    parser.add_argument("--confirm-place-id", help="repeat the exact target ID; required for --live")
    parser.add_argument("--key-file", type=Path, help="private local API-key file; --live only")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--poll-seconds", type=float, default=120.0)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--max-polls", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        result = run(Options(file=args.file, place_id=args.place_id, published=args.publish,
                             live=args.live, confirm_place_id=args.confirm_place_id,
                             key_file=args.key_file, timeout=args.timeout, poll_seconds=args.poll_seconds,
                             poll_interval=args.poll_interval, max_polls=args.max_polls))
        print(json.dumps(result, sort_keys=True))
        return 0
    except PublishError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print("Publisher stopped; diagnostic details suppressed. Inspect Roblox if live use was requested.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
