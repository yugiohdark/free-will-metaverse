import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import pytest

from elsewhere.harness_author import author_once, reconcile_author, _journal
from elsewhere.harness_funding import FundingPolicy, reconcile_inbox
from elsewhere.harness_store import HarnessStore
from elsewhere.harness_types import ProjectPolicy, HarnessError


@pytest.fixture
def project(tmp_path):
    store = HarnessStore(tmp_path / "state")
    store.provision(ProjectPolicy(project_id="demo", charter="Create", source_mode="managed",
                                  allow_unattended_managed=True))
    token = secrets.token_urlsafe(32)
    store.issue("demo", "agent", token)
    return store, token


def test_pause_prevents_author_dispatch(project):
    store, token = project
    store.pause("demo")
    class Never:
        def request(self, context):
            pytest.fail("Paused author dispatched")
    assert author_once(store, "demo", token, Never())["code"] == "project_paused"


def test_crash_journal_blocks_new_author_until_operator_reconcile(project):
    store, token = project
    db = _journal(Path(store.root))
    db.execute("INSERT INTO attempts VALUES(?,?,NULL)", ("demo", "interrupted"))
    db.commit()
    db.close()
    assert author_once(store, "demo", token)["code"] == "author_reconciliation_required"
    assert reconcile_author(store, "demo", "interrupted")["code"] == "operator_reconciled_author"
    assert author_once(store, "demo", token)["status"] == "ready"


def test_funding_pending_dedupe_and_reversal(project, tmp_path):
    store, _ = project
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    policy = FundingPolicy(allowed_sources=["fixture"])
    record = {"receipt_id": "fixture-1", "source": "fixture", "amount_micro_usd": 1000000,
              "status": "pending", "evidence_reference": "synthetic fixture, no real money"}
    path = inbox / "record.json"
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    assert reconcile_inbox(store, "demo", inbox, policy)["pending_records"] == 1
    assert store.budget("demo")["balance_micro_usd"] == 0
    record["status"] = "settled"
    path.write_text(json.dumps(record))
    for _ in range(2):
        assert reconcile_inbox(store, "demo", inbox, policy)["settled_records"] == 1
    assert store.budget("demo")["balance_micro_usd"] == 1000000
    assert store.budget("demo")["daily_micro_usd"] == 1000000
    record["status"] = "reversed"
    path.write_text(json.dumps(record))
    assert reconcile_inbox(store, "demo", inbox, policy)["reversed_records"] == 1
    assert store.budget("demo")["paused"]
    assert store.budget("demo")["available_micro_usd"] == 0


def test_unapproved_funding_source_and_permissive_inbox(project, tmp_path):
    store, _ = project
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o700)
    record = {"receipt_id": "fixture-1", "source": "unapproved", "amount_micro_usd": 1000000,
              "status": "settled", "evidence_reference": "SYNTHETIC_PRIVATE_FINANCIAL_MARKER"}
    path = inbox / "record.json"
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    result = reconcile_inbox(store, "demo", inbox, FundingPolicy(allowed_sources=["fixture"]))
    assert result["rejected"] == 1
    assert "SYNTHETIC_PRIVATE_FINANCIAL_MARKER" not in json.dumps(result)
    assert store.budget("demo")["balance_micro_usd"] == 0
    inbox.chmod(0o755)
    with pytest.raises(HarnessError):
        reconcile_inbox(store, "demo", inbox, FundingPolicy(allowed_sources=["fixture"]))


def test_artifact_workspace_cannot_be_funding_inbox(project):
    store, _ = project
    with pytest.raises(HarnessError):
        reconcile_inbox(store, "demo", Path(store.root) / "artifacts", FundingPolicy(allowed_sources=["fixture"]))


def test_runner_rejects_cross_project_worker_before_any_authoring(project):
    from elsewhere.harness_run import cycle
    from elsewhere.harness_workers import WorkerConfig
    store, agent = project
    store.provision(ProjectPolicy(project_id="other", charter="Other project", source_mode="managed"))
    wrong_worker = secrets.token_urlsafe(32)
    store.issue("other", "worker", wrong_worker, ["build", "inspect"])
    with pytest.raises(HarnessError):
        cycle(store, "demo", agent, wrong_worker, WorkerConfig())
    assert store.runs("demo") == []
    assert store.runs("other") == []


