"""Explicit offline fixtures; never use credentials, HTTP services, or live ingest."""
from __future__ import annotations

from dataclasses import replace
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from types import SimpleNamespace
import zlib

import pytest

from elsewhere import harness_youtube as youtube

# Deliberately fake, public TEST values, never usable credentials.
TEST_KEY = "test-only-key-00000000"
TEST_TOKEN = "test-only-access-token-00000000"
TEST_STREAM = "test-stream-id"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def png_fixture():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def container_fixture():
    # Structurally valid ONLY; intentionally not decodable media.
    def box(kind, data):
        return struct.pack(">I", len(data) + 8) + kind + data
    return box(b"ftyp", b"isom\x00\x00\x00\x00") + box(b"moov", b"fixture") + box(b"mdat", b"fixture")


def write_private(path, data):
    path.write_bytes(data)
    path.chmod(0o600)
    return path


@pytest.fixture(autouse=True)
def never_live(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("A test attempted a real external HTTP connection")
    monkeypatch.setattr(youtube.http.client, "HTTPSConnection", forbidden)
    original = youtube._spawn

    def local_only(command, directory, **kwargs):
        assert not any(str(arg).startswith(("rtmps:", "rtmp:", "http:", "https:")) for arg in command)
        return original(command, directory, **kwargs)
    monkeypatch.setattr(youtube, "_spawn", local_only)


@pytest.fixture
def bundle(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(mode=0o700)
    (workspace / "outputs").mkdir()
    blobs = {"place.rbxlx": b"<roblox version='4'/>", "preview.png": png_fixture(),
             "recording.mp4": container_fixture()}
    for name, data in blobs.items():
        write_private(workspace / name, data)

    def meta(name):
        return {"name": name, "sha256": digest(blobs[name]), "bytes": len(blobs[name])}

    request = {"protocol": "free-will-worker-v1", "stage": "stream", "run_id": "run-1",
               "project_id": "project-1", "version": 3,
               "artifact": {**meta("place.rbxlx"), "path": str(workspace / "place.rbxlx")},
               "output_directory": str(workspace / "outputs"),
               "prior_evidence": {"playtest": {
                   "artifact_sha256": digest(blobs["place.rbxlx"]), "backend": "roblox-client",
                   "engine_verified": True,
                   "checks": [{"name": "spawn", "passed": True}, {"name": "preview_privacy", "passed": True}],
                   "preview": meta("preview.png"), "recording": meta("recording.mp4")}}}
    fake_encoder = write_private(tmp_path / "operator-ffmpeg", b"test-only placeholder")
    fake_encoder.chmod(0o700)
    options = youtube.Options(enable_live=True, stream_id=TEST_STREAM,
                              stream_key_file=write_private(tmp_path / "key", TEST_KEY.encode()),
                              oauth_token_file=write_private(tmp_path / "token", TEST_TOKEN.encode()),
                              ffmpeg=fake_encoder, duration=5)
    return request, options, workspace


@pytest.fixture
def mocked_delivery(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(youtube, "time", SimpleNamespace(monotonic=lambda: clock.now,
                                                       sleep=lambda seconds: setattr(clock, "now", clock.now + seconds)))
    calls = {"api": [], "commands": [], "validated": [], "children": []}

    def validate(ffmpeg, path, duration):
        calls["validated"].append((path.read_bytes(), duration))

    def status(stream_id, token, key):
        calls["api"].append((stream_id, token, key))
        return "inactive" if len(calls["api"]) == 1 else "active"

    class Process:
        stdout = None
        returncode = None
        killed = False

        def poll(self):
            if clock.now >= 5 or self.killed:
                self.returncode = 0 if not self.killed else -9
            return self.returncode

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return self.poll()

    def spawn(command, directory, **kwargs):
        calls["commands"].append(command)
        calls["snapshot"] = Path(command[command.index("-i") + 1]).read_bytes()
        process = Process()
        calls["children"].append(process)
        return process

    monkeypatch.setattr(youtube, "_validate_media", validate)
    monkeypatch.setattr(youtube, "_youtube_status", status)
    monkeypatch.setattr(youtube, "_spawn", spawn)
    calls["clock"] = clock
    return calls


@pytest.mark.parametrize("change,code", [
    ({"enable_live": False}, "live_disabled"),
    ({"stream_id": None}, "youtube_unconfigured"),
    ({"stream_key_file": None}, "youtube_unconfigured"),
    ({"oauth_token_file": None}, "youtube_unconfigured"),
    ({"ffmpeg": None}, "youtube_unconfigured"),
    ({"stream_id": "https://other.invalid"}, "youtube_unconfigured"),
    ({"duration": 61}, "invalid_duration"),
    ({"duration": True}, "invalid_duration"),
    ({"duration": 0}, "invalid_duration"),
])
def test_independent_live_authority(bundle, mocked_delivery, change, code):
    request, options, _ = bundle
    assert youtube.run(request, replace(options, **change)) == {"status": "blocked", "code": code}
    assert not mocked_delivery["api"] and not mocked_delivery["commands"]


@pytest.mark.parametrize("mutation", [
    lambda r: r.update(destination="rtmps://attacker.invalid"),
    lambda r: r.update(stage="playtest"),
    lambda r: r.update(version=True),
    lambda r: r.update(prior_evidence={}),
    lambda r: r["prior_evidence"]["playtest"].update(engine_verified=False),
    lambda r: r["prior_evidence"]["playtest"].update(artifact_sha256="0" * 64),
    lambda r: r["prior_evidence"]["playtest"].update(backend="synthetic-engine"),
    lambda r: r["prior_evidence"]["playtest"].update(checks=[]),
    lambda r: r["prior_evidence"]["playtest"]["checks"][0].update(passed=1),
    lambda r: r["prior_evidence"]["playtest"]["checks"].append({"name": "spawn", "passed": True}),
    lambda r: r["prior_evidence"]["playtest"]["preview"].update(sha256="0" * 64),
    lambda r: r["prior_evidence"]["playtest"]["recording"].update(sha256="0" * 64),
    lambda r: r["artifact"].update(bytes=True),
    lambda r: r["artifact"].update(name="different.rbxlx"),
    lambda r: r.update(output_directory="/tmp/elsewhere"),
])
def test_invalid_request_never_reaches_network(bundle, mocked_delivery, mutation):
    request, options, _ = bundle
    mutation(request)
    assert youtube.run(request, options)["status"] == "blocked"
    assert not mocked_delivery["api"] and not mocked_delivery["commands"]


def test_success_is_exact_worker_protocol_and_copied_recording(bundle, mocked_delivery):
    request, options, workspace = bundle
    expected = (workspace / "recording.mp4").read_bytes()
    result = youtube.run(request, options)
    assert result == {"status": "succeeded", "artifact_sha256": request["artifact"]["sha256"],
                      "backend": "youtube-recording", "stream_id": TEST_STREAM,
                      "delivery_verified": True, "preview_reviewed": True, "duration_seconds": 5}
    command = mocked_delivery["commands"][0]
    source = Path(command[command.index("-i") + 1])
    assert source != workspace / "recording.mp4" and not source.exists()
    assert mocked_delivery["snapshot"] == expected
    assert mocked_delivery["validated"] == [(expected, 5)]
    assert command[-1] == youtube.YOUTUBE_INGEST + TEST_KEY
    assert command[command.index("-tls_verify") + 1] == "1"
    assert command[command.index("-protocol_whitelist") + 1] == "file"
    assert "-re" in command
    assert len(mocked_delivery["api"]) == 2
    assert TEST_KEY not in json.dumps(result) and TEST_TOKEN not in json.dumps(result)


def approval_for(request):
    evidence = request["prior_evidence"]["playtest"]
    return {"protocol": "free-will-preview-approval-v1", "approved": True,
            "artifact_sha256": request["artifact"]["sha256"],
            "preview_sha256": evidence["preview"]["sha256"],
            "recording_sha256": evidence["recording"]["sha256"]}


@pytest.mark.parametrize("kind", ["absent", "exact", "wrong_artifact", "wrong_preview", "wrong_recording",
                                  "extra", "numeric_approval", "public", "workspace"])
def test_privacy_check_or_exact_private_manifest(bundle, mocked_delivery, tmp_path, kind):
    request, options, workspace = bundle
    request["prior_evidence"]["playtest"]["checks"].pop()
    manifest = approval_for(request)
    if kind.startswith("wrong_"):
        manifest[kind.removeprefix("wrong_") + "_sha256"] = "0" * 64
    elif kind == "extra":
        manifest["destination"] = "other"
    elif kind == "numeric_approval":
        manifest["approved"] = 1
    if kind != "absent":
        path = (workspace if kind == "workspace" else tmp_path) / "approval.json"
        write_private(path, json.dumps(manifest).encode())
        if kind == "public":
            path.chmod(0o644)
        options = replace(options, approval_file=path)
    result = youtube.run(request, options)
    assert result["status"] == ("succeeded" if kind == "exact" else "blocked")
    if kind != "exact":
        assert not mocked_delivery["api"]


@pytest.mark.parametrize("name", ["preview.png", "recording.mp4", "place.rbxlx"])
@pytest.mark.parametrize("kind", ["symlink", "hardlink", "oversize", "group_writable", "changed"])
def test_unsafe_media_files_block(bundle, mocked_delivery, tmp_path, name, kind):
    request, options, workspace = bundle
    path = workspace / name
    if kind in {"symlink", "hardlink"}:
        target = tmp_path / "target"
        path.rename(target)
        if kind == "symlink":
            path.symlink_to(target)
        else:
            os.link(target, path)
    elif kind == "oversize":
        with path.open("wb") as handle:
            handle.truncate(youtube.MAX_FILE + 1)
    elif kind == "group_writable":
        path.chmod(0o620)
    else:
        path.write_bytes(path.read_bytes() + b"changed")
    assert youtube.run(request, options)["status"] == "blocked"
    assert not mocked_delivery["api"]


@pytest.mark.parametrize("attribute", ["stream_key_file", "oauth_token_file"])
@pytest.mark.parametrize("kind", ["symlink", "public", "oversize", "missing", "newline_injection", "wrong_owner"])
def test_credentials_must_be_owner_private(bundle, mocked_delivery, monkeypatch, attribute, kind):
    request, options, _ = bundle
    path = getattr(options, attribute)
    if kind == "symlink":
        target = path.with_suffix(".target")
        path.rename(target)
        path.symlink_to(target)
    elif kind == "public":
        path.chmod(0o640)
    elif kind == "oversize":
        path.write_bytes(b"x" * 4097)
    elif kind == "missing":
        path.unlink()
    elif kind == "newline_injection":
        path.write_bytes(b"token\r\nHeader: injected")
    elif kind == "wrong_owner":
        original = os.fstat

        def fstat(fd):
            info = original(fd)
            if info.st_ino == path.stat().st_ino:
                attrs = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
                attrs["st_uid"] = os.getuid() + 1
                return SimpleNamespace(**attrs)
            return info
        monkeypatch.setattr(youtube.os, "fstat", fstat)
    assert youtube.run(request, options)["status"] == "blocked"
    assert not mocked_delivery["api"]


def test_symlink_ancestor_rejected(bundle, mocked_delivery, tmp_path):
    request, options, workspace = bundle
    alias = tmp_path / "alias"
    alias.symlink_to(workspace, target_is_directory=True)
    request["artifact"]["path"] = str(alias / "place.rbxlx")
    request["output_directory"] = str(alias / "outputs")
    assert youtube.run(request, options)["status"] == "blocked"
    assert not mocked_delivery["api"]


@pytest.mark.parametrize("statuses,expect", [
    (["active"], "blocked"),
    (["ready", "inactive", "inactive", "inactive"], "uncertain"),
    (["inactive", "active"], "succeeded"),
])
def test_status_is_delivery_proof_not_encoder_exit(bundle, mocked_delivery, monkeypatch, statuses, expect):
    request, options, _ = bundle
    observed = iter(statuses)
    monkeypatch.setattr(youtube, "_youtube_status", lambda *args: next(observed))
    assert youtube.run(request, options)["status"] == expect
    if expect == "blocked":
        assert not mocked_delivery["commands"]


@pytest.mark.parametrize("after_dispatch", [False, True])
def test_api_error_is_not_retried_and_is_uncertain_after_dispatch(bundle, mocked_delivery, monkeypatch, after_dispatch):
    request, options, _ = bundle
    count = 0

    def status(*args):
        nonlocal count
        count += 1
        if after_dispatch and count == 1:
            return "ready"
        raise RuntimeError(TEST_KEY + TEST_TOKEN)
    monkeypatch.setattr(youtube, "_youtube_status", status)
    result = youtube.run(request, options)
    assert result == {"status": "uncertain" if after_dispatch else "blocked", "code": "adapter_rejected"}
    assert count == (2 if after_dispatch else 1)
    if after_dispatch:
        assert mocked_delivery["children"][0].killed


def test_active_response_after_encoder_exit_is_not_proof(bundle, mocked_delivery, monkeypatch):
    request, options, _ = bundle
    count = 0

    def status(*args):
        nonlocal count
        count += 1
        if count == 1:
            return "ready"
        mocked_delivery["clock"].now = 6
        return "active"
    monkeypatch.setattr(youtube, "_youtube_status", status)
    assert youtube.run(request, options)["status"] == "uncertain"


def test_failed_encoder_after_active_is_uncertain(bundle, mocked_delivery, monkeypatch):
    request, options, _ = bundle
    spawn = youtube._spawn

    def fail(*args, **kwargs):
        child = spawn(*args, **kwargs)
        poll = child.poll

        def failed_poll():
            if poll() is not None:
                child.returncode = 1
            return child.returncode
        child.poll = failed_poll
        return child
    monkeypatch.setattr(youtube, "_spawn", fail)
    assert youtube.run(request, options)["status"] == "uncertain"


def test_hung_encoder_is_killed_and_not_retried(bundle, mocked_delivery, monkeypatch):
    request, options, _ = bundle
    spawn = youtube._spawn

    def hang(*args, **kwargs):
        child = spawn(*args, **kwargs)
        child.poll = lambda: -9 if child.killed else None
        return child
    monkeypatch.setattr(youtube, "_spawn", hang)
    result = youtube.run(request, options)
    assert result == {"status": "uncertain", "code": "stream_timeout"}
    assert len(mocked_delivery["commands"]) == 1
    assert mocked_delivery["children"][0].killed
    assert mocked_delivery["clock"].now < 16


@pytest.fixture
def official_api_fixture():
    return {"items": [{"id": TEST_STREAM, "status": {"streamStatus": "active"},
                       "cdn": {"ingestionType": "rtmp", "ingestionInfo": {
                           "streamName": TEST_KEY,
                           "rtmpsIngestionAddress": "rtmps://a.rtmps.youtube.com/live2"}}}]}


def mock_http(monkeypatch, body, status=200):
    calls = []

    class Connection:
        closed = False

        def __init__(self, host, **kwargs):
            calls.append({"host": host, **kwargs, "connection": self})

        def request(self, method, target, headers):
            calls[0].update(method=method, target=target, headers=headers)

        def getresponse(self):
            response = io.BytesIO(body)
            response.status = status
            return response

        def close(self):
            self.closed = True
    monkeypatch.setattr(youtube.http.client, "HTTPSConnection", Connection)
    return calls


def test_official_status_endpoint_exact_id_key_and_tls(monkeypatch, official_api_fixture):
    calls = mock_http(monkeypatch, json.dumps(official_api_fixture).encode())
    assert youtube._youtube_status(TEST_STREAM, TEST_TOKEN, TEST_KEY) == "active"
    call = calls[0]
    assert call["host"] == "youtube.googleapis.com" and call["method"] == "GET"
    assert call["target"].startswith("/youtube/v3/liveStreams?")
    assert "id=test-stream-id" in call["target"]
    assert TEST_KEY not in call["target"] and TEST_TOKEN not in call["target"]
    assert call["headers"]["Authorization"] == "Bearer " + TEST_TOKEN
    assert call["context"].check_hostname
    assert call["connection"].closed and len(calls) == 1


@pytest.mark.parametrize("mutation", [
    lambda r: r.update(items=[]),
    lambda r: r["items"].append(copy.deepcopy(r["items"][0])),
    lambda r: r["items"][0].update(id="different-stream"),
    lambda r: r["items"][0]["cdn"]["ingestionInfo"].update(streamName="different-key"),
    lambda r: r["items"][0]["cdn"]["ingestionInfo"].update(rtmpsIngestionAddress="rtmps://other.invalid/live2"),
    lambda r: r["items"][0]["cdn"].update(ingestionType="hls"),
    lambda r: r["items"][0]["status"].update(streamStatus="error"),
])
def test_api_must_match_stream_key_fixed_server_and_status(monkeypatch, official_api_fixture, mutation):
    mutation(official_api_fixture)
    calls = mock_http(monkeypatch, json.dumps(official_api_fixture).encode())
    with pytest.raises(youtube.Rejected):
        youtube._youtube_status(TEST_STREAM, TEST_TOKEN, TEST_KEY)
    assert len(calls) == 1 and calls[0]["connection"].closed


@pytest.mark.parametrize("status,body", [(302, b"redirect"), (401, b"private error"), (500, b"server error"),
                                         (200, b"x" * (youtube.MAX_HTTP + 1)),
                                         (200, b'{"items":[],"items":[]}'), (200, b"not json")])
def test_http_errors_bounded_no_redirect_or_retry(monkeypatch, status, body):
    calls = mock_http(monkeypatch, body, status)
    with pytest.raises(youtube.Rejected):
        youtube._youtube_status(TEST_STREAM, TEST_TOKEN, TEST_KEY)
    assert len(calls) == 1 and calls[0]["connection"].closed


def cli(payload, args=()):
    return subprocess.run([sys.executable, "-m", "elsewhere.harness_youtube", *args], input=payload,
                          capture_output=True, timeout=10, check=False)


@pytest.mark.parametrize("payload", [b"{}{}", b'{"stage":"stream","stage":"stream"}', b"NaN",
                                    b"\xff", b"[" * 1000, b" " * (youtube.MAX_INPUT + 1)])
def test_cli_bounded_exact_json_silent_stderr(payload):
    result = cli(payload)
    parsed = json.loads(result.stdout)
    assert parsed["status"] == "blocked" and set(parsed) == {"status", "code"}
    assert result.returncode == 0 and result.stderr == b""


def test_cli_does_not_echo_unknown_secret_argument():
    result = cli(b"{}", ("--stream-key", TEST_KEY))
    assert json.loads(result.stdout) == {"status": "blocked", "code": "invalid_arguments"}
    assert result.returncode == 0 and result.stderr == b""
    assert TEST_KEY.encode() not in result.stdout


def test_cli_no_live_opt_in_is_blocked(bundle):
    request, _, _ = bundle
    result = cli(json.dumps(request).encode())
    assert json.loads(result.stdout) == {"status": "blocked", "code": "live_disabled"}
    assert result.stderr == b""


def test_stdin_requires_eof_within_deadline():
    process = subprocess.Popen([sys.executable, "-m", "elsewhere.harness_youtube"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        process.stdin.write(b"{")
        process.stdin.flush()
        process.wait(timeout=8)
        assert json.loads(process.stdout.read()) == {"status": "blocked", "code": "stdin_timeout"}
        assert process.stderr.read() == b""
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=2)
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()


def test_spawn_discards_logs_and_environment(monkeypatch, tmp_path):
    captured = {}

    def popen(command, **kwargs):
        captured.update(kwargs)
        return object()
    monkeypatch.setenv("FFREPORT", "file=/tmp/secret-log")
    monkeypatch.setenv("YOUTUBE_STREAM_KEY", TEST_KEY)
    monkeypatch.setattr(youtube.subprocess, "Popen", popen)
    youtube._spawn(["/operator/ffmpeg"], tmp_path)
    assert captured["shell"] is False and captured["close_fds"] is True
    assert captured["stdout"] == captured["stderr"] == subprocess.DEVNULL
    assert captured["stdin"] == subprocess.DEVNULL
    assert "FFREPORT" not in captured["env"] and "YOUTUBE_STREAM_KEY" not in captured["env"]
    assert not captured.get("start_new_session", False)


@pytest.fixture(scope="session")
def ffmpeg_binary(tmp_path_factory):
    binary = shutil.which("ffmpeg")
    if not binary:
        try:
            import imageio_ffmpeg
            binary = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            pytest.skip("No local FFmpeg installed; unit transport tests still run")
    # uv's wheel cache uses hardlinks. Provision a standalone operator binary,
    # exactly as production's no-hardlinks executable policy requires.
    target = tmp_path_factory.mktemp("youtube-operator-binary") / "ffmpeg"
    shutil.copyfile(binary, target)
    target.chmod(0o700)
    return target


@pytest.fixture(scope="session")
def real_mp4(tmp_path_factory, ffmpeg_binary):
    path = tmp_path_factory.mktemp("youtube-explicit-test-fixture") / "recording.mp4"
    # Labeled test pattern, NOT gameplay evidence. This is never sent to a network.
    result = subprocess.run([str(ffmpeg_binary), "-hide_banner", "-loglevel", "error", "-nostdin",
                             "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30",
                             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                             "-t", "5", "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
                             "-c:a", "aac", "-movflags", "+faststart", str(path)],
                            capture_output=True, timeout=20, check=False)
    assert result.returncode == 0, result.stderr.decode()
    return path


def test_actual_ffmpeg_decodes_record_file_locally(ffmpeg_binary, real_mp4):
    youtube.workers._validate_recording(real_mp4.read_bytes())
    youtube._validate_media(str(ffmpeg_binary), real_mp4, 5)


def test_actual_ffmpeg_rejects_container_only_stub(ffmpeg_binary, tmp_path):
    path = write_private(tmp_path / "recording.mp4", container_fixture())
    youtube.workers._validate_recording(path.read_bytes())
    with pytest.raises(youtube.Rejected) as caught:
        youtube._validate_media(str(ffmpeg_binary), path, 5)
    assert caught.value.code == "invalid_recording_media"


def test_actual_ffmpeg_rejects_too_short_media(ffmpeg_binary, real_mp4):
    with pytest.raises(youtube.Rejected) as caught:
        youtube._validate_media(str(ffmpeg_binary), real_mp4, 10)
    assert caught.value.code == "invalid_recording_media"


def test_actual_ffmpeg_stream_encoding_to_local_flv_only(ffmpeg_binary, real_mp4, tmp_path):
    # Exercise the actual stream codec/filter options with a LOCAL destination.
    # Never test a live RTMPS destination, even with the deliberately fake key.
    command = youtube._stream_command(str(ffmpeg_binary), real_mp4, 5, TEST_KEY)
    command[-1] = str(tmp_path / "fixture-output.flv")
    for flag in ("-tls_verify", "-rw_timeout"):
        index = command.index(flag)
        del command[index:index + 2]
    command.remove("-re")
    result = subprocess.run(command, capture_output=True, timeout=20, check=False)
    assert result.returncode == 0
    output = Path(command[-1]).read_bytes()
    assert output.startswith(b"FLV") and len(output) > 1000


def test_real_recording_and_mock_ingest_end_to_end(bundle, mocked_delivery, ffmpeg_binary, real_mp4):
    request, options, workspace = bundle
    data = real_mp4.read_bytes()
    write_private(workspace / "recording.mp4", data)
    request["prior_evidence"]["playtest"]["recording"].update(bytes=len(data), sha256=digest(data))
    # Keep this integration's network and encoder explicitly mocked; real media
    # decoding is covered independently above with the same recording fixture.
    result = youtube.run(request, replace(options, ffmpeg=ffmpeg_binary))
    assert result["status"] == "succeeded"
    assert mocked_delivery["snapshot"] == data


def test_real_adapter_decode_encode_with_local_transport_only(bundle, monkeypatch, ffmpeg_binary,
                                                            real_mp4, tmp_path):
    request, options, workspace = bundle
    data = real_mp4.read_bytes()
    write_private(workspace / "recording.mp4", data)
    request["prior_evidence"]["playtest"]["recording"].update(bytes=len(data), sha256=digest(data))
    local_spawn = youtube._spawn
    observed = []
    output = tmp_path / "explicit-offline-transport.flv"

    def spawn(command, directory, **kwargs):
        if command[-1] == youtube.YOUTUBE_INGEST + TEST_KEY:
            command = list(command)
            command[-1] = str(output)
            for flag in ("-tls_verify", "-rw_timeout"):
                index = command.index(flag)
                del command[index:index + 2]
        return local_spawn(command, directory, **kwargs)

    def status(stream_id, token, key):
        observed.append(stream_id)
        return "ready" if len(observed) == 1 else "active"

    monkeypatch.setattr(youtube, "_spawn", spawn)
    monkeypatch.setattr(youtube, "_youtube_status", status)
    result = youtube.run(request, replace(options, ffmpeg=ffmpeg_binary))
    assert result["status"] == "succeeded", result
    assert observed == [TEST_STREAM, TEST_STREAM]
    assert output.read_bytes().startswith(b"FLV")


def test_dispatch_launch_exception_is_uncertain_without_secret_output(bundle, mocked_delivery, monkeypatch):
    request, options, _ = bundle

    def fail(*args, **kwargs):
        raise OSError(TEST_KEY + TEST_TOKEN)

    monkeypatch.setattr(youtube, "_spawn", fail)
    assert youtube.run(request, options) == {"status": "uncertain", "code": "adapter_rejected"}


def test_failed_named_privacy_check_cannot_be_overridden(bundle, mocked_delivery, tmp_path):
    request, options, _ = bundle
    request["prior_evidence"]["playtest"]["checks"][-1]["passed"] = False
    approval = write_private(tmp_path / "approval.json", json.dumps(approval_for(request)).encode())
    assert youtube.run(request, replace(options, approval_file=approval))["status"] == "blocked"
    assert not mocked_delivery["api"]
