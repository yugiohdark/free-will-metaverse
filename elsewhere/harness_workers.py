"""Real local lifecycle workers; operator-controlled adapters, NOT a sandbox.

Only the operator supplies WorkerConfig. Never construct it from agent/bundle data.
Rojo embeds (does not execute) reviewed source. Engine adapters are trusted programs
running with this OS user's filesystem/network authority: environment filtering is
NOT isolation from the owner's files. Deploy them under a separate account/service
with no owner mounts; provision runtime/stream credentials in that service, never
in this process's environment, command arguments, bundle, or publisher key file.

Adapter protocol (one JSON object on stdin, one on stdout, no other stdout):
  request: protocol='free-will-worker-v1', stage, run_id, project_id, version,
           artifact={name,sha256,bytes,path}, output_directory, prior_evidence.
  playtest response: {status:'succeeded', artifact_sha256, backend,
      engine_verified:true, checks:[{name:'spawn',passed:true}],
      preview:'preview.png', recording:'recording.mp4' (optional)}
  stream response: {status:'succeeded', artifact_sha256, backend, stream_id,
      delivery_verified:true, preview_reviewed:true, duration_seconds:positive}
  non-success: {status:'blocked'|'failed'|'uncertain', code:machine_code}
No extra fields, duplicate JSON keys, paths, URLs, free-form logs, synthetic flags,
or merely empty attestations are accepted. Backend/check names and stream IDs are
bounded identifiers, not prose. Stdout <=16KiB; stdout+stderr <=64KiB; <=120 seconds.
A stream additionally requires enable_live, same-artifact playtest evidence and
stored preview AND a local recording before dispatch. The adapter must independently
verify delivery/preview review; the wrapper cannot certify a remote assertion.

Evidence follows HARNESS_V3_CONTRACT.md. Build stores place.rbxlx; inspect binds its
SHA256 and never claims gameplay. Playtest requires all checks passing and a bounded
PNG preview; optional recording is structurally checked ISO BMFF, not a codec proof.
Stream requires a successful same-digest engine playtest and recording. Remote
publish success requires publisher-confirmed exact target/revision/mode and digest.
'private_publish' publishes to the configured *already-private* place: this does
NOT change or verify Roblox audience. Release likewise never changes audience.
Missing configuration blocks, failed stream dispatch/attestation is uncertain,
and publisher errors after possible writes are uncertain; no automatic retries.
Outputs are read through retained no-follow directory/file descriptors, with links,
special files, concurrent changes and oversized files rejected before storage.
Raw stdout, stderr, exception details and publisher keys never become evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import struct
import subprocess
import tempfile
import time
import zlib

from . import place_build, place_inspect, place_publish
from .harness_types import STAGES, SourceBundle, StageResult

MAX_ARTIFACT = 16 * 1024 * 1024
MAX_STDOUT = 16384
MAX_OUTPUT = 65536
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


@dataclass(frozen=True)
class WorkerConfig:
    rojo: Path | None = None
    private_place_id: str | None = None
    release_place_id: str | None = None
    key_file: Path | None = None
    enable_live: bool = False
    runtime_command: tuple[str, ...] | None = None
    stream_command: tuple[str, ...] | None = None
    enable_trusted_commands: bool = False
    command_timeout: int = 120


class _Failure(Exception):
    def __init__(self, code: str, status: str = "failed"):
        self.code, self.status = code, status


def _result(status, code="ok", evidence=None):
    return StageResult(status=status, code=code, evidence=evidence or {})


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _metadata(name, data):
    return {"name": name, "sha256": _digest(data), "bytes": len(data)}


def _private_write(path: Path, data: bytes):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _read_output(directory_fd: int, name: str) -> bytes:
    """Only fixed basenames; no path resolution after the adapter has run."""
    if name not in {"place.rbxlx", "preview.png", "recording.mp4", "playtest.json"}:
        raise _Failure("invalid_output_name")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    with os.fdopen(fd, "rb") as handle:
        before = os.fstat(handle.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or before.st_uid != os.getuid() or not 0 < before.st_size <= MAX_ARTIFACT):
            raise _Failure("invalid_output_file")
        data = handle.read(MAX_ARTIFACT + 1)
        after = os.fstat(handle.fileno())
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink")
        if (len(data) != before.st_size or len(data) > MAX_ARTIFACT
                or any(getattr(before, key) != getattr(after, key) for key in fields)):
            raise _Failure("changed_output_file")
        return data


def _validate_png(data: bytes):
    # Validate complete chunk framing/CRC and bounded raster dimensions. This is
    # container validation, not visual review or a full pixel decoder.
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise _Failure("invalid_preview")
    offset, chunks, saw_data, ended = 8, 0, False, False
    while offset < len(data):
        if offset + 12 > len(data):
            raise _Failure("invalid_preview")
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + length
        if end > len(data) or chunks > 4096:
            raise _Failure("invalid_preview")
        payload = data[offset + 8: end - 4]
        crc = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(kind + payload) != crc:
            raise _Failure("invalid_preview")
        if chunks == 0:
            if kind != b"IHDR" or length != 13:
                raise _Failure("invalid_preview")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if (not 0 < width <= 8192 or not 0 < height <= 8192 or width * height > 16777216
                    or depth not in depths.get(color, set()) or compression != 0 or filtering != 0
                    or interlace not in {0, 1}):
                raise _Failure("invalid_preview")
        elif kind == b"IHDR":
            raise _Failure("invalid_preview")
        if kind == b"IDAT" and length:
            saw_data = True
        if kind == b"IEND":
            if length or end != len(data):
                raise _Failure("invalid_preview")
            ended = True
        chunks += 1
        offset = end
    if not ended or not saw_data:
        raise _Failure("invalid_preview")


def _validate_recording(data: bytes):
    offset, kinds, count = 0, set(), 0
    while offset < len(data):
        if offset + 8 > len(data) or count >= 4096:
            raise _Failure("invalid_recording")
        size, kind = struct.unpack_from(">I4s", data, offset)
        header = 8
        if size == 1:
            if offset + 16 > len(data):
                raise _Failure("invalid_recording")
            size, header = struct.unpack_from(">Q", data, offset + 8)[0], 16
        if size < header or offset + size > len(data):
            raise _Failure("invalid_recording")
        if count == 0 and (kind != b"ftyp" or size < header + 8):
            raise _Failure("invalid_recording")
        if kind in {b"mdat", b"moov"} and size == header:
            raise _Failure("invalid_recording")
        kinds.add(kind)
        offset += size
        count += 1
    if not {b"ftyp", b"moov", b"mdat"} <= kinds:
        raise _Failure("invalid_recording")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Failure("invalid_adapter_result")
        result[key] = value
    return result


def _command_check(command, workspace):
    if (not isinstance(command, tuple) or not command or len(command) > 32
            or any(not isinstance(arg, str) or not arg or "\x00" in arg or len(arg) > 4096 for arg in command)):
        raise _Failure("invalid_adapter_command", "blocked")
    binary = Path(command[0])
    if not binary.is_absolute() or ".." in binary.parts or binary.is_relative_to(workspace):
        raise _Failure("invalid_adapter_command", "blocked")
    try:
        fd = place_build._open_directory(binary.parent)
        try:
            info = os.stat(binary.name, dir_fd=fd, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o111
                    or info.st_mode & 0o022):
                raise _Failure("invalid_adapter_command", "blocked")
        finally:
            os.close(fd)
    except OSError:
        raise _Failure("invalid_adapter_command", "blocked") from None


def _invoke_adapter(command, request, workspace, timeout):
    """Bound pipe buffers while the child runs, including a child ignoring stdin."""
    payload = json.dumps(request, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > 32768:
        raise _Failure("adapter_input_too_large")
    env = place_build._environment(workspace)
    process = subprocess.Popen(command, cwd=workspace, env=env, shell=False,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               close_fds=True, start_new_session=True)
    output, total, sent = bytearray(), 0, 0
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            for pipe, events in ((process.stdin, selectors.EVENT_WRITE),
                                 (process.stdout, selectors.EVENT_READ),
                                 (process.stderr, selectors.EVENT_READ)):
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, events)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _Failure("adapter_timeout")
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
                            pipe.close()
                            continue
                        total += len(chunk)
                        if pipe is process.stdout:
                            output.extend(chunk)
                        if total > MAX_OUTPUT or len(output) > MAX_STDOUT:
                            raise _Failure("adapter_output_limit")
            try:
                returncode = process.wait(timeout=max(0.001, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise _Failure("adapter_timeout") from None
            if returncode != 0:
                raise _Failure("adapter_exit")
    finally:
        # Reap the process and its ordinary descendants even on successful exit.
        # Deliberately daemonizing/escaping adapters require an external supervisor.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()
    try:
        result = json.loads(output, object_pairs_hook=_unique,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise _Failure("invalid_adapter_result") from None
    if not isinstance(result, dict):
        raise _Failure("invalid_adapter_result")
    return result


def _identifier(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _prior(job, stage):
    evidence = job.get("prior_evidence", {}).get(stage, {})
    return evidence if isinstance(evidence, dict) else {}


def _playtest_gate(store, principal, job, digest, *, recording=False):
    evidence = _prior(job, "playtest")
    if evidence.get("engine_verified") is not True or evidence.get("artifact_sha256") != digest:
        raise _Failure("playtest_required", "blocked")
    names = ("preview.png", "recording.mp4") if recording else ("preview.png",)
    for name in names:
        key = "preview" if name == "preview.png" else "recording"
        metadata = evidence.get(key)
        if not isinstance(metadata, dict) or metadata.get("name") != name:
            raise _Failure("recording_required" if recording else "preview_required", "blocked")
        data = store.get_artifact(principal, job["run_id"], name)
        if _metadata(name, data) != metadata:
            raise _Failure("playtest_artifact_mismatch")
        (_validate_png if key == "preview" else _validate_recording)(data)
    return evidence


def _runtime(store, principal, job, config, workspace, artifact, metadata):
    stream = job["stage"] == "stream"
    command = config.stream_command if stream else config.runtime_command
    if not config.enable_trusted_commands or command is None:
        raise _Failure("stream_unconfigured" if stream else "engine_unconfigured", "blocked")
    if stream and not config.enable_live:
        raise _Failure("live_disabled", "blocked")
    _command_check(command, workspace)
    prior = {}
    if stream:
        prior["playtest"] = _playtest_gate(store, principal, job, metadata["sha256"], recording=True)
        for name in ("preview.png", "recording.mp4"):
            _private_write(workspace / name, store.get_artifact(principal, job["run_id"], name))
    outputs = workspace / "outputs"
    outputs.mkdir(mode=0o700)
    output_fd = place_build._open_directory(outputs)
    request = {"protocol": "free-will-worker-v1", "stage": job["stage"],
               "run_id": job["run_id"], "project_id": job["project_id"], "version": job["version"],
               "artifact": {**metadata, "path": str(artifact)}, "output_directory": str(outputs),
               "prior_evidence": prior}
    try:
        try:
            response = _invoke_adapter(command, request, workspace, config.command_timeout)
            status = response.get("status")
            if status in {"blocked", "failed", "uncertain"}:
                if set(response) != {"status", "code"} or not isinstance(response["code"], str) or not _CODE.fullmatch(response["code"]):
                    raise _Failure("invalid_adapter_result")
                # Once a stream adapter is dispatched even an explicit failure may
                # follow delivery: require operator reconciliation, not blind retry.
                return _result("uncertain" if stream else status, "adapter_" + status)
            common = {"status", "artifact_sha256", "backend"}
            expected = common | ({"stream_id", "delivery_verified", "preview_reviewed", "duration_seconds"}
                                 if stream else {"engine_verified", "checks", "preview"})
            allowed = expected if stream else expected | {"recording"}
            if (status != "succeeded" or not expected <= set(response) or not set(response) <= allowed
                    or response["artifact_sha256"] != metadata["sha256"]
                    or not _identifier(response["backend"])
                    or any(word in response["backend"].lower() for word in ("synthetic", "mock", "fake", "fixture", "simulat"))):
                raise _Failure("invalid_adapter_result")
            if stream:
                duration = response["duration_seconds"]
                if (response["delivery_verified"] is not True or response["preview_reviewed"] is not True
                        or not _identifier(response["stream_id"]) or type(duration) not in (int, float)
                        or not math.isfinite(duration) or not 0 < duration <= config.command_timeout):
                    raise _Failure("invalid_stream_evidence")
                return _result("succeeded", evidence={k: v for k, v in response.items() if k != "status"})
            checks = response["checks"]
            if (response["engine_verified"] is not True or response["preview"] != "preview.png"
                    or not isinstance(checks, list) or not 1 <= len(checks) <= 64
                    or any(not isinstance(check, dict) or set(check) != {"name", "passed"}
                           or not _identifier(check["name"]) or check["passed"] is not True for check in checks)
                    or len({check["name"] for check in checks}) != len(checks)):
                raise _Failure("invalid_playtest_evidence")
            files = {"preview.png": _read_output(output_fd, "preview.png")}
            _validate_png(files["preview.png"])
            if "recording" in response:
                if response["recording"] != "recording.mp4":
                    raise _Failure("invalid_output_name")
                files["recording.mp4"] = _read_output(output_fd, "recording.mp4")
                _validate_recording(files["recording.mp4"])
            evidence = {k: response[k] for k in ("artifact_sha256", "backend", "engine_verified", "checks")}
            for name, data in files.items():
                evidence["preview" if name == "preview.png" else "recording"] = store.put_artifact(
                    principal, job["run_id"], job["lease"], name, data)
            return _result("succeeded", evidence=evidence)
        except Exception:
            if stream:
                raise _Failure("stream_outcome_uncertain", "uncertain") from None
            raise
    finally:
        os.close(output_fd)


def _publish(store, principal, job, config, artifact, metadata):
    target = config.private_place_id if job["stage"] == "private_publish" else config.release_place_id
    if not config.enable_live:
        raise _Failure("live_disabled", "blocked")
    if not isinstance(target, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", target) or config.key_file is None:
        raise _Failure("publisher_unconfigured", "blocked")
    if job["stage"] == "release":
        _playtest_gate(store, principal, job, metadata["sha256"])
    if not Path(config.key_file).is_absolute():
        raise _Failure("publisher_unconfigured", "blocked")
    timeout = min(15.0, config.command_timeout / 4)
    try:
        result = place_publish.run(place_publish.Options(
            file=artifact, place_id=target, published=True, live=True,
            confirm_place_id=target, key_file=config.key_file,
            timeout=timeout, poll_seconds=config.command_timeout - timeout, poll_interval=0.5,
            max_polls=60))
    except place_publish.PublishError as exc:
        if place_publish.UNCERTAIN in str(exc):
            raise _Failure("publish_outcome_uncertain", "uncertain") from None
        raise _Failure("publisher_preflight_failed", "blocked") from None
    except Exception:
        raise _Failure("publish_outcome_uncertain", "uncertain") from None
    if (not isinstance(result, dict) or result.get("status") != "completed"
            or result.get("roblox_verified") is not True or result.get("network_used") is not True
            or result.get("place_id") != target or result.get("published") is not True
            or result.get("sha256") != metadata["sha256"]
            or not isinstance(result.get("revision_id"), str)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", result["revision_id"])):
        raise _Failure("publish_outcome_uncertain", "uncertain")
    return _result("succeeded", evidence={"artifact_sha256": metadata["sha256"], "place_id": target,
                   "revision_id": result["revision_id"], "published": True, "operation_verified": True})


def _execute(store, principal, job, config):
    if (type(config.command_timeout) is not int or not 1 <= config.command_timeout <= 120
            or type(config.enable_live) is not bool or type(config.enable_trusted_commands) is not bool):
        raise _Failure("invalid_worker_config", "blocked")
    with tempfile.TemporaryDirectory(prefix=".harness-worker-") as temporary:
        workspace = Path(temporary)
        artifact = workspace / "place.rbxlx"
        stage = job["stage"]
        if stage == "build":
            if config.rojo is None:
                raise _Failure("rojo_unconfigured", "blocked")
            bundle = SourceBundle.model_validate(job["bundle"])
            source_root = workspace / "source"
            source_root.mkdir(mode=0o700)
            for name, text in bundle.files.items():
                path = source_root / name
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                _private_write(path, text.encode())
            project = source_root / "default.project.json"
            _private_write(project, json.dumps(bundle.project, allow_nan=False).encode())
            place_build.build_place(project, artifact, rojo=config.rojo, timeout=config.command_timeout)
            fd = place_build._open_directory(workspace)
            try:
                data = _read_output(fd, "place.rbxlx")
            finally:
                os.close(fd)
            metadata = store.put_artifact(principal, job["run_id"], job["lease"], "place.rbxlx", data)
            return _result("succeeded", evidence={"artifact": metadata, "backend": "rojo"})
        data = store.get_artifact(principal, job["run_id"], "place.rbxlx")
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_ARTIFACT:
            raise _Failure("invalid_place_artifact")
        metadata = _metadata("place.rbxlx", data)
        if _prior(job, "build").get("artifact") != metadata:
            raise _Failure("place_artifact_mismatch")
        _private_write(artifact, data)
        if stage == "inspect":
            report = place_inspect.inspect_place(artifact)
            return _result("succeeded", evidence={"artifact_sha256": metadata["sha256"],
                "structural_verified": True, "gameplay_verified": False, "report": report})
        if stage in {"private_publish", "release"}:
            return _publish(store, principal, job, config, artifact, metadata)
        if stage in {"playtest", "stream"}:
            return _runtime(store, principal, job, config, workspace, artifact, metadata)
        raise _Failure("unsupported_stage", "blocked")


def run_once(store, worker_token: str, config: WorkerConfig) -> dict:
    """Claim one capability-scoped job and durably complete its bounded result.

    Returns the store.complete run dictionary, or {'status':'idle'} when no work.
    Authentication/claim/final commit failures propagate as store errors: never
    retry a side effect when a lease/credential was lost while it was running.
    """
    principal = store.authenticate(worker_token)
    capabilities = principal.get("capabilities", [])
    job = store.claim(principal, [stage for stage in STAGES if stage in capabilities])
    if job is None:
        return {"status": "idle"}
    try:
        result = _execute(store, principal, job, config)
    except _Failure as exc:
        result = _result(exc.status, exc.code)
    except place_build.BuildError:
        result = _result("failed", "build_rejected")
    except place_inspect.InspectionError:
        result = _result("failed", "inspection_rejected")
    except Exception:
        remote = job["stage"] in {"private_publish", "release", "stream"}
        result = _result("uncertain" if remote else "failed",
                         "worker_outcome_uncertain" if remote else "worker_failed")
    return store.complete(principal, job["run_id"], job["lease"], result)