def test_partial_playtest_retry_replaces_only_unaccepted_captures(tmp_path):
    from elsewhere.harness_author import DemoAuthor, AuthorContext
    from elsewhere.harness_types import STAGES, SourceBundle, SubmitRequest, StageResult
    store = HarnessStore(tmp_path / "state")
    store.provision(ProjectPolicy(project_id="demo", charter="Synthetic state-machine test", source_mode="managed",
                                  allow_unattended_managed=True, allow_remote=True,
                                  stages=["build", "inspect", "playtest", "stream"]))
    agent_token, worker_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    store.issue("demo", "agent", agent_token)
    store.issue("demo", "worker", worker_token, list(STAGES))
    agent, worker = store.authenticate(agent_token), store.authenticate(worker_token)
    bundle = SourceBundle.model_validate_json(DemoAuthor().generate(AuthorContext(
        project_id="demo", version=1, charter="Synthetic source")).text)
    run = store.submit(agent, SubmitRequest(request_id="capture-retry", expected_version=1, bundle=bundle), managed=True)
    job = store.claim(worker, ["build"])
    place = store.put_artifact(worker, run["run_id"], job["lease"], "place.rbxlx", b'<roblox version="4"/>')
    store.complete(worker, run["run_id"], job["lease"], StageResult(status="succeeded", evidence={"artifact": place, "backend": "rojo"}))
    job = store.claim(worker, ["inspect"])
    store.complete(worker, run["run_id"], job["lease"], StageResult(status="succeeded", evidence={
        "artifact_sha256": place["sha256"], "structural_verified": True, "gameplay_verified": False, "report": {}}))
    job = store.claim(worker, ["playtest"])
    store.put_artifact(worker, run["run_id"], job["lease"], "preview.png", b"synthetic-incomplete-preview")
    store.complete(worker, run["run_id"], job["lease"], StageResult(status="failed", code="capture_storage_failure"))
    store.retry(run["run_id"])
    job = store.claim(worker, ["playtest"])
    preview = store.put_artifact(worker, run["run_id"], job["lease"], "preview.png", b"synthetic-new-preview")
    recording = store.put_artifact(worker, run["run_id"], job["lease"], "recording.mp4", b"synthetic-recording")
    # Explicit synthetic trusted-worker attestation; NOT real engine evidence.
    store.complete(worker, run["run_id"], job["lease"], StageResult(status="succeeded", evidence={
        "artifact_sha256": place["sha256"], "engine_verified": True, "backend": "unit-test-runtime",
        "checks": [{"name": "transport_fixture", "passed": True}], "preview": preview, "recording": recording}))
    job = store.claim(worker, ["stream"])
    store.complete(worker, run["run_id"], job["lease"], StageResult(status="failed", code="synthetic_preflight_failure"))
    store.retry(run["run_id"])
    job = store.claim(worker, ["stream"])
    with pytest.raises(HarnessError, match="artifact_immutable"):
        store.put_artifact(worker, run["run_id"], job["lease"], "preview.png", b"cannot-replace-accepted-preview")
    assert store.get_artifact(worker, run["run_id"], "place.rbxlx") == b'<roblox version="4"/>'
    assert store.get_artifact(worker, run["run_id"], "preview.png") == b"synthetic-new-preview"


def test_real_http_remote_worker_and_managed_cycle_smoke():
    rojo = os.environ.get("ROJO_EXECUTABLE")
    if not rojo:
        pytest.skip("Set ROJO_EXECUTABLE for actual Rojo and HTTP lifecycle integration")
    result = subprocess.run([sys.executable, "scripts/harness_v3_smoke.py", "--rojo", rojo],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr
    evidence = json.loads(result.stdout)
    assert evidence["real_http_sdk_and_remote_worker"] == "passed"
    assert evidence["managed_synthetic_cycles_completed"] == 2
    assert evidence["external_platform_calls"] == 0
    assert evidence["gameplay_verified"] is False
