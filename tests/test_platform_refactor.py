"""Local regression tests for shared mechanics, not platform delivery evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from elsewhere import harness_workers as workers
from elsewhere import harness_youtube as youtube
from elsewhere import place_build as build
from elsewhere import place_inspect as inspect
from elsewhere import place_publish as publish
from elsewhere import platform_io as io

PLACE = b'<roblox version="4"><Item class="Workspace"/></roblox>'


def test_file_policies_are_not_interchangeable(tmp_path):
    path = tmp_path / "place.rbxlx"
    path.write_bytes(PLACE)
    path.chmod(0o666)
    directory = build._open_directory(tmp_path)
    try:
        # Generic worker output is private by directory, not by file mode;
        # YouTube media independently rejects group/world-writable files.
        assert workers._read_output(directory, path.name) == PLACE
        assert build._read_source(directory, path.name) == PLACE
        with pytest.raises(youtube.Rejected) as rejected:
            youtube._read_file(path)
        assert rejected.value.code == "unsafe_file"
        path.chmod(0o600)
        os.link(path, tmp_path / "hardlink")
        assert publish._read_file(path, len(PLACE)) == PLACE
        assert inspect.inspect_place(path)["instances"] == 1
        with pytest.raises(publish.PublishError, match="hard links"):
            publish._read_file(path, len(PLACE), private=True)
        with pytest.raises(workers._Failure):
            workers._read_output(directory, path.name)
        with pytest.raises(build.BuildError):
            build._read_source(directory, path.name)
        with pytest.raises(youtube.Rejected):
            youtube._read_file(path)
    finally:
        os.close(directory)


def test_empty_sources_remain_valid_but_media_is_nonempty(tmp_path):
    path = tmp_path / "recording.mp4"
    path.touch(mode=0o600)
    directory = build._open_directory(tmp_path)
    try:
        assert build._read_source(directory, path.name) == b""
        with pytest.raises(workers._Failure):
            workers._read_output(directory, path.name)
        with pytest.raises(youtube.Rejected):
            youtube._read_file(path)
    finally:
        os.close(directory)


@pytest.mark.parametrize("change", ["grow", "shrink", "rewrite", "mode", "link"])
def test_snapshot_rejects_concurrent_changes(tmp_path, monkeypatch, change):
    path = tmp_path / "input"
    path.write_bytes(b"original")
    path.chmod(0o600)
    read = os.read
    changed = False

    def mutate(fd, count):
        nonlocal changed
        data = read(fd, count)
        if not changed:
            changed = True
            if change in {"grow", "shrink", "rewrite"}:
                path.write_bytes({"grow": b"longer-than-original", "shrink": b"x", "rewrite": b"modified"}[change])
            elif change == "mode":
                path.chmod(0o644)
            else:
                os.link(path, tmp_path / "other")
        return data

    monkeypatch.setattr(io.os, "read", mutate)
    with pytest.raises(io.FileError, match="changed"):
        io.read_snapshot(path, 100)


def test_relative_directory_descriptor_never_follows_replacement(tmp_path):
    folder = tmp_path / "root"
    folder.mkdir()
    (folder / "nested").mkdir()
    (folder / "nested" / "file").write_bytes(b"reviewed")
    descriptor = io.open_directory(folder)
    try:
        folder.rename(tmp_path / "retained")
        folder.symlink_to(tmp_path, target_is_directory=True)
        (tmp_path / "nested").mkdir()
        (tmp_path / "nested" / "file").write_bytes(b"unreviewed")
        assert io.read_snapshot("nested/file", 100, dir_fd=descriptor) == b"reviewed"
        for path in ("../nested/file", tmp_path / "nested/file"):
            with pytest.raises(io.FileError, match="traversal"):
                io.read_snapshot(path, 100, dir_fd=descriptor)
        os.fstat(descriptor)  # Reader does not consume its caller's directory fd.
    finally:
        os.close(descriptor)


def test_publisher_rejects_parent_replacement_after_read(tmp_path, monkeypatch):
    folder = tmp_path / "inputs"
    folder.mkdir()
    path = folder / "place.rbxlx"
    path.write_bytes(PLACE)
    read = os.read
    changed = False

    def replace_parent(fd, count):
        nonlocal changed
        data = read(fd, count)
        if not changed:
            changed = True
            folder.rename(tmp_path / "retained")
            folder.mkdir()
            path.write_bytes(PLACE)
        return data

    monkeypatch.setattr(io.os, "read", replace_parent)
    with pytest.raises(publish.PublishError, match="changed"):
        publish._read_file(path, 100)


def test_executable_policies_remain_distinct(tmp_path):
    path = tmp_path / "tool"
    path.write_bytes(b"not executed")
    path.chmod(0o777)
    # Explicit trusted Rojo has always allowed this mode. Adapters do not.
    assert io.executable(path) == str(path)
    with pytest.raises(workers._Failure) as failure:
        workers._command_check((str(path),), tmp_path / "workspace")
    assert failure.value.status == "blocked"
    with pytest.raises(youtube.Rejected) as rejected:
        youtube._executable(path)
    assert rejected.value.code == "unsafe_encoder"


def test_build_publishes_exact_validated_snapshot(tmp_path, monkeypatch):
    project = tmp_path / "default.project.json"
    project.write_text(json.dumps({"name": "Snapshot", "tree": {"$className": "DataModel"}}))
    binary = tmp_path / "rojo"
    binary.touch(mode=0o700)
    staging_artifacts = []

    def run(args, **kwargs):
        if args[1] == "--version":
            kwargs["stdout"].write(b"Rojo 7.4.4\n")
        else:
            artifact = Path(args[-1])
            artifact.write_bytes(PLACE)
            staging_artifacts.append(artifact)
        return subprocess.CompletedProcess(args, 0)

    parse = build.ET.fromstring

    def replace_after_validation(data):
        root = parse(data)
        staging_artifacts[-1].write_bytes(b"unvalidated replacement")
        return root

    monkeypatch.setattr(build.subprocess, "run", run)
    monkeypatch.setattr(build.ET, "fromstring", replace_after_validation)
    output = build.build_place(project, tmp_path / "result.rbxlx", rojo=binary)
    assert output.read_bytes() == PLACE


@pytest.mark.parametrize("body,code", [
    ("import time; time.sleep(30)", "adapter_timeout"),
    ("import os,time; os.close(0); os.close(1); os.close(2); time.sleep(30)", "adapter_timeout"),
    ("import os; os.write(2,b'PRIVATE'*20000)", "adapter_output_limit"),
    ("import os; os.close(0); print('{}')", None),
])
def test_adapter_pump_bounds_unread_stdin_and_closed_pipes(tmp_path, body, code):
    start = time.monotonic()
    command = (str(Path(sys.executable).resolve()), "-c", body)
    request = {"padding": "x" * 30000}
    if code:
        with pytest.raises(workers._Failure) as failure:
            workers._invoke_adapter(command, request, tmp_path, 0.3)
        assert failure.value.code == code
        assert "PRIVATE" not in str(failure.value)
    else:
        assert workers._invoke_adapter(command, request, tmp_path, 2) == {}
    assert time.monotonic() - start < 5


def test_decoder_timeout_remains_local_and_stops_child(tmp_path, monkeypatch):
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    monkeypatch.setattr(youtube, "_spawn", lambda *args, **kwargs: process)
    exchange = io.exchange

    def short_deadline(child, **kwargs):
        kwargs["deadline"] = time.monotonic() + 0.1
        return exchange(child, **kwargs)

    monkeypatch.setattr(io, "exchange", short_deadline)
    with pytest.raises(youtube.Rejected) as failure:
        youtube._validate_media("unused", tmp_path / "recording.mp4", 5)
    assert failure.value.code == "recording_decode_timeout"
    assert process.poll() is not None
    assert process.stdout is not None and process.stdout.closed
