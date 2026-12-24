"""Bounded, operator-trusted YouTube adapter: replay reviewed recording, NOT Roblox rendering.

Invoke from the trusted worker with an absolute installed Python/entrypoint and
operator-fixed arguments (never construct these from generated source):
  python -m elsewhere.harness_youtube --enable-live --stream-id STREAM_ID \
    --stream-key-file /private/youtube.key --oauth-token-file /private/youtube.token \
    --ffmpeg /absolute/path/to/ffmpeg --duration 30
Optional --approval-file /private/approval.json substitutes only for the named
preview_privacy check; it does not substitute for validated engine evidence.
Approval exact JSON: {"protocol":"free-will-preview-approval-v1","approved":true,
"artifact_sha256":"...","preview_sha256":"...","recording_sha256":"..."}.

Stdin is the exact free-will-worker-v1 stream request, <=32768 bytes, EOF within
5 seconds. Authority comes from the trusted wrapper/operator, NOT a signature in
stdin. Do not expose this executable to untrusted request writers. Credentials
and approval must be regular owner-private files, not symlinks/hardlinks. Supply
a short-lived OAuth *access token*, preferably youtube.readonly scope; this
adapter never obtains/refreshes tokens or creates streams/broadcasts/accounts.
The existing stream must initially be ready/inactive and match the configured
key and fixed RTMPS server. Only GET liveStreams.list requests are made, with
bounded status observations; HTTP errors are never retried. No media retry,
upload, broadcast transition or audience/privacy change is performed.

The decoder checks the transmitted prefix locally before any network access.
Only the copied MP4 video (and its first audio track, if present) is transmitted,
never generated source or a desktop/live-client capture. Preview approval is an
operator/trusted-playtest attestation, not automatic visual privacy detection.
Success means matching YouTube ingest became active while this encoder ran and
the encoder finished successfully; it does NOT prove public broadcast/viewing,
frame identity at YouTube, or that every frame reached viewers. Use an exclusive
stream key: concurrent encoders can confound server status attribution.

FFmpeg's final destination necessarily contains the key in its process argv,
visible to privileged/local process inspection. Use a dedicated trusted account,
private /proc policy and service supervision. Neither adapter argv nor stdout/
stderr contains credential values. Child logs are discarded, not redacted after
collection; FFREPORT/proxy/credential environment variables are not inherited.
No sandbox is claimed: use a patched FFmpeg on a dedicated restricted service.

Official references verified during implementation:
https://developers.google.com/youtube/v3/live/docs/liveStreams/list
https://developers.google.com/youtube/v3/live/docs/liveStreams
https://support.google.com/youtube/answer/10364924?hl=en
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import selectors
import signal
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

from . import harness_workers as workers
from .place_build import _open_directory

YOUTUBE_INGEST = "rtmps://a.rtmps.youtube.com:443/live2/"
API_HOST = "youtube.googleapis.com"
MAX_INPUT = 32768
MAX_FILE = 16 * 1024 * 1024
MAX_HTTP = 32768
MAX_DURATION = 60
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


class Rejected(Exception):
    """Only fixed internal machine codes, never external exception details."""

    def __init__(self, code: str):
        self.code = code


@dataclass(frozen=True)
class Options:
    enable_live: bool = False
    stream_id: str | None = None
    stream_key_file: Path | None = None
    oauth_token_file: Path | None = None
    approval_file: Path | None = None
    ffmpeg: Path | None = None
    duration: int = 30


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected("invalid_json")
        result[key] = value
    return result


def _constant(_):
    raise Rejected("invalid_json")


def _json(data):
    try:
        return json.loads(data, object_pairs_hook=_unique, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise Rejected("invalid_json") from None


def _path(value):
    if not isinstance(value, (str, Path)):
        raise Rejected("invalid_path")
    raw = str(value)
    path = Path(raw)
    if (not path.is_absolute() or ".." in path.parts or "\\" in raw
            or any(ord(c) < 32 or ord(c) == 127 for c in raw) or len(raw) > 4096):
        raise Rejected("invalid_path")
    return path


def _read_file(path, limit=MAX_FILE, *, private=False):
    path = _path(path)
    directory = _open_directory(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as handle:
        before = os.fstat(handle.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != os.getuid()
                or before.st_mode & (0o077 if private else 0o022)
                or not 0 < before.st_size <= limit):
            raise Rejected("unsafe_file")
        data = handle.read(limit + 1)
        after = os.fstat(handle.fileno())
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink", "st_mode")
        if len(data) != before.st_size or any(getattr(before, f) != getattr(after, f) for f in fields):
            raise Rejected("changed_file")
    return data


def _secret(path, pattern):
    value = _read_file(path, 4096, private=True).decode("ascii").strip()
    if not re.fullmatch(pattern, value):
        raise Rejected("invalid_credential")
    return value


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _metadata(meta, name, data, *, artifact=False):
    expected = {"name", "sha256", "bytes"} | ({"path"} if artifact else set())
    if (not isinstance(meta, dict) or set(meta) != expected or meta["name"] != name
            or type(meta["bytes"]) is not int or meta["bytes"] != len(data)
            or not isinstance(meta["sha256"], str) or not _SHA.fullmatch(meta["sha256"])
            or meta["sha256"] != _sha(data)):
        raise Rejected("artifact_mismatch")


def _evidence(request, options):
    expected = {"protocol", "stage", "run_id", "project_id", "version", "artifact",
                "output_directory", "prior_evidence"}
    if (not isinstance(request, dict) or set(request) != expected
            or request["protocol"] != "free-will-worker-v1" or request["stage"] != "stream"
            or any(not isinstance(request[k], str) or not _ID.fullmatch(request[k])
                   for k in ("run_id", "project_id"))
            or type(request["version"]) is not int or not 1 <= request["version"] <= 2**63 - 1):
        raise Rejected("invalid_request")
    artifact = request["artifact"]
    if not isinstance(artifact, dict) or "path" not in artifact:
        raise Rejected("invalid_request")
    path = _path(artifact["path"])
    if path.name != "place.rbxlx" or _path(request["output_directory"]) != path.parent / "outputs":
        raise Rejected("invalid_path")
    # Check every ancestor, even the otherwise unused protocol output directory.
    os.close(_open_directory(path.parent / "outputs"))
    prior = request["prior_evidence"]
    if not isinstance(prior, dict) or set(prior) != {"playtest"}:
        raise Rejected("playtest_required")
    playtest = prior["playtest"]
    if (not isinstance(playtest, dict) or set(playtest) != {
            "artifact_sha256", "backend", "engine_verified", "checks", "preview", "recording"}
            or playtest["engine_verified"] is not True
            or playtest["artifact_sha256"] != artifact.get("sha256")
            or not isinstance(playtest["backend"], str) or not _ID.fullmatch(playtest["backend"])
            or any(word in playtest["backend"].lower()
                   for word in ("synthetic", "mock", "fake", "fixture", "simulat"))):
        raise Rejected("playtest_required")
    checks = playtest["checks"]
    if (not isinstance(checks, list) or not 1 <= len(checks) <= 64
            or any(not isinstance(c, dict) or set(c) != {"name", "passed"}
                   or not isinstance(c["name"], str) or not _ID.fullmatch(c["name"])
                   or c["passed"] is not True for c in checks)
            or len({c["name"] for c in checks}) != len(checks)):
        raise Rejected("playtest_required")
    data = _read_file(path)
    _metadata(artifact, "place.rbxlx", data, artifact=True)
    preview = _read_file(path.parent / "preview.png")
    recording = _read_file(path.parent / "recording.mp4")
    _metadata(playtest["preview"], "preview.png", preview)
    _metadata(playtest["recording"], "recording.mp4", recording)
    workers._validate_png(preview)
    workers._validate_recording(recording)
    if not any(c["name"] == "preview_privacy" for c in checks):
        if options.approval_file is None:
            raise Rejected("preview_approval_required")
        approval_path = _path(options.approval_file)
        if approval_path.is_relative_to(path.parent):
            raise Rejected("unsafe_approval")
        approval = _json(_read_file(approval_path, 4096, private=True))
        expected_approval = {
            "protocol": "free-will-preview-approval-v1", "approved": True,
            "artifact_sha256": _sha(data), "preview_sha256": _sha(preview),
            "recording_sha256": _sha(recording),
        }
        if approval != expected_approval or approval.get("approved") is not True:
            raise Rejected("preview_approval_required")
    return artifact["sha256"], recording


def _executable(path):
    path = _path(path)
    fd = _open_directory(path.parent)
    try:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in {0, os.getuid()}
                or info.st_nlink != 1 or info.st_mode & 0o022 or not info.st_mode & 0o111):
            raise Rejected("unsafe_encoder")
    finally:
        os.close(fd)
    return str(path)


def _spawn(command, directory, *, progress=False):
    # Keep the worker's process group: its killpg timeout must also kill FFmpeg.
    return subprocess.Popen(command, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if progress else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, shell=False, close_fds=True,
                            cwd=directory, env={"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": str(directory)})


def _stop(process):
    if process.poll() is None:
        process.kill()
    process.wait(timeout=2)
    if process.stdout is not None:
        process.stdout.close()


def _input_command(ffmpeg, recording, *, realtime=False):
    # No playlists, URLs, external MP4 data references, or arbitrary demuxers.
    return [ffmpeg, "-hide_banner", "-loglevel", "quiet", "-nostdin", "-nostats",
            "-max_alloc", "33554432", "-xerror", "-threads", "2",
            "-protocol_whitelist", "file", "-format_whitelist", "mov",
            "-codec_whitelist", "h264,aac,mpeg4", "-f", "mov",
            "-enable_drefs", "0", "-use_absolute_path", "0"] + (
                ["-re"] if realtime else []) + ["-i", str(recording)]


def _validate_media(ffmpeg, recording, duration):
    """Actually decode the exact bounded prefix locally; no delivery assertion."""
    command = _input_command(ffmpeg, recording) + [
        "-map", "0:v:0", "-map", "0:a:0?", "-t", str(duration),
        "-threads", "2", "-progress", "pipe:1", "-f", "null", "-"]
    process = _spawn(command, recording.parent, progress=True)
    output = bytearray()
    deadline = time.monotonic() + 15
    try:
        with selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdout.fileno(), False)
            selector.register(process.stdout, selectors.EVENT_READ)
            while selector.get_map():
                if time.monotonic() >= deadline:
                    raise Rejected("recording_decode_timeout")
                for event, _ in selector.select(0.1):
                    chunk = os.read(event.fd, 4096)
                    if not chunk:
                        selector.unregister(event.fileobj)
                        continue
                    output.extend(chunk)
                    if len(output) > MAX_HTTP:
                        raise Rejected("recording_decode_limit")
        process.wait(timeout=max(0.01, deadline - time.monotonic()))
        timestamps = re.findall(rb"(?m)^out_time_us=([0-9]+)$", output)
        frames = re.findall(rb"(?m)^frame=([0-9]+)$", output)
        if (process.returncode != 0 or not timestamps or not frames or int(frames[-1]) < 1
                or int(timestamps[-1]) / 1_000_000 < duration - 0.1):
            raise Rejected("invalid_recording_media")
    finally:
        _stop(process)


def _youtube_status(stream_id, token, key):
    """One official read, no redirects/proxies/retries; never expose API bodies."""
    query = urlencode({"part": "id,status,cdn", "id": stream_id,
                       "fields": "items(id,status(streamStatus),cdn(ingestionType,"
                                 "ingestionInfo(streamName,rtmpsIngestionAddress)))"})
    connection = http.client.HTTPSConnection(API_HOST, timeout=3, context=ssl.create_default_context())
    try:
        connection.request("GET", "/youtube/v3/liveStreams?" + query,
                           headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise Rejected("youtube_status_unavailable")
        payload = bytearray()
        deadline = time.monotonic() + 3
        while True:
            if time.monotonic() >= deadline:
                raise Rejected("youtube_status_unavailable")
            chunk = response.read1(min(4096, MAX_HTTP + 1 - len(payload)))
            if not chunk:
                break
            payload.extend(chunk)
            if len(payload) > MAX_HTTP:
                raise Rejected("youtube_status_unavailable")
        result = _json(payload)
        items = result.get("items") if isinstance(result, dict) else None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            raise Rejected("youtube_stream_mismatch")
        item = items[0]
        info = item.get("cdn", {}).get("ingestionInfo", {})
        address = info.get("rtmpsIngestionAddress")
        if (item.get("id") != stream_id or info.get("streamName") != key
                or item.get("cdn", {}).get("ingestionType") != "rtmp"
                or address not in {"rtmps://a.rtmps.youtube.com/live2",
                                   "rtmps://a.rtmps.youtube.com/live2/",
                                   YOUTUBE_INGEST, YOUTUBE_INGEST.rstrip("/")}):
            raise Rejected("youtube_stream_mismatch")
        status = item.get("status", {}).get("streamStatus")
        if status not in {"ready", "inactive", "active"}:
            raise Rejected("youtube_status_unavailable")
        return status
    finally:
        connection.close()


def _stream_command(ffmpeg, recording, duration, key):
    return _input_command(ffmpeg, recording, realtime=True) + [
        "-map", "0:v:0", "-map", "0:a:0?", "-t", str(duration),
        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,"
                 "pad=1280:720:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-threads", "2",
        "-r", "30", "-g", "60", "-b:v", "2500k", "-maxrate", "2500k", "-bufsize", "5000k",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-tls_verify", "1", "-rw_timeout", "3000000", "-f", "flv", YOUTUBE_INGEST + key]


def run(request, options: Options):
    """Safe one-shot result. Callers must be the trusted operator, never agents."""
    dispatched = False
    try:
        if options.enable_live is not True:
            raise Rejected("live_disabled")
        if (not isinstance(options.stream_id, str) or not _ID.fullmatch(options.stream_id)
                or options.stream_key_file is None or options.oauth_token_file is None or options.ffmpeg is None):
            raise Rejected("youtube_unconfigured")
        if type(options.duration) is not int or not 5 <= options.duration <= MAX_DURATION:
            raise Rejected("invalid_duration")
        digest, recording = _evidence(request, options)
        key = _secret(options.stream_key_file, r"[A-Za-z0-9_-]{8,256}")
        token = _secret(options.oauth_token_file, r"[A-Za-z0-9._~+/-]{8,4096}=*")
        ffmpeg = _executable(options.ffmpeg)
        with tempfile.TemporaryDirectory(prefix=".youtube-recording-") as temporary:
            local = Path(temporary) / "recording.mp4"
            # Encode only an immutable-in-practice private snapshot, never the
            # request's mutable pathname. Same-UID adversaries are out of scope.
            workers._private_write(local, recording)
            _validate_media(ffmpeg, local, options.duration)
            if _youtube_status(options.stream_id, token, key) not in {"ready", "inactive"}:
                raise Rejected("youtube_already_active")
            dispatched = True  # Even a launch error is conservatively uncertain.
            process = _spawn(_stream_command(ffmpeg, local, options.duration, key), local.parent)
            verified = False
            deadline = time.monotonic() + options.duration + 10
            next_check = time.monotonic() + 1
            try:
                while process.poll() is None:
                    if time.monotonic() >= deadline:
                        raise Rejected("stream_timeout")
                    if not verified and time.monotonic() >= next_check:
                        status = _youtube_status(options.stream_id, token, key)
                        # A response after the encoder exits is not during-stream proof.
                        if status == "active" and process.poll() is None:
                            verified = True
                        next_check = time.monotonic() + 2
                    time.sleep(0.05)
                if process.returncode != 0 or not verified:
                    raise Rejected("delivery_unconfirmed")
            finally:
                _stop(process)
        return {"status": "succeeded", "artifact_sha256": digest, "backend": "youtube-recording",
                "stream_id": options.stream_id, "delivery_verified": True, "preview_reviewed": True,
                "duration_seconds": options.duration}
    except (Exception, KeyboardInterrupt) as exc:
        code = exc.code if isinstance(exc, Rejected) else "adapter_rejected"
        return {"status": "uncertain" if dispatched else "blocked", "code": code}


def _read_stdin():
    """Bound both bytes and wall time, including a writer that never sends EOF."""
    data = bytearray()
    deadline = time.monotonic() + 5
    fd = sys.stdin.fileno()
    # select() supports regular redirected files too (epoll does not).
    with selectors.SelectSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise Rejected("stdin_timeout")
            chunk = os.read(fd, min(4096, MAX_INPUT + 1 - len(data)))
            if not chunk:
                return _json(data)
            data.extend(chunk)
            if len(data) > MAX_INPUT:
                raise Rejected("stdin_limit")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's usual diagnostic echoes unknown argv, possibly a secret.
        raise Rejected("invalid_arguments")


def _interrupted(signum, frame):
    raise Rejected("adapter_interrupted")


def main(argv=None):
    parser = _Parser(description="Replay reviewed local recording to YouTube; NOT live Roblox rendering.",
                     allow_abbrev=False, add_help=False)
    parser.add_argument("--enable-live", action="store_true")
    parser.add_argument("--stream-id")
    parser.add_argument("--stream-key-file", type=Path)
    parser.add_argument("--oauth-token-file", type=Path)
    parser.add_argument("--approval-file", type=Path)
    parser.add_argument("--ffmpeg", type=Path)
    parser.add_argument("--duration", type=int, default=30)
    # No human stdout/help mode: exactly one JSON protocol result on every path.
    previous = {sig: signal.signal(sig, _interrupted) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGALRM)}
    previous_timer = signal.setitimer(signal.ITIMER_REAL, 105)
    try:
        args = parser.parse_args(argv)
        result = run(_read_stdin(), Options(**vars(args)))
    except (Exception, KeyboardInterrupt) as exc:
        result = {"status": "blocked", "code": exc.code if isinstance(exc, Rejected) else "adapter_rejected"}
    finally:
        signal.setitimer(signal.ITIMER_REAL, *previous_timer)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    sys.stdout.write(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
