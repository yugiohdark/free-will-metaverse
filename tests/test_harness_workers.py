"""Offline worker tests. Engine/cloud/stream attestations here are SYNTHETIC fixtures.

Only the pinned Rojo integration executes a real platform build. No fixture result
is evidence that a Roblox engine, account, upload, or stream was exercised.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import time
import zlib

import pytest

from elsewhere import harness_workers as workers
from elsewhere.harness_types import HarnessError, SourceBundle
from elsewhere.place_publish import PublishError, UNCERTAIN

ROJO = Path(os.environ.get("ROJO_EXECUTABLE", str(Path.home() / ".local/lib/free-will-tools/rojo-7.4.4/rojo")))
PLACE = b'<roblox version="4"><Item class="Workspace"><Properties/></Item></roblox>'


def metadata(name, data):
    return {"name": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def png():
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def mp4_container_fixture():
    # Container-validation fixture ONLY; deliberately not a playable real video.
    def box(kind, data):
        return struct.pack(">I", len(data) + 8) + kind + data
    return box(b"ftyp", b"isom\x00\x00\x00\x00isom") + box(b"moov", b"test") + box(b"mdat", b"test")


def bundle():
    return SourceBundle(project={"name": "Worker Test", "tree": {"$className": "DataModel",
        "Workspace": {"$className": "Workspace"},
        "ServerScriptService": {"$className": "ServerScriptService", "Main": {"$path": "src/main.server.luau"}}}},
        files={"src/main.server.luau": "print('offline-worker-build')"}, summary="Offline build fixture").model_dump()


class FakeStore:
    """Explicit fake only; preserves the agreed API, not transaction guarantees."""
    def __init__(self, stages=("build", "inspect")):
        self.stages = list(stages)
        self.principal = {"role": "worker", "project_id": "test", "capabilities": list(stages)}
        self.artifacts = {}
        self.evidence = {}
        self.completions = []
        self.job = None
        self.token = "worker-test-token-not-a-secret"

    def authenticate(self, token):
        assert token == self.token
        return self.principal

    def claim(self, principal, stages):
        assert principal is self.principal
        if not self.stages or self.stages[0] not in stages:
            return None
        self.job = {"run_id": "run-fixture", "project_id": "test", "version": 1,
                    "stage": self.stages[0], "lease": "lease-fixture-000000000000", "bundle": bundle(),
                    "prior_evidence": copy.deepcopy(self.evidence)}
        return self.job

    def complete(self, principal, run_id, lease, result):
        assert principal is self.principal and run_id == self.job["run_id"] and lease == self.job["lease"]
        self.completions.append(result)
        if result.status == "succeeded":
            self.evidence[self.stages.pop(0)] = result.evidence
        return {"run_id": run_id, "status": result.status, "code": result.code, "evidence": result.evidence}

    def put_artifact(self, principal, run_id, lease, name, data):
        assert principal is self.principal and lease == self.job["lease"]
        if name in self.artifacts and self.artifacts[name] != data:
            raise HarnessError("immutable_artifact")
        self.artifacts[name] = data
        return metadata(name, data)

    def get_artifact(self, principal, run_id, name):
        assert principal is self.principal and run_id == self.job["run_id"]
        return self.artifacts[name]


def store_for(stage):
    store = FakeStore((stage,))
    store.artifacts["place.rbxlx"] = PLACE
    store.evidence["build"] = {"artifact": metadata("place.rbxlx", PLACE), "backend": "rojo"}
    if stage in {"stream", "release"}:
        store.artifacts.update({"preview.png": png(), "recording.mp4": mp4_container_fixture()})
        store.evidence["playtest"] = {
            "artifact_sha256": metadata("place.rbxlx", PLACE)["sha256"], "engine_verified": True,
            "backend": "roblox-studio", "checks": [{"name": "spawn", "passed": True}],
            "preview": metadata("preview.png", png()),
            "recording": metadata("recording.mp4", mp4_container_fixture())}
    return store


def invoke(store, config=None):
    return workers.run_once(store, store.token, config or workers.WorkerConfig())


def script(tmp_path, body):
    path = tmp_path / "trusted_adapter.py"
    path.write_text(f"#!{Path(sys.executable).resolve()}\nimport json, os, sys\nfrom pathlib import Path\n" + body)
    path.chmod(0o700)
    return (str(path),)


def playtest_script(tmp_path, *, mutate="", files="", recording=False):
    return script(tmp_path,
        "request = json.load(sys.stdin)\n"
        "assert request['protocol'] == 'free-will-worker-v1'\n"
        "assert set(os.environ) <= {'HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','TMPDIR','LANG','LC_ALL','NO_COLOR','LC_CTYPE'}\n"
        "assert 'SECRET_CANARY' not in os.environ\n"
        "assert 'source' not in request and 'bundle' not in request\n"
        "assert b'<roblox' in Path(request['artifact']['path']).read_bytes()[:256]\n"
        "out = Path(request['output_directory'])\n"
        f"(out / 'preview.png').write_bytes({png()!r})\n"
        + (f"(out / 'recording.mp4').write_bytes({mp4_container_fixture()!r})\n" if recording else "")
        + files + "\n"
        "response = {'status':'succeeded', 'artifact_sha256':request['artifact']['sha256'],"
        "'backend':'roblox-studio','engine_verified':True,'checks':[{'name':'spawn','passed':True}], 'preview':'preview.png'}\n"
        + ("response['recording'] = 'recording.mp4'\n" if recording else "")
        + mutate + "\nprint(json.dumps(response))\n")


def runtime_config(command, **kwargs):
    return workers.WorkerConfig(runtime_command=command, enable_trusted_commands=True, **kwargs)


def test_idle_and_capability_scoping():
    store = FakeStore()
    store.principal["capabilities"] = ["playtest"]
    assert invoke(store) == {"status": "idle"}
    assert not store.completions


@pytest.mark.parametrize("stage,code", [
    ("build", "rojo_unconfigured"), ("playtest", "engine_unconfigured"),
    ("stream", "stream_unconfigured"), ("private_publish", "live_disabled"), ("release", "live_disabled")])
def test_missing_capabilities_block(stage, code):
    result = invoke(store_for(stage))
    assert (result["status"], result["code"]) == ("blocked", code)
    assert not result["evidence"]


@pytest.mark.parametrize("timeout", [0, 121, True, 1.5])
def test_invalid_timeout_blocks(timeout):
    assert invoke(store_for("build"), workers.WorkerConfig(command_timeout=timeout))["code"] == "invalid_worker_config"


def test_inspection_real_structural_only():
    result = invoke(store_for("inspect"))
    assert result["status"] == "succeeded"
    assert result["evidence"]["structural_verified"] is True
    assert result["evidence"]["gameplay_verified"] is False
    assert result["evidence"]["report"]["instances"] == 1


def test_artifact_digest_mismatch_fails():
    store = store_for("inspect")
    store.artifacts["place.rbxlx"] += b"changed"
    assert invoke(store)["code"] == "place_artifact_mismatch"


def test_inspection_invalid_xml_fails_sanitized():
    store = store_for("inspect")
    store.artifacts["place.rbxlx"] = b"secret-not-xml"
    store.evidence["build"]["artifact"] = metadata("place.rbxlx", b"secret-not-xml")
    assert invoke(store)["code"] == "inspection_rejected"


@pytest.mark.skipif(not ROJO.exists(), reason="Explicit pinned Rojo 7.4.4 unavailable")
def test_actual_pinned_rojo_build_then_real_inspect():
    store = FakeStore()
    result = invoke(store, workers.WorkerConfig(rojo=ROJO))
    assert result["status"] == "succeeded", result
    assert result["evidence"]["backend"] == "rojo"
    assert b"offline-worker-build" in store.artifacts["place.rbxlx"]
    inspected = invoke(store)
    assert inspected["status"] == "succeeded"
    assert inspected["evidence"]["artifact_sha256"] == result["evidence"]["artifact"]["sha256"]
    assert inspected["evidence"]["report"]["embedded_source_properties"] == 1
    assert invoke(store) == {"status": "idle"}


def test_bad_rojo_build_rejected():
    result = invoke(FakeStore(), workers.WorkerConfig(rojo=Path("/nonexistent/rojo")))
    assert (result["status"], result["code"]) == ("failed", "build_rejected")


def test_real_process_synthetic_engine_attestation(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_CANARY", "owner-secret-must-not-escape")
    command = playtest_script(tmp_path, recording=True)
    store = store_for("playtest")
    result = invoke(store, runtime_config(command))
    assert result["status"] == "succeeded", result
    assert result["evidence"]["preview"] == metadata("preview.png", png())
    assert result["evidence"]["recording"] == metadata("recording.mp4", mp4_container_fixture())
    assert "owner-secret" not in json.dumps(result)


@pytest.mark.parametrize("mutation", [
    "response['artifact_sha256'] = '0'*64", "response['engine_verified'] = False",
    "response['engine_verified'] = 1", "response['checks'] = []",
    "response['checks'][0]['passed'] = False", "response['checks'][0]['passed'] = 1",
    "response['checks'].append(response['checks'][0])", "response['backend'] = 'synthetic-engine'",
    "response['backend'] = 'https://credential.example'", "response['preview'] = '../preview.png'",
    "response['token'] = 'PRIVATE'", "response['synthetic'] = True",
    "response['checks'][0]['log'] = 'PRIVATE'", "response['backend'] = ''",
])
def test_strict_adapter_evidence(tmp_path, mutation):
    store = store_for("playtest")
    result = invoke(store, runtime_config(playtest_script(tmp_path, mutate=mutation)))
    assert result["status"] == "failed"
    assert set(store.artifacts) == {"place.rbxlx"}
    assert "PRIVATE" not in json.dumps(result)


@pytest.mark.parametrize("file_action", [
    "(out / 'preview.png').unlink(); (out / 'preview.png').symlink_to(request['artifact']['path'])",
    "(out / 'preview.png').unlink(); os.link(request['artifact']['path'], out / 'preview.png')",
    "(out / 'preview.png').unlink(); os.mkfifo(out / 'preview.png')",
    "(out / 'preview.png').unlink(); (out / 'preview.png').mkdir()",
    "(out / 'preview.png').write_bytes(b'not-png')",
    "with (out / 'preview.png').open('wb') as f: f.truncate(16*1024*1024+1)",
])
def test_unsafe_output_files_fail(tmp_path, file_action):
    store = store_for("playtest")
    started = time.monotonic()
    result = invoke(store, runtime_config(playtest_script(tmp_path, files=file_action)))
    assert result["status"] == "failed"
    assert time.monotonic() - started < 5
    assert set(store.artifacts) == {"place.rbxlx"}


def test_descriptor_intake_rejects_ancestor_replacement(tmp_path):
    directory = tmp_path / "outputs"
    directory.mkdir()
    (directory / "preview.png").write_bytes(png())
    fd = workers.place_build._open_directory(directory)
    try:
        directory.rename(tmp_path / "original")
        directory.symlink_to(tmp_path, target_is_directory=True)
        (tmp_path / "preview.png").write_bytes(b"owner-secret")
        assert workers._read_output(fd, "preview.png") == png()
    finally:
        os.close(fd)


@pytest.mark.parametrize("body,code", [
    ("sys.stdout.write('x' * 1000000)", "adapter_output_limit"),
    ("sys.stderr.write('PRIVATE' * 20000)", "adapter_output_limit"),
    ("import time; time.sleep(30)", "adapter_timeout"),
    ("print('PRIVATE'); sys.exit(1)", "adapter_exit"),
    ("print('{bad PRIVATE json')", "invalid_adapter_result"),
    ("print('{\"status\":\"failed\",\"status\":\"blocked\",\"code\":\"x\"}')", "invalid_adapter_result"),
    ("print('{\"status\":\"failed\",\"code\":NaN}')", "invalid_adapter_result"),
])
def test_bounded_process_and_sanitized_errors(tmp_path, body, code):
    result = invoke(store_for("playtest"), runtime_config(script(tmp_path, body), command_timeout=1))
    assert result["status"] == "failed"
    assert result["code"] == code
    assert "PRIVATE" not in json.dumps(result)


def test_adapter_blocked_result_sanitizes_code(tmp_path):
    command = script(tmp_path, "print(json.dumps({'status':'blocked','code':'account_missing'}))")
    result = invoke(store_for("playtest"), runtime_config(command))
    assert (result["status"], result["code"]) == ("blocked", "adapter_blocked")


def test_command_explicit_grant_required(tmp_path):
    command = playtest_script(tmp_path)
    assert invoke(store_for("playtest"), workers.WorkerConfig(runtime_command=command))["status"] == "blocked"


@pytest.mark.parametrize("command", [("python",), ("/bin/sh",), ("/missing/adapter",), ("/usr/bin/../bin/python",)])
def test_unapproved_command_shape_blocks(command):
    assert invoke(store_for("playtest"), runtime_config(command))["code"] == "invalid_adapter_command"


def test_stream_requires_separate_live_grant(tmp_path):
    command = script(tmp_path, "raise AssertionError('must not run')")
    config = workers.WorkerConfig(stream_command=command, enable_trusted_commands=True)
    assert invoke(store_for("stream"), config)["code"] == "live_disabled"


def test_stream_requires_recording_before_dispatch(tmp_path):
    store = store_for("stream")
    del store.evidence["playtest"]["recording"]
    command = script(tmp_path, "raise AssertionError('must not run')")
    result = invoke(store, workers.WorkerConfig(stream_command=command, enable_trusted_commands=True, enable_live=True))
    assert (result["status"], result["code"]) == ("blocked", "recording_required")


def test_stream_without_engine_playtest_blocked(tmp_path):
    store = store_for("stream")
    store.evidence["playtest"]["engine_verified"] = False
    command = script(tmp_path, "raise AssertionError('must not run')")
    result = invoke(store, workers.WorkerConfig(stream_command=command, enable_trusted_commands=True, enable_live=True))
    assert result["code"] == "playtest_required"


def test_real_process_synthetic_stream_attestation(tmp_path):
    # Local JSON-only fixture, never opens a network connection or streams media.
    command = script(tmp_path,
        "request = json.load(sys.stdin)\n"
        "assert (Path(request['artifact']['path']).parent / 'recording.mp4').is_file()\n"
        "print(json.dumps({'status':'succeeded','artifact_sha256':request['artifact']['sha256'],"
        "'backend':'operator-ingest','stream_id':'delivery-123','delivery_verified':True,"
        "'preview_reviewed':True,'duration_seconds':1}))\n")
    config = workers.WorkerConfig(stream_command=command, enable_live=True, enable_trusted_commands=True)
    assert invoke(store_for("stream"), config)["status"] == "succeeded"


@pytest.mark.parametrize("body", ["print('{}')", "sys.exit(1)", "import time; time.sleep(10)",
    "print(json.dumps({'status':'blocked','code':'not_connected'}))"])
def test_dispatched_stream_failures_uncertain(tmp_path, body):
    config = workers.WorkerConfig(stream_command=script(tmp_path, body), enable_live=True,
                                 enable_trusted_commands=True, command_timeout=1)
    assert invoke(store_for("stream"), config)["status"] == "uncertain"


@pytest.mark.parametrize("stage,target", [("private_publish", "123"), ("release", "456")])
def test_publish_uses_existing_fixed_host_publisher_with_synthetic_transport(tmp_path, monkeypatch, stage, target):
    key = tmp_path / "key"
    key.write_text("synthetic-test-key")
    key.chmod(0o600)
    calls = []
    real_run = workers.place_publish.run

    def transport(method, path, headers, body, timeout):
        calls.append((method, path))
        assert headers["x-api-key"] == "synthetic-test-key"
        assert path.startswith("/assets/v1/")
        if method == "PATCH":
            assert b'"published":true' in body.replace(b" ", b"")
            return 200, json.dumps({"path": "operations/local-fixture"}).encode()
        return 200, json.dumps({"path": "operations/local-fixture", "done": True,
            "response": {"path": f"assets/{target}", "isPublished": True, "revisionId": "2"}}).encode()

    monkeypatch.setattr(workers.place_publish, "run", lambda options: real_run(options, transport=transport))
    config = workers.WorkerConfig(private_place_id="123", release_place_id="456", key_file=key, enable_live=True)
    result = invoke(store_for(stage), config)
    assert result["status"] == "succeeded", result
    assert result["evidence"]["place_id"] == target
    assert result["evidence"]["revision_id"] == "2"
    assert calls == [("PATCH", f"/assets/v1/assets/{target}"), ("GET", "/assets/v1/operations/local-fixture")]
    assert "synthetic-test-key" not in json.dumps(result)


@pytest.mark.parametrize("exception,status,code", [
    (PublishError("preflight"), "blocked", "publisher_preflight_failed"),
    (PublishError(UNCERTAIN), "uncertain", "publish_outcome_uncertain"),
    (RuntimeError("PRIVATE"), "uncertain", "publish_outcome_uncertain")])
def test_publish_errors_never_auto_retry(monkeypatch, exception, status, code):
    calls = []
    def fail(options):
        calls.append(options)
        raise exception
    monkeypatch.setattr(workers.place_publish, "run", fail)
    config = workers.WorkerConfig(private_place_id="123", key_file=Path("/private/key"), enable_live=True)
    result = invoke(store_for("private_publish"), config)
    assert (result["status"], result["code"]) == (status, code)
    assert len(calls) == 1
    assert "PRIVATE" not in json.dumps(result)


def test_publish_missing_key_blocks_without_network(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Network must not be reached")
    monkeypatch.setattr(workers.place_publish, "_https_request", forbidden)
    config = workers.WorkerConfig(private_place_id="123", key_file=tmp_path / "missing", enable_live=True)
    assert invoke(store_for("private_publish"), config)["status"] == "blocked"


@pytest.mark.parametrize("value", ["https://example.test", "001", "", None])
def test_publish_invalid_or_missing_exact_target_blocks(value):
    config = workers.WorkerConfig(private_place_id=value, key_file=Path("/private/key"), enable_live=True)
    assert invoke(store_for("private_publish"), config)["code"] == "publisher_unconfigured"


def test_publish_empty_success_is_uncertain(monkeypatch):
    monkeypatch.setattr(workers.place_publish, "run", lambda options: {"status": "completed"})
    config = workers.WorkerConfig(private_place_id="123", key_file=Path("/private/key"), enable_live=True)
    assert invoke(store_for("private_publish"), config)["status"] == "uncertain"


def test_completion_failure_propagates_without_repeating_work():
    store = store_for("inspect")
    def rejected(*args):
        raise HarnessError("lease_expired")
    store.complete = rejected
    with pytest.raises(HarnessError, match="lease_expired"):
        invoke(store)


@pytest.mark.parametrize("mutate", [lambda b: b[:-1], lambda b: b + b"x", lambda b: b[:20] + b"BAD" + b[23:]])
def test_preview_container_rejects_truncation_crc_and_trailing_data(mutate):
    with pytest.raises(workers._Failure):
        workers._validate_png(mutate(png()))


@pytest.mark.parametrize("data", [b"", b"not an mp4", struct.pack(">I4s", 9999, b"ftyp")])
def test_recording_container_invalid(data):
    with pytest.raises(workers._Failure):
        workers._validate_recording(data)


@pytest.mark.skipif(not ROJO.exists(), reason="Explicit pinned Rojo 7.4.4 unavailable")
@pytest.mark.parametrize("engine_enabled", [False, True])
def test_real_store_real_rojo_inspection_and_explicit_synthetic_engine(tmp_path, engine_enabled):
    from elsewhere.harness_store import HarnessStore
    from elsewhere.harness_types import ProjectPolicy, SubmitRequest

    store = HarnessStore(tmp_path / "store")
    store.provision(ProjectPolicy(project_id="integration", charter="Offline integration test",
                                  stages=["build", "inspect", "playtest"]))
    agent = store.issue("integration", "agent", "agent-offline-test-" + "a" * 40)
    token = "worker-offline-test-" + "w" * 40
    worker = store.issue("integration", "worker", token)
    run = store.submit(agent, SubmitRequest(request_id="integration-one", expected_version=1,
                                           bundle=SourceBundle.model_validate(bundle())))
    assert run["status"] == "pending_review"
    assert workers.run_once(store, token, workers.WorkerConfig()) == {"status": "idle"}
    store.approve(run["run_id"], run["digest"])
    config = workers.WorkerConfig(rojo=ROJO,
        runtime_command=playtest_script(tmp_path, recording=True) if engine_enabled else None,
        enable_trusted_commands=engine_enabled)
    build = workers.run_once(store, token, config)
    assert (build["status"], build["stage"]) == ("ready", "inspect"), build
    inspected = workers.run_once(store, token, config)
    assert (inspected["status"], inspected["stage"]) == ("ready", "playtest"), inspected
    result = workers.run_once(store, token, config)
    assert result["status"] == ("completed" if engine_enabled else "blocked"), result
    assert b"offline-worker-build" in store.get_artifact(worker, run["run_id"], "place.rbxlx")
    if engine_enabled:
        assert store.get_artifact(worker, run["run_id"], "preview.png") == png()
    assert workers.run_once(store, token, config) == {"status": "idle"}
