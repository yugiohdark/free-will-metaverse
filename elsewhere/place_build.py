"""Operator-only, offline Rojo place builds (stdlib, POSIX; tested on Linux).

This is NOT an OS sandbox. Trust the explicitly supplied Rojo binary and review
all source before building or opening a place. No agent-v2/API/model tool is
registered here. Source scripts are embedded, not executed by this wrapper;
Roblox may execute them when the operator opens/runs the artifact.

Only explicit Lua/Luau files and a small JSON project subset are accepted. No
folders, nested projects, models, links, sidecar metadata or arbitrary assets
are imported. An isolated snapshot prevents Rojo's implicit directory discovery
from importing neighboring private files. This does not detect secrets written
inside deliberately included sources/properties, or restrict a malicious binary.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

ROJO_VERSION = "7.4.4"
MAX_FILE_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_TIMEOUT = 120.0
MAX_NODES = 512
_SCRIPT_NAME = re.compile(r"[A-Za-z0-9_-]+(?:\.(?:server|client))?\.(?:lua|luau)\Z")
_COMPONENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\Z")


class BuildError(ValueError):
    """A rejected input or failed local build; no child diagnostics are exposed."""


def _absolute_path(value: str | Path) -> Path:
    raw = os.fspath(value)
    if not raw or "\x00" in raw or "\\" in raw or ".." in Path(raw).parts:
        raise BuildError("Paths must not contain traversal, NUL or backslashes")
    return Path(os.path.abspath(raw))


def _open_directory(path: Path) -> int:
    """Walk from / with no-follow descriptors, including all ancestor components."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_source(root_fd: int, relative: str) -> bytes:
    parts = relative.split("/")
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        source_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source_fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise BuildError("Project inputs must be regular files, not links or special files")
            if info.st_size > MAX_FILE_BYTES:
                raise BuildError("Project input exceeds the size limit")
            data = source.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise BuildError("Project input exceeds the size limit")
            data.decode("utf-8")
            return data
    finally:
        os.close(fd)


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise BuildError("Duplicate JSON keys are not supported")
        result[key] = value
    return result


def _properties(value: object) -> None:
    """Deliberately exclude structured Content/asset/path and metadata forms."""
    if not isinstance(value, dict):
        raise BuildError("$properties must be an object")
    for key, item in value.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key):
            raise BuildError("Invalid property name")
        if isinstance(item, (str, bool)):
            continue
        if type(item) in (int, float) and math.isfinite(item):
            continue
        if isinstance(item, list) and len(item) == 3 and all(
            type(number) in (int, float) and math.isfinite(number) for number in item
        ):
            continue
        raise BuildError("Only scalar and three-number vector/color properties are supported")


def _snapshot(project: Path, staging: Path) -> Path:
    root_fd = _open_directory(project.parent)
    try:
        raw = _read_source(root_fd, project.name)
        manifest = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(manifest, dict) or set(manifest) != {"name", "tree"}:
            raise BuildError("Project must contain exactly name and tree; other settings are unsupported")
        if not isinstance(manifest["name"], str) or not re.fullmatch(
            r"[A-Za-z0-9 _-]{1,80}", manifest["name"]
        ):
            raise BuildError("Invalid project name")
        manifest = copy.deepcopy(manifest)
        files: dict[str, str] = {}
        total_bytes = len(raw)
        node_count = 0

        def visit(node: object, depth: int = 0) -> None:
            nonlocal node_count, total_bytes
            node_count += 1
            if depth > 32 or node_count > MAX_NODES:
                raise BuildError("Project tree exceeds the complexity limit")
            if not isinstance(node, dict):
                raise BuildError("Each tree node must be an object")
            for key, value in node.items():
                if key == "$className":
                    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", value):
                        raise BuildError("Invalid class name")
                elif key == "$properties":
                    _properties(value)
                elif key == "$path":
                    if not isinstance(value, str):
                        raise BuildError("$path must be an explicit relative script filename")
                    parts = value.split("/")
                    if any(not _COMPONENT.fullmatch(part) or part in (".", "..") for part in parts):
                        raise BuildError("$path must stay inside the project without traversal")
                    if not _SCRIPT_NAME.fullmatch(parts[-1]) or parts[-1].split(".")[0] == "init":
                        raise BuildError("Only explicit non-init Lua/Luau script files are supported")
                    if value not in files:
                        data = _read_source(root_fd, value)
                        total_bytes += len(data)
                        if total_bytes > MAX_SOURCE_BYTES:
                            raise BuildError("Project sources exceed the total size limit")
                        # Generated, flat filenames keep directory and sibling metadata out.
                        suffix = "".join(Path(parts[-1]).suffixes)
                        destination = f"source{len(files)}{suffix}"
                        (staging / destination).write_bytes(data)
                        (staging / destination).chmod(0o600)
                        files[value] = destination
                    node[key] = files[value]
                elif key.startswith("$"):
                    raise BuildError("Unsupported Rojo tree directive")
                else:
                    if not key or len(key) > 100 or any(ord(char) < 32 for char in key):
                        raise BuildError("Invalid instance name")
                    visit(value, depth + 1)

        visit(manifest["tree"])
        if manifest["tree"].get("$className") != "DataModel":
            raise BuildError("The root must explicitly be a DataModel")
        snapshot = staging / "default.project.json"
        snapshot.write_text(json.dumps(manifest, allow_nan=False), encoding="utf-8")
        snapshot.chmod(0o600)
        return snapshot
    finally:
        os.close(root_fd)


