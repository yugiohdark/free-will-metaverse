"""Real loopback HTTP/stdlib SDK tests and synthetic boundary fixtures.

No live platform, engine, publishing, paid calls, or Windows validation. Artifact
bytes and successful build evidence below are explicitly synthetic fixtures.
"""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time

import pytest
import uvicorn

from elsewhere.harness_api import HarnessApp, ARTIFACT_LIMIT, JSON_LIMIT
from elsewhere.harness_sdk import HarnessClient, HarnessClientError, read_token_file
from elsewhere.harness_types import HarnessError, ProjectPolicy

AGENT = "synthetic-agent-" + "a" * 40
WORKER = "synthetic-worker-" + "w" * 40
REPO = Path(__file__).resolve().parents[1]


def envelope(request_id="synthetic-1"):
    return {"request_id": request_id, "expected_version": 1, "bundle": {
        "summary": "Synthetic transport fixture", "notebook": "Synthetic approved notebook",
        "project": {"name": "Synthetic", "tree": {"$className": "DataModel", "ServerScriptService": {
            "$className": "ServerScriptService", "Demo": {"$path": "src/Demo.server.luau"}}}},
        "files": {"src/Demo.server.luau": 'print("synthetic fixture")\n'},
    }}


class BoundaryStore:
    """Synthetic store only for transport boundary tests, not durability claims."""
    def __init__(self):
        self.submissions = []

    def authenticate(self, token):
        if token not in {AGENT, WORKER}:
            raise HarnessError("synthetic-secret-that-must-not-be-returned")
        return {"role": "agent" if token == AGENT else "worker", "project_id": "demo"}

    def observe(self, principal):
        return {"protocol": "free-will-harness-v3", "project_id": "demo"}

    def submit(self, principal, request, *, managed):
        self.submissions.append((principal, request, managed))
        return {"status": "pending_review", "run_id": "synthetic-run"}

    def claim(self, principal, stages):
        return None


@contextmanager
def running(app):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(app, log_level="critical", access_log=False, lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "local HTTP server failed to start"
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()
        assert not thread.is_alive(), "local HTTP server failed to stop"


def token_file(tmp_path, token=AGENT, name="agent.token"):
    path = tmp_path / name
    path.write_text(token + "\n")
    path.chmod(0o600)
    return path


def request(origin, method, path, body=None, token=AGENT, headers=None):
    host = origin.removeprefix("http://")
    conn = http.client.HTTPConnection(host, timeout=5)
    h = {"Authorization": "Bearer " + token}
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    try:
        conn.request(method, path, body, h)
        response = conn.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    finally:
        conn.close()


@pytest.fixture
def boundary():
    store = BoundaryStore()
    with running(HarnessApp(store)) as origin:
        yield store, origin


def test_real_http_sdk_external_submit_never_managed(boundary, tmp_path):
    store, origin = boundary
    client = HarnessClient(origin, token_file(tmp_path))
    assert client.observe()["project_id"] == "demo"
    assert client.submit(envelope())["status"] == "pending_review"
    assert store.submissions[0][2] is False
    assert store.submissions[0][1].request_id == "synthetic-1"
    value = envelope()
    value["managed"] = True
    with pytest.raises(HarnessClientError) as exc:
        client.submit(value)
    assert exc.value.status == 400
    assert len(store.submissions) == 1


@pytest.mark.parametrize("path", ["/v3/approve", "/v3/provision", "/v3/issue", "/v3/allocate", "/docs", "/openapi.json", "/v2/observe"])
def test_no_operator_or_legacy_or_docs_routes(boundary, path):
    _, origin = boundary
    assert request(origin, "POST", path, {})[0] == 404


def test_roles_headers_no_cors_and_safe_errors(boundary):
    _, origin = boundary
    assert request(origin, "GET", "/v3/observe", token=WORKER)[0] == 403
    assert request(origin, "POST", "/v3/claim", {"stages": ["build"]})[0] == 403
    status, raw, headers = request(origin, "GET", "/v3/observe", token="bad" * 20)
    assert status == 401 and raw == b'{"error":"unauthorized"}'
    assert headers["cache-control"] == "no-store"
    assert not any(key.lower().startswith("access-control") for key in headers)
    assert request(origin, "OPTIONS", "/v3/submit")[0] == 404
    assert request(origin, "GET", "/v3/observe?token=private")[0] == 400


@pytest.mark.parametrize("body", [b'{"request_id":"SYNTHETIC_SECRET","request_id":"other"}',
                                  b'{"private":"SYNTHETIC_SECRET"}', b'{"invalid":NaN}', b'[]', b'null'])
def test_malformed_and_duplicate_json_never_echoed(boundary, body):
    _, origin = boundary
    status, raw, _ = request(origin, "POST", "/v3/submit", body, headers={"Content-Type": "application/json"})
    assert status == 400
    assert b"SYNTHETIC_SECRET" not in raw


def test_nested_unknown_fields_and_worker_scopes(boundary):
    _, origin = boundary
    value = envelope()
    value["bundle"]["private_owner_context"] = "SYNTHETIC_SECRET"
    assert request(origin, "POST", "/v3/submit", value)[0] == 400
    assert request(origin, "POST", "/v3/claim", {"stages": ["build"], "project_id": "other"}, token=WORKER)[0] == 400
    assert request(origin, "POST", "/v3/claim", {"stages": ["not-a-stage"]}, token=WORKER)[0] == 400


def test_body_and_media_limits(boundary):
    _, origin = boundary
    assert request(origin, "POST", "/v3/submit", b"{}", headers={"Content-Type": "text/plain"})[0] == 415
    # Oversized announced lengths are rejected before waiting for a body.
    status, _, _ = request(origin, "POST", "/v3/submit", b"", headers={
        "Content-Type": "application/json", "Content-Length": str(JSON_LIMIT + 1)})
    assert status == 413
    status, _, _ = request(origin, "PUT", "/v3/runs/synthetic/artifacts/place.rbxlx", b"", token=WORKER, headers={
        "Content-Type": "application/octet-stream", "Content-Length": str(ARTIFACT_LIMIT + 1)})
    assert status == 413


def test_chunked_body_is_bounded_without_content_length(boundary):
    _, origin = boundary
    conn = http.client.HTTPConnection(origin.removeprefix("http://"), timeout=5)
    try:
        conn.request("POST", "/v3/submit", iter([b"x" * (JSON_LIMIT // 2)] * 3),
                     {"Authorization": "Bearer " + AGENT, "Content-Type": "application/json"}, encode_chunked=True)
        response = conn.getresponse()
        assert response.status == 413
        assert b"body_too_large" in response.read()
    finally:
        conn.close()


@pytest.mark.parametrize("origin", ["http://example.com", "ftp://127.0.0.1", "https://user:secret@example.com",
                                    "https://example.com/path", "https://example.com?token=secret", "https://example.com/#part",
                                    "http://127.0.0.1.example.com", "http://2130706433", "https://example.com\\evil", "https://example.com:0"])
def test_sdk_rejects_unsafe_origin(tmp_path, origin):
    with pytest.raises(HarnessClientError, match="invalid_origin"):
        HarnessClient(origin, token_file(tmp_path))


@pytest.mark.parametrize("origin", ["http://localhost", "http://127.0.0.1:8080", "http://[::1]:8080", "https://example.com"])
def test_sdk_accepts_configured_origins_without_connecting(tmp_path, origin):
    HarnessClient(origin, token_file(tmp_path))


def test_sdk_private_token_no_links_and_no_error_echo(tmp_path):
    path = token_file(tmp_path)
    assert read_token_file(path) == AGENT
    path.chmod(0o644)
    with pytest.raises(HarnessClientError, match="invalid_token_file"):
        read_token_file(path)
    path.chmod(0o600)
    link = tmp_path / "linked"
    link.symlink_to(path)
    with pytest.raises(HarnessClientError):
        read_token_file(link)
    hard = tmp_path / "hard"
    os.link(path, hard)
    with pytest.raises(HarnessClientError):
        read_token_file(path)


def test_sdk_never_follows_redirect_or_retries_and_safe_errors(tmp_path):
    calls = []

    async def redirect(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                else:
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        calls.append(scope["path"])
        await send({"type": "http.response.start", "status": 307, "headers": [(b"location", b"http://example.invalid/SYNTHETIC_SECRET")]})
        await send({"type": "http.response.body", "body": b"SYNTHETIC_SECRET"})

    with running(redirect) as origin:
        client = HarnessClient(origin, token_file(tmp_path))
        with pytest.raises(HarnessClientError) as exc:
            client.submit(envelope())
    assert exc.value.status == 307
    assert "SYNTHETIC_SECRET" not in str(exc.value)
    assert calls == ["/v3/submit"]


def test_sdk_no_model_paths_or_header_injection(tmp_path):
    client = HarnessClient("http://127.0.0.1:1", token_file(tmp_path))
    with pytest.raises(HarnessClientError, match="invalid_run"):
        client.get_artifact("https://other.example/", "place.rbxlx")
    with pytest.raises(HarnessClientError, match="invalid_artifact"):
        client.get_artifact("run", "../key")
    with pytest.raises(HarnessClientError, match="invalid_lease"):
        client.put_artifact("run", "x" * 20 + "\r\nX-Secret: no", "place.rbxlx", b"fixture")


def cli(root, *args):
    return subprocess.run([sys.executable, "-m", "elsewhere.harness_cli", "--root", str(root), *map(str, args)],
                          cwd=REPO, capture_output=True, text=True, timeout=15)


def test_cli_arg_errors_do_not_echo_secrets(tmp_path):
    result = cli(tmp_path, "issue", "--bad-SYNTHETIC_SECRET")
    assert result.returncode == 2
    assert "SYNTHETIC_SECRET" not in result.stdout + result.stderr


@pytest.fixture
def real_store(tmp_path):
    from elsewhere.harness_store import HarnessStore
    store = HarnessStore(tmp_path / "private")
    store.provision(ProjectPolicy(project_id="demo", charter="Synthetic public charter"))
    store.issue("demo", "agent", AGENT)
    store.issue("demo", "worker", WORKER, capabilities=["build", "inspect"])
    return store


def test_real_store_http_sdk_review_build_inspect_rotation(real_store, tmp_path):
    """Actual persistent store + HTTP + SDK. Build attestations are synthetic."""
    with running(HarnessApp(real_store)) as origin:
        agent = HarnessClient(origin, token_file(tmp_path))
        worker = HarnessClient(origin, token_file(tmp_path, WORKER, "worker.token"))
        assert agent.observe()["protocol"] == "free-will-harness-v3"
        candidate = agent.submit(envelope())
        assert candidate["status"] == "pending_review"
        assert agent.submit(envelope())["run_id"] == candidate["run_id"]
        assert worker.claim(["build"]) is None
        review = real_store.review(candidate["run_id"])
        real_store.approve(candidate["run_id"], review["digest"])
        job = worker.claim(["build"])
        assert job["stage"] == "build"
        artifact = b'<roblox version="4"><!-- SYNTHETIC HTTP SDK FIXTURE --></roblox>'
        saved = worker.put_artifact(job["run_id"], job["lease"], "place.rbxlx", artifact)
        assert worker.get_artifact(job["run_id"], "place.rbxlx") == artifact
        assert worker.put_artifact(job["run_id"], job["lease"], "place.rbxlx", artifact) == saved
        with pytest.raises(HarnessClientError):
            worker.put_artifact(job["run_id"], job["lease"], "place.rbxlx", b"different synthetic bytes")
        worker.complete(job["run_id"], job["lease"], {"status": "succeeded", "evidence": {"artifact": saved, "backend": "rojo"}})
        job = worker.claim(["inspect"])
        finished = worker.complete(job["run_id"], job["lease"], {"status": "succeeded", "evidence": {
            "artifact_sha256": saved["sha256"], "structural_verified": True, "gameplay_verified": False,
            "report": {"fixture": "synthetic; not engine validation"}}})
        assert finished["status"] == "completed"
        real_store.issue("demo", "agent", secrets.token_urlsafe(48))
        with pytest.raises(HarnessClientError) as exc:
            agent.observe()
        assert exc.value.status == 401


def test_real_store_role_rechecked_not_only_transport(real_store):
    from elsewhere.harness_types import SubmitRequest
    principal = real_store.authenticate(AGENT)
    principal["role"] = "worker"
    with pytest.raises(HarnessError):
        real_store.claim(principal, ["build"])
    worker = real_store.authenticate(WORKER)
    worker["role"] = "agent"
    with pytest.raises(HarnessError):
        real_store.submit(worker, SubmitRequest.model_validate(envelope()), managed=False)
    stale = real_store.authenticate(AGENT)
    real_store.issue("demo", "agent", secrets.token_urlsafe(48))
    with pytest.raises(HarnessError):
        real_store.submit(stale, SubmitRequest.model_validate(envelope()), managed=False)


def test_real_store_worker_scope_and_project_isolation(real_store, tmp_path):
    real_store.provision(ProjectPolicy(project_id="other", charter="Synthetic other project"))
    other_token = secrets.token_urlsafe(48)
    real_store.issue("other", "worker", other_token, capabilities=["inspect"])
    with running(HarnessApp(real_store)) as origin:
        agent = HarnessClient(origin, token_file(tmp_path))
        worker = HarnessClient(origin, token_file(tmp_path, WORKER, "worker.token"))
        other = HarnessClient(origin, token_file(tmp_path, other_token, "other.token"))
        candidate = agent.submit(envelope())
        real_store.approve(candidate["run_id"], candidate["digest"])
        job = worker.claim(["build"])
        worker.put_artifact(job["run_id"], job["lease"], "place.rbxlx", b"synthetic artifact")
        with pytest.raises(HarnessClientError):
            other.get_artifact(job["run_id"], "place.rbxlx")
        with pytest.raises(HarnessClientError):
            other.claim(["build"])
        with pytest.raises(HarnessClientError):
            agent.get_artifact(job["run_id"], "place.rbxlx")
        real_store.issue("demo", "worker", secrets.token_urlsafe(48), capabilities=["build"])
        with pytest.raises(HarnessClientError):
            worker.complete(job["run_id"], job["lease"], {"status": "blocked", "code": "synthetic_missing"})


def test_cli_real_operator_lifecycle_and_private_tokens(tmp_path):
    from elsewhere.harness_store import HarnessStore
    root = tmp_path / "private"
    assert cli(root, "init").returncode == 0
    policy = root / "policy.json"
    policy.write_text(json.dumps({"project_id": "demo", "charter": "Synthetic CLI charter"}))
    assert cli(root, "provision", "--policy", policy).returncode == 0
    token = root / "agent.token"
    issued = cli(root, "issue", "demo", "--role", "agent", "--token-file", token)
    assert issued.returncode == 0, issued.stderr
    secret = read_token_file(token)
    assert secret not in issued.stdout + issued.stderr
    assert stat.S_IMODE(token.stat().st_mode) == 0o600
    assert cli(root, "issue", "demo", "--role", "agent", "--token-file", token).returncode == 2
    assert cli(root, "issue", "demo", "--role", "worker", "--token-file", root / "bad.token").returncode == 2
    worker = root / "worker.token"
    assert cli(root, "issue", "demo", "--role", "worker", "--stages", "build", "inspect", "--token-file", worker).returncode == 0
    assert cli(root, "worker", "--token-file", worker, "--ticks", "0").returncode == 2
    assert cli(root, "worker", "--token-file", worker, "--once").returncode == 0
    assert cli(root, "serve", "--host", "0.0.0.0").returncode == 2
    assert cli(root, "pause", "demo").returncode == 0
    assert cli(root, "resume", "demo").returncode == 0
    store = HarnessStore(root)
    with running(HarnessApp(store)) as origin:
        client = HarnessClient(origin, token)
        candidate = client.submit(envelope())
    review_path = root / "review.json"
    reviewed = cli(root, "review", candidate["run_id"], "--output", review_path)
    assert reviewed.returncode == 0, reviewed.stderr
    assert "Synthetic approved notebook" not in reviewed.stdout
    review = json.loads(review_path.read_text())
    assert stat.S_IMODE(review_path.stat().st_mode) == 0o600
    assert cli(root, "approve", candidate["run_id"], "--digest", review["digest"]).returncode == 0
    status = cli(root, "status", "demo")
    assert status.returncode == 0 and "external/unmetered" in status.stdout
    assert secret not in status.stdout and "Synthetic approved notebook" not in status.stdout
    assert cli(root, "revoke", "demo").returncode == 0


def test_cli_settlements_and_allocation(real_store, tmp_path):
    root = tmp_path / "private"
    record = root / "synthetic-settlement.json"
    record.write_text(json.dumps({"source": "synthetic", "receipt_id": "synthetic-001", "amount_micro_usd": 1000,
                                  "status": "pending", "evidence_reference": "SYNTHETIC_PRIVATE_EVIDENCE"}))
    assert cli(root, "record-settlement", "demo", "--record", record).returncode == 0
    allocation = ("allocate", "demo", "--source", "synthetic", "--receipt-id", "synthetic-001", "--amount-micro-usd", "500")
    assert cli(root, *allocation).returncode == 2
    value = json.loads(record.read_text())
    value["status"] = "settled"
    record.write_text(json.dumps(value))
    assert cli(root, "record-settlement", "demo", "--record", record).returncode == 0
    result = cli(root, *allocation)
    assert result.returncode == 0, result.stderr
    assert "SYNTHETIC_PRIVATE_EVIDENCE" not in result.stdout + result.stderr
    assert cli(root, *allocation).returncode == 0


def test_real_managed_policy_still_requires_http_review(tmp_path):
    from elsewhere.harness_store import HarnessStore
    store = HarnessStore(tmp_path / "private")
    store.provision(ProjectPolicy(project_id="demo", charter="Synthetic managed charter", source_mode="managed",
                                  allow_unattended_managed=True))
    store.issue("demo", "agent", AGENT)
    with running(HarnessApp(store)) as origin:
        client = HarnessClient(origin, token_file(tmp_path))
        assert client.submit(envelope())["status"] == "pending_review"


def test_store_rechecks_rotation_between_http_auth_and_submit(real_store, tmp_path, monkeypatch):
    original = real_store.authenticate

    def rotating_auth(token):
        principal = original(token)
        real_store.issue("demo", "agent", secrets.token_urlsafe(48))
        return principal

    monkeypatch.setattr(real_store, "authenticate", rotating_auth)
    with running(HarnessApp(real_store)) as origin:
        client = HarnessClient(origin, token_file(tmp_path))
        with pytest.raises(HarnessClientError) as exc:
            client.submit(envelope())
        assert exc.value.status == 400
    assert real_store.runs("demo") == []


def test_actual_cli_server_default_loopback_and_sdk(real_store, tmp_path):
    root = tmp_path / "private"
    # Reserve a candidate port; startup checks below catch any bind race.
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-m", "elsewhere.harness_cli", "--root", str(root),
                                "serve", "--port", str(port)], cwd=REPO,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        origin = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 5
        ready = False
        while process.poll() is None and time.monotonic() < deadline:
            try:
                ready = request(origin, "GET", "/healthz")[0] == 200
                if ready:
                    break
            except OSError:
                pass
            time.sleep(0.02)
        assert ready, "CLI server did not become ready"
        client = HarnessClient(origin, token_file(tmp_path))
        assert client.observe()["project_id"] == "demo"
        assert client.submit(envelope())["status"] == "pending_review"
        assert request(origin, "POST", "/v3/approve", {})[0] == 404
    finally:
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
    assert AGENT not in stdout + stderr
    assert "Synthetic approved notebook" not in stdout + stderr