def _environment(staging: Path) -> dict[str, str]:
    home = staging / "home"
    home.mkdir(mode=0o700)
    # Allowlist from scratch: no inherited tokens, proxies, PATH, loader hooks,
    # cloud config, agent settings or real HOME. Rojo is invoked by absolute path.
    return {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        "XDG_CACHE_HOME": str(home),
        "XDG_DATA_HOME": str(home),
        "TMPDIR": str(staging),
        "LANG": "C",
        "LC_ALL": "C",
        "NO_COLOR": "1",
    }


def _invoke(args: list[str], staging: Path, env: dict[str, str], timeout: float, stdout) -> None:
    try:
        result = subprocess.run(
            args, cwd=staging, env=env, shell=False, stdin=subprocess.DEVNULL,
            stdout=stdout, stderr=subprocess.DEVNULL, timeout=timeout, check=False,
            close_fds=True,
        )
    except subprocess.TimeoutExpired:
        raise BuildError("Rojo timed out; no artifact was published") from None
    except OSError:
        raise BuildError("Could not execute the explicit Rojo binary") from None
    if result.returncode != 0:
        raise BuildError("Rojo failed; child output is suppressed to avoid leaking source data")


def build_place(
    project: str | Path, output: str | Path, *, rojo: str | Path, timeout: float = 60.0,
) -> Path:
    """Build a reviewed project using explicit Rojo 7.4.4; never overwrite output.

    The output's parent must already be a private, operator-owned directory
    (0700). Input/output ancestor symlinks and input hardlinks are rejected.
    Timeout is a shared deadline for version verification and build, at most
    120 seconds. No downloads, serving, publishing, paid APIs or network calls
    are requested. Network denial requires separate OS/container controls.
    """
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise BuildError("This builder requires POSIX no-follow filesystem operations (Linux tested)")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (
        math.isfinite(timeout) and 0 < timeout <= MAX_TIMEOUT
    ):
        raise BuildError("timeout must be finite and between 0 and 120 seconds")
    project = _absolute_path(project)
    output = _absolute_path(output)
    binary = _absolute_path(rojo)
    if not os.path.isabs(os.fspath(rojo)):
        raise BuildError("Rojo must be an explicit absolute executable path; PATH lookup is forbidden")
    if not project.name.endswith(".project.json") or output.suffix != ".rbxlx":
        raise BuildError("Expected a .project.json input and .rbxlx output")
    output_fd = None
    try:
        binary_fd = _open_directory(binary.parent)
        try:
            info = os.stat(binary.name, dir_fd=binary_fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o111:
                raise BuildError("Rojo must be a regular executable file, not a link")
        finally:
            os.close(binary_fd)
        output_fd = _open_directory(output.parent)
        info = os.fstat(output_fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise BuildError("Output parent must be operator-owned and private (mode 0700)")
        try:
            os.stat(output.name, dir_fd=output_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise BuildError("Refusing to overwrite an existing output")
        with tempfile.TemporaryDirectory(prefix=".place-build-", dir=output.parent) as temporary:
            staging = Path(temporary)
            snapshot = _snapshot(project, staging)
            env = _environment(staging)
            deadline = time.monotonic() + timeout
            with tempfile.TemporaryFile(dir=staging) as version_output:
                _invoke([str(binary), "--version"], staging, env, min(timeout, 10.0), version_output)
                version_output.seek(0)
                version = version_output.read(128).decode("utf-8").strip()
            if version != f"Rojo {ROJO_VERSION}":
                raise BuildError(f"Expected exactly Rojo {ROJO_VERSION}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BuildError("Rojo timed out; no artifact was published")
            artifact = staging / "place.rbxlx"
            _invoke(
                [str(binary), "build", str(snapshot), "--output", str(artifact)],
                staging, env, remaining, subprocess.DEVNULL,
            )
            # A successful child exit alone is not a successful build.
            info = artifact.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not (
                0 < info.st_size <= MAX_ARTIFACT_BYTES
            ):
                raise BuildError("Rojo did not produce a bounded regular place file")
            document = ET.parse(artifact).getroot()
            if document.tag != "roblox" or document.get("version") != "4" or document.find("Item") is None:
                raise BuildError("Rojo output is not a Roblox XML place")
            # Exclusive create is the final race-safe no-overwrite check.
            fd = os.open(output.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=output_fd)
            try:
                with os.fdopen(fd, "wb") as destination, artifact.open("rb") as source:
                    shutil.copyfileobj(source, destination)
                    destination.flush()
                    os.fsync(destination.fileno())
            except BaseException:
                os.unlink(output.name, dir_fd=output_fd)
                raise
        return output
    except BuildError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError, OverflowError, ET.ParseError):
        raise BuildError("Build rejected: unreadable, unsafe or invalid project, executable or output") from None
    finally:
        if output_fd is not None:
            os.close(output_fd)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid builder arguments; use --help. Argument values suppressed.\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("project", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rojo", required=True, type=Path, help=f"Absolute path to trusted Rojo {ROJO_VERSION}")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args(argv)
    try:
        artifact = build_place(args.project, args.output, rojo=args.rojo, timeout=args.timeout)
    except BuildError as exc:
        parser.exit(2, f"Place build failed: {exc}\n")
    print(artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
