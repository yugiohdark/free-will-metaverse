"""Offline authority tests; remote attestations below are fake trusted fixtures.

These fixtures exercise evidence enforcement, not actual engine/cloud delivery.
"""
import concurrent.futures
import json
import os
from pathlib import Path
import sqlite3
import threading

import pytest
from pydantic import ValidationError

from elsewhere.harness_store import HarnessStore
from elsewhere.harness_types import HarnessError, ProjectPolicy, SourceBundle, StageResult, SubmitRequest, Settlement, STAGES

AGENT = "agent-test-token-" + "a" * 40
WORKER = "worker-test-token-" + "w" * 40


def bundle(notebook="approved public notebook"):
    return SourceBundle(project={"name": "Fixture", "tree": {"$className": "DataModel", "Script": {"$path": "main.server.lua"}}},
                        files={"main.server.lua": "print('public fixture')"}, summary="Public test fixture", notebook=notebook)


def request(key="request-one", version=1, **kwargs):
    return SubmitRequest(request_id=key, expected_version=version, bundle=bundle(**kwargs))


def setup(tmp_path, **policy):
    store = HarnessStore(tmp_path / "store")
    store.provision(ProjectPolicy(project_id="alpha", charter="Public charter", **policy))
    agent = store.issue("alpha", "agent", AGENT)
    worker = store.issue("alpha", "worker", WORKER)
    return store, agent, worker


@pytest.fixture
def env(tmp_path):
    return setup(tmp_path)


def approved(store, agent, key="request-one"):
    run = store.submit(agent, request(key))
    return store.approve(run["run_id"], run["digest"])


def claim(store, worker, stage="build"):
    job = store.claim(worker, [stage])
    assert job is not None
    return job


def complete_build(store, worker, job):
    artifact = store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b'<roblox version="4"></roblox>')
    result = StageResult(status="succeeded", evidence={"artifact": artifact, "backend": "rojo"})
    return store.complete(worker, job["run_id"], job["lease"], result), artifact


def complete_inspect(store, worker, artifact):
    job = claim(store, worker, "inspect")
    return store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={
        "artifact_sha256": artifact["sha256"], "structural_verified": True, "gameplay_verified": False,
        "report": {"fixture": "fake trusted structural report"}}))


def fund(store, amount=1000, receipt="receipt-one", project="alpha"):
    receipt = Settlement(source="manual", receipt_id=receipt, amount_micro_usd=amount, status="settled", evidence_reference="private-fixture-reference")
    store.record_settlement(project, receipt)
    return store.allocate(project, receipt.source, receipt.receipt_id, amount)


def test_private_files_digests_persistence(env):
    store, agent, worker = env
    assert os.stat(store.root).st_mode & 0o777 == 0o700
    assert os.stat(store.db_path).st_mode & 0o777 == 0o600
    assert store.authenticate(AGENT) == agent
    assert store.authenticate(WORKER) == worker
    assert AGENT.encode() not in store.db_path.read_bytes()
    restored = HarnessStore(store.root)
    assert restored.authenticate(AGENT) == agent
    assert restored.policy("alpha").charter == "Public charter"
    with pytest.raises(HarnessError, match="project_exists"):
        store.provision(ProjectPolicy(project_id="alpha", charter="duplicate"))


def test_strict_shared_types(env):
    store, agent, worker = env
    with pytest.raises(HarnessError, match="invalid_schema"):
        store.submit(agent, request().model_dump())
    with pytest.raises(HarnessError, match="invalid_schema"):
        store.submit(agent, SubmitRequest.model_construct(request_id="x", expected_version=True, bundle=bundle()))
    with pytest.raises(ValidationError):
        SourceBundle(project={}, files={"../secret.lua": "secret"}, summary="bad")
    with pytest.raises(ValidationError):
        StageResult(status="succeeded", evidence={"nonfinite": float("inf")})
    with pytest.raises(ValidationError):
        ProjectPolicy(project_id="bad", charter="bad", stages=["build", "inspect", "release"], allow_remote=True)
    with pytest.raises(ValidationError):
        SubmitRequest(request_id="x", expected_version=1, bundle=bundle(), managed=True)


def test_quarantine_replay_scope_and_observation(env):
    store, agent, worker = env
    run = store.submit(agent, request(notebook="QUARANTINE-CANARY"))
    assert run["status"] == "pending_review"
    assert store.claim(worker, ["build"]) is None
    observation = store.observe(agent)
    assert observation["protocol"] == "free-will-harness-v3"
    assert observation["source"] is None
    assert "QUARANTINE-CANARY" not in json.dumps(observation)
    assert AGENT not in json.dumps(observation)
    assert store.submit(agent, request(notebook="QUARANTINE-CANARY")) == run
    with pytest.raises(HarnessError, match="request_conflict"):
        store.submit(agent, request(notebook="changed"))
    review = store.review(run["run_id"])
    assert review["bundle"]["notebook"] == "QUARANTINE-CANARY"
    with pytest.raises(HarnessError, match="digest_mismatch"):
        store.approve(run["run_id"], "0" * 64)
    ready = store.approve(run["run_id"], run["digest"])
    assert ready["status"] == "ready"
    assert store.approve(run["run_id"], run["digest"]) == ready
    assert store.observe(agent)["notebook"] == "QUARANTINE-CANARY"
    assert "bundle" not in store.runs("alpha")[0]


@pytest.mark.parametrize("mode,unattended,managed,expected", [
    ("external", False, False, "pending_review"), ("external", True, True, "pending_review"),
    ("managed", False, True, "pending_review"), ("managed", True, False, "pending_review"),
    ("managed", True, True, "ready")])
def test_native_only_unattended(tmp_path, mode, unattended, managed, expected):
    store, agent, _ = setup(tmp_path, source_mode=mode, allow_unattended_managed=unattended)
    assert store.submit(agent, request(), managed=managed)["status"] == expected


def test_complete_local_chain_and_exact_replay(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    assert job["prior_evidence"] == {}
    state, artifact = complete_build(store, worker, job)
    assert state["status"] == "ready" and state["stage"] == "inspect"
    same = StageResult(status="succeeded", evidence={"artifact": artifact, "backend": "rojo"})
    assert store.complete(worker, job["run_id"], job["lease"], same) == state
    with pytest.raises(HarnessError, match="completion_conflict"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="failed"))
    done = complete_inspect(store, worker, artifact)
    assert done["status"] == "completed"
    assert store.claim(worker, list(STAGES)) is None
    assert store.get_artifact(worker, job["run_id"], "place.rbxlx").startswith(b"<roblox")
    assert "fake trusted structural report" not in json.dumps(store.observe(agent))


def test_role_and_capability_boundaries(env):
    store, agent, worker = env
    for callback in (lambda: store.claim(agent, ["build"]), lambda: store.observe(worker), lambda: store.submit(worker, request())):
        with pytest.raises(HarnessError, match="unauthorized"):
            callback()
    with pytest.raises(HarnessError, match="unauthorized"):
        store.observe({**agent, "role": "worker"})
    with pytest.raises(HarnessError, match="invalid_capabilities"):
        store.issue("alpha", "agent", "z" * 40, ["build"])
    for token in ("short", " " * 40):
        with pytest.raises(HarnessError, match="invalid_credential"):
            store.issue("alpha", "worker", token)
    with pytest.raises(HarnessError, match="credential_reuse"):
        store.issue("alpha", "worker", AGENT)
    limited = store.issue("alpha", "worker", "limited-worker" * 4, ["inspect"])
    with pytest.raises(HarnessError, match="capability_denied"):
        store.claim(limited, ["build"])
    assert store.claim(limited, ["inspect"]) is None


def test_rotation_revokes_cached_principals_and_fences_claims(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    new = store.issue("alpha", "worker", "new-worker-token" * 4)
    with pytest.raises(HarnessError, match="unauthorized"):
        store.authenticate(WORKER)
    with pytest.raises(HarnessError, match="unauthorized"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="blocked"))
    with pytest.raises(HarnessError, match="stale_lease"):
        store.put_artifact(new, job["run_id"], job["lease"], "place.rbxlx", b"new")
    assert store.runs("alpha")[0]["status"] == "uncertain"
    assert store.claim(new, ["build"]) is None
    store.issue("alpha", "agent", "new-agent-token" * 4)
    with pytest.raises(HarnessError, match="unauthorized"):
        store.submit(agent, request("second"))


def test_project_revoke_current_version_and_approval(env):
    store, agent, worker = env
    pending = store.submit(agent, request())
    revoked = store.revoke("alpha")
    assert revoked["version"] == 2
    with pytest.raises(HarnessError, match="inactive_run"):
        store.approve(pending["run_id"], pending["digest"])
    with pytest.raises(HarnessError, match="unauthorized"):
        store.observe(agent)
    new = store.issue("alpha", "agent", "new-agent-token" * 4)
    with pytest.raises(HarnessError, match="project_paused"):
        store.submit(new, request("second", 2))
    store.pause("alpha", False)
    with pytest.raises(HarnessError, match="stale_version"):
        store.submit(new, request("second", 1))
    assert store.submit(new, request("second", 2))["version"] == 2
    assert store.observe(new)["source"] is None


def test_pause_allows_recording_inflight_outcome_but_not_new_work(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    store.pause("alpha")
    for call in (lambda: store.submit(agent, request("second")), lambda: store.claim(worker, ["build"]),
                 lambda: store.reserve("alpha", "r", 0, 0)):
        with pytest.raises(HarnessError, match="project_paused"):
            call()
    assert complete_build(store, worker, job)[0]["stage"] == "inspect"
    store.pause("alpha", False)
    assert claim(store, worker, "inspect")


def test_cross_project_reads_mutations_and_credentials(env):
    store, agent, worker = env
    store.provision(ProjectPolicy(project_id="beta", charter="Second"))
    other = store.issue("beta", "worker", "other-worker" * 4)
    approved(store, agent)
    job = claim(store, worker)
    artifact = store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"fixture")
    for call in (lambda: store.get_artifact(other, job["run_id"], "place.rbxlx"),
                 lambda: store.put_artifact(other, job["run_id"], job["lease"], "place.rbxlx", b"fixture"),
                 lambda: store.complete(other, job["run_id"], job["lease"], StageResult(status="blocked"))):
        with pytest.raises(HarnessError, match="unauthorized"):
            call()
    assert store.claim(other, ["build"]) is None
    with pytest.raises(HarnessError, match="credential_reuse"):
        store.issue("beta", "worker", WORKER)
    assert artifact["bytes"] == 7


def test_lease_expiry_is_uncertain_and_not_retryable(env, monkeypatch):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    monkeypatch.setattr("elsewhere.harness_store.time.time", lambda: job["lease_until"] + 1)
    with pytest.raises(HarnessError, match="stale_lease"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded"))
    assert store.claim(worker, ["build"]) is None
    assert store.runs("alpha")[0]["status"] == "uncertain"
    with pytest.raises(HarnessError, match="retry_requires"):
        store.retry(job["run_id"])
    with pytest.raises(HarnessError, match="build_artifact_required"):
        store.reconcile(job["run_id"], StageResult(status="succeeded"))
    store.reconcile(job["run_id"], StageResult(status="failed", code="operator_checked_no_effect"))
    store.retry(job["run_id"])
    next_job = claim(store, worker)
    assert next_job["lease"] != job["lease"]
    with pytest.raises(HarnessError, match="stale_lease"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"stale")


def test_uncertain_reconcile_success_uses_identical_evidence_gate(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    artifact = store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"fixture")
    store.complete(worker, job["run_id"], job["lease"], StageResult(status="uncertain"))
    with pytest.raises(HarnessError, match="build_evidence_required"):
        store.reconcile(job["run_id"], StageResult(status="succeeded", evidence={"artifact": artifact}))
    assert store.reconcile(job["run_id"], StageResult(status="succeeded", evidence={"artifact": artifact, "backend": "rojo"}))["stage"] == "inspect"


@pytest.mark.parametrize("halt", ["blocked", "failed"])
def test_retry_repeats_only_failed_stage(env, halt):
    store, agent, worker = env
    approved(store, agent)
    _, artifact = complete_build(store, worker, claim(store, worker))
    job = claim(store, worker, "inspect")
    store.complete(worker, job["run_id"], job["lease"], StageResult(status=halt))
    assert store.claim(worker, ["inspect"]) is None
    assert store.retry(job["run_id"])["stage"] == "inspect"
    assert complete_inspect(store, worker, artifact)["status"] == "completed"
    with pytest.raises(HarnessError, match="retry_requires"):
        store.retry(job["run_id"])


def test_immutable_artifact_names_sizes_stage_and_evidence(env, monkeypatch):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    for name in ("../place.rbxlx", "/tmp/file", "nested/place.rbxlx", "place.rbxlx\x00"):
        with pytest.raises(HarnessError, match="artifact_name"):
            store.put_artifact(worker, job["run_id"], job["lease"], name, b"x")
    with pytest.raises(HarnessError, match="artifact_stage"):
        store.put_artifact(worker, job["run_id"], job["lease"], "preview.png", b"x")
    with pytest.raises(HarnessError, match="artifact_size"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"")
    monkeypatch.setattr("elsewhere.harness_store.MAX_ARTIFACT_BYTES", 4)
    with pytest.raises(HarnessError, match="artifact_size"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"12345")
    artifact = store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"1234")
    assert store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"1234") == artifact
    with pytest.raises(HarnessError, match="artifact_immutable"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"5678")
    bad = dict(artifact, sha256="0" * 64)
    with pytest.raises(HarnessError, match="build_evidence_required"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={"artifact": bad, "backend": "rojo"}))
    assert store.runs("alpha")[0]["status"] == "claimed"


def test_artifact_integrity_corruption_detected(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    complete_build(store, worker, job)
    with sqlite3.connect(store.db_path) as db:
        db.execute("UPDATE artifacts SET data=?", (b"corruption",))
    with pytest.raises(HarnessError, match="artifact_integrity"):
        store.get_artifact(worker, job["run_id"], "place.rbxlx")


def test_storage_symlinks_and_hardlinks_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    with pytest.raises(HarnessError, match="unsafe_store_path"):
        HarnessStore(alias / "nested")
    root = tmp_path / "unsafe"
    root.mkdir()
    target = tmp_path / "file"
    target.write_text("do not touch")
    (root / "harness.sqlite3").symlink_to(target)
    with pytest.raises(HarnessError, match="unsafe_store_path"):
        HarnessStore(root)
    (root / "harness.sqlite3").unlink()
    os.link(target, root / "harness.sqlite3")
    with pytest.raises(HarnessError, match="unsafe_store_path"):
        HarnessStore(root)
    assert target.read_text() == "do not touch"


def test_cycle_and_pending_caps(tmp_path):
    store, agent, worker = setup(tmp_path, max_pending=1, max_cycles_per_day=2)
    first = store.submit(agent, request())
    with pytest.raises(HarnessError, match="cycle_cap"):
        store.submit(agent, request("second"))
    store.approve(first["run_id"], first["digest"])
    _, artifact = complete_build(store, worker, claim(store, worker))
    complete_inspect(store, worker, artifact)
    store.submit(agent, request("second"))
    with pytest.raises(HarnessError, match="cycle_cap"):
        store.submit(agent, request("third"))
    assert store.submit(agent, request("second"))["status"] == "pending_review"


def test_concurrent_submit_and_claim_are_exactly_once(env):
    store, agent, worker = env
    barrier = threading.Barrier(8)
    def submit(_):
        local = HarnessStore(store.root)
        barrier.wait()
        return local.submit(agent, request())
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(submit, range(8)))
    assert len({r["run_id"] for r in results}) == 1
    assert len(store.runs("alpha")) == 1
    store.approve(results[0]["run_id"], results[0]["digest"])
    def acquire(_):
        return HarnessStore(store.root).claim(worker, ["build"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        jobs = list(pool.map(acquire, range(8)))
    assert sum(j is not None for j in jobs) == 1


def test_budget_prepaid_caps_and_idempotent_reservation(tmp_path):
    store, _, _ = setup(tmp_path, daily_tokens=100, daily_micro_usd=1000)
    assert store.budget("alpha")["available_micro_usd"] == 0
    with pytest.raises(HarnessError, match="budget_exceeded"):
        store.reserve("alpha", "first", 1, 1)
    fund(store, 2000)
    assert store.budget("alpha")["available_micro_usd"] == 1000
    reservation = store.reserve("alpha", "first", 60, 600)
    assert store.reserve("alpha", "first", 60, 600) == reservation
    with pytest.raises(HarnessError, match="reservation_conflict"):
        store.reserve("alpha", "first", 61, 600)
    for tokens, money in ((41, 1), (1, 401)):
        with pytest.raises(HarnessError, match="budget_exceeded"):
            store.reserve("alpha", "second", tokens, money)
    settled = store.settle(reservation, 30, 300)
    assert store.settle(reservation, 30, 300) == settled
    assert store.settle(reservation) == settled
    with pytest.raises(HarnessError, match="settlement_conflict"):
        store.settle(reservation, 1, 1)
    budget = store.budget("alpha")
    assert budget["used_tokens"] == 30 and budget["used_micro_usd"] == 300
    assert budget["available_micro_usd"] == 700 and budget["available_tokens"] == 70
    assert budget["balance_micro_usd"] == 1700
    assert budget["external_compute"] == "external/unmetered"


def test_concurrent_reservations_never_overspend(env):
    store, _, _ = env
    fund(store, 100)
    def reserve(i):
        try:
            return HarnessStore(store.root).reserve("alpha", f"r-{i}", 1, 30)
        except HarnessError as e:
            assert str(e) == "budget_exceeded"
            return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(reserve, range(12)))
    assert sum(i is not None for i in ids) == 3
    assert store.budget("alpha")["reserved_micro_usd"] == 90
    assert store.budget("alpha")["available_micro_usd"] == 10


def test_unknown_usage_conservatively_charged(env):
    store, _, _ = env
    fund(store)
    rid = store.reserve("alpha", "uncertain", 25, 100)
    result = store.settle(rid)
    assert result["tokens"] == 25 and result["micro_usd"] == 100 and result["uncertain"]
    with pytest.raises(HarnessError, match="settlement_conflict"):
        store.settle(rid, 0, 0)
    assert store.budget("alpha")["balance_micro_usd"] == 900


def test_overusage_pauses_and_preserves_actual_debt(env):
    store, _, _ = env
    fund(store, 100)
    rid = store.reserve("alpha", "r", 5, 50)
    result = store.settle(rid, 10, 150)
    assert result["over_reservation"]
    budget = store.budget("alpha")
    assert budget["paused"] and budget["debt_micro_usd"] == 50
    assert budget["balance_micro_usd"] == 0 and budget["used_micro_usd"] == 150
    with pytest.raises(HarnessError, match="project_paused"):
        store.reserve("alpha", "next", 0, 0)
    fund(store, 200, "debt-payment")
    budget = store.budget("alpha")
    assert budget["debt_micro_usd"] == 0 and budget["balance_micro_usd"] == 150 and budget["paused"]


def test_utc_rollover_keeps_outstanding_reservations(env, monkeypatch):
    store, _, _ = env
    fund(store, 100)
    monkeypatch.setattr("elsewhere.harness_store._day", lambda: "2030-01-01")
    rid = store.reserve("alpha", "day-one", 10, 80)
    monkeypatch.setattr("elsewhere.harness_store._day", lambda: "2030-01-02")
    budget = store.budget("alpha")
    assert budget["reserved_micro_usd"] == 0 and budget["outstanding_micro_usd"] == 80
    assert budget["available_micro_usd"] == 20
    store.settle(rid)
    assert store.budget("alpha")["used_micro_usd"] == 0
    assert store.budget("alpha")["balance_micro_usd"] == 20


def test_receipts_global_identity_pending_transitions_and_allocation(env):
    store, _, _ = env
    store.provision(ProjectPolicy(project_id="beta", charter="second"))
    record = Settlement(source="manual", receipt_id="r", amount_micro_usd=100, status="pending", evidence_reference="private-ref")
    original = store.record_settlement("alpha", record)
    assert store.record_settlement("alpha", record) == original
    with pytest.raises(HarnessError, match="settled_receipt_required"):
        store.allocate("alpha", "manual", "r", 100)
    with pytest.raises(HarnessError, match="receipt_conflict"):
        store.record_settlement("beta", record)
    with pytest.raises(HarnessError, match="receipt_conflict"):
        store.record_settlement("alpha", record.model_copy(update={"amount_micro_usd": 200}))
    settled = record.model_copy(update={"status": "settled", "evidence_reference": "settlement-reference"})
    store.record_settlement("alpha", settled)
    with pytest.raises(HarnessError, match="allocation_exceeds_receipt"):
        store.allocate("alpha", "manual", "r", 101)
    first = store.allocate("alpha", "manual", "r", 80)
    assert store.allocate("alpha", "manual", "r", 80) == first
    with pytest.raises(HarnessError, match="allocation_conflict"):
        store.allocate("alpha", "manual", "r", 100)
    assert store.budget("alpha")["balance_micro_usd"] == 80
    assert store.budget("alpha")["daily_micro_usd"] == 1000000
    with pytest.raises(HarnessError, match="receipt_transition"):
        store.record_settlement("alpha", record)


@pytest.mark.parametrize("spent,remaining,debt", [(0, 0, 0), (60, 0, 60)])
def test_reversal_removes_credit_or_records_debt(env, spent, remaining, debt):
    store, agent, _ = env
    fund(store, 100)
    if spent:
        store.settle(store.reserve("alpha", "spent", 1, spent), 1, spent)
    reversal = Settlement(source="manual", receipt_id="receipt-one", amount_micro_usd=100,
                          status="reversed", evidence_reference="operator-reversal")
    store.record_settlement("alpha", reversal)
    store.record_settlement("alpha", reversal)
    budget = store.budget("alpha")
    assert budget["paused"] and budget["balance_micro_usd"] == remaining and budget["debt_micro_usd"] == debt
    with pytest.raises(HarnessError, match="settled_receipt_required"):
        store.allocate("alpha", "manual", "receipt-one", 100)
    observation = json.dumps(store.observe(agent))
    assert "operator-reversal" not in observation and "private-fixture-reference" not in observation


@pytest.mark.parametrize("value", [True, -1, 1.5, "2", 10**16])
def test_integer_money_validation(env, value):
    store, _, _ = env
    with pytest.raises(HarnessError, match="invalid_integer"):
        store.reserve("alpha", "r", 1, value)


def test_full_stage_chain_with_fake_trusted_attestations(tmp_path):
    store, agent, worker = setup(tmp_path, stages=list(STAGES), allow_remote=True)
    approved(store, agent)
    _, artifact = complete_build(store, worker, claim(store, worker))
    complete_inspect(store, worker, artifact)
    job = claim(store, worker, "private_publish")
    remote = {"artifact_sha256": artifact["sha256"], "place_id": "123", "revision_id": "fixture-revision-1",
              "published": True, "operation_verified": True}
    with pytest.raises(HarnessError, match="publish_evidence_required"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={"artifact_sha256": artifact["sha256"]}))
    with pytest.raises(HarnessError, match="remote_evidence_required"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={**remote, "synthetic": True}))
    store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=remote))
    job = claim(store, worker, "playtest")
    preview = store.put_artifact(worker, job["run_id"], job["lease"], "preview.png", b"FAKE TRUSTED PNG FIXTURE")
    recording = store.put_artifact(worker, job["run_id"], job["lease"], "recording.mp4", b"FAKE TRUSTED MP4 FIXTURE")
    play = {"artifact_sha256": artifact["sha256"], "engine_verified": True, "backend": "trusted-test-worker",
            "checks": [{"name": "fixture-check", "passed": True}], "preview": preview, "recording": recording}
    for bad in ({**play, "artifact_sha256": "wrong"}, {**play, "engine_verified": 1}, {**play, "checks": []}, {**play, "preview": {}}):
        with pytest.raises(HarnessError):
            store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=bad))
    store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=play))
    job = claim(store, worker, "release")
    assert job["prior_evidence"]["playtest"] == play
    store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=remote))
    job = claim(store, worker, "stream")
    stream = {"artifact_sha256": artifact["sha256"], "backend": "trusted-test-worker", "stream_id": "fixture-stream",
              "delivery_verified": True, "preview_reviewed": True, "duration_seconds": 5}
    with pytest.raises(HarnessError, match="stream_evidence_required"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={**stream, "delivery_verified": False}))
    store.put_artifact(worker, job["run_id"], job["lease"], "recording.mp4", b"FAKE TRUSTED MP4 FIXTURE")
    assert store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=stream))["status"] == "completed"
    assert "fixture-revision" not in json.dumps(store.observe(agent))


def test_evidence_limit_and_inspect_truth_types(env):
    store, agent, worker = env
    approved(store, agent)
    _, artifact = complete_build(store, worker, claim(store, worker))
    job = claim(store, worker, "inspect")
    invalid = StageResult.model_construct(status="succeeded", code="ok", evidence={"private": "x" * 17000})
    with pytest.raises(HarnessError, match="invalid_schema"):
        store.complete(worker, job["run_id"], job["lease"], invalid)
    evidence = {"artifact_sha256": artifact["sha256"], "structural_verified": 1, "gameplay_verified": False, "report": {}}
    with pytest.raises(HarnessError, match="inspect_evidence_required"):
        store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence=evidence))


def test_cross_project_approval_digests_bind_scope(env):
    store, agent, _ = env
    store.provision(ProjectPolicy(project_id="beta", charter="Other scope"))
    other = store.issue("beta", "agent", "other-agent-token" * 4)
    first = store.submit(agent, request())
    second = store.submit(other, request())
    assert first["digest"] != second["digest"]
    with pytest.raises(HarnessError, match="digest_mismatch"):
        store.approve(second["run_id"], first["digest"])


def test_nonascii_credentials_leases_and_digests_are_sanitized(env):
    store, agent, worker = env
    with pytest.raises(HarnessError, match="invalid_credential"):
        store.authenticate("\ud800" * 40)
    run = store.submit(agent, request())
    with pytest.raises(HarnessError, match="digest_mismatch"):
        store.approve(run["run_id"], "\u2603" * 64)
    store.approve(run["run_id"], run["digest"])
    job = claim(store, worker)
    with pytest.raises(HarnessError, match="stale_lease"):
        store.put_artifact(worker, job["run_id"], "\u2603" * 40, "place.rbxlx", b"data")


def _process_reserve(root, key):
    try:
        return HarnessStore(Path(root)).reserve("alpha", key, 1, 40)
    except HarnessError as exc:
        return str(exc)


def test_cross_process_sqlite_budget_atomicity(env):
    store, _, _ = env
    fund(store, 100)
    with concurrent.futures.ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_process_reserve, [str(store.root)] * 8, [f"process-{i}" for i in range(8)]))
    assert results.count("budget_exceeded") == 6
    assert store.budget("alpha")["reserved_micro_usd"] == 80


def test_concurrent_allocation_settlement_and_artifact_replay(env):
    store, agent, worker = env
    record = Settlement(source="manual", receipt_id="race", amount_micro_usd=100,
                        status="settled", evidence_reference="private-receipt")
    store.record_settlement("alpha", record)
    def allocate(_):
        return HarnessStore(store.root).allocate("alpha", "manual", "race", 100)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        credits = list(pool.map(allocate, range(8)))
    assert all(c == credits[0] for c in credits)
    assert store.budget("alpha")["balance_micro_usd"] == 100
    rid = store.reserve("alpha", "settlement-race", 5, 40)
    def settle(_):
        return HarnessStore(store.root).settle(rid, 3, 20)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        charges = list(pool.map(settle, range(8)))
    assert all(c == charges[0] for c in charges)
    assert store.budget("alpha")["balance_micro_usd"] == 80
    approved(store, agent)
    job = claim(store, worker)
    def artifact(_):
        return HarnessStore(store.root).put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"fixture")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        outputs = list(pool.map(artifact, range(8)))
    assert all(o == outputs[0] for o in outputs)


def test_revocation_between_authentication_and_mutation_is_rechecked(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    authenticated = threading.Event()
    revoked = threading.Event()
    def stale_worker():
        cached = HarnessStore(store.root).authenticate(WORKER)
        authenticated.set()
        assert revoked.wait(5)
        with pytest.raises(HarnessError, match="unauthorized"):
            HarnessStore(store.root).complete(cached, job["run_id"], job["lease"], StageResult(status="blocked"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(stale_worker)
        assert authenticated.wait(5)
        HarnessStore(store.root).revoke("alpha")
        revoked.set()
        future.result(timeout=5)
    assert store.runs("alpha")[0]["status"] == "uncertain"


def test_artifact_aggregate_limit_and_stale_writes(env, monkeypatch):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    monkeypatch.setattr("elsewhere.harness_store.MAX_RUN_BYTES", 4)
    with pytest.raises(HarnessError, match="artifact_total_size"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"12345")
    monkeypatch.setattr("elsewhere.harness_store.MAX_RUN_BYTES", 64 * 1024 * 1024)
    complete_build(store, worker, job)
    with pytest.raises(HarnessError, match="stale_lease"):
        store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"12345")


def test_observation_status_history_is_bounded(tmp_path):
    store, agent, worker = setup(tmp_path, max_cycles_per_day=60, max_pending=60)
    for i in range(55):
        store.submit(agent, request(f"bounded-{i}", notebook="PRIVATE-PENDING-CANARY"))
    view = store.observe(agent)
    assert len(view["runs"]) == 50
    assert "PRIVATE-PENDING-CANARY" not in json.dumps(view)
    assert len(store.runs("alpha")) == 55


def test_synthetic_playtest_and_failed_checks_cannot_gate_release(tmp_path):
    store, agent, worker = setup(tmp_path, stages=["build", "inspect", "playtest", "release"], allow_remote=True)
    approved(store, agent)
    _, artifact = complete_build(store, worker, claim(store, worker))
    complete_inspect(store, worker, artifact)
    job = claim(store, worker, "playtest")
    preview = store.put_artifact(worker, job["run_id"], job["lease"], "preview.png", b"fixture")
    evidence = {"artifact_sha256": artifact["sha256"], "engine_verified": True,
                "backend": "trusted-engine", "checks": [{"name": "start", "passed": True}], "preview": preview}
    for change in ({"synthetic": True}, {"backend": "synthetic-engine"}, {"checks": [{"name": "start", "passed": False}]},
                   {"checks": [{"name": "start", "passed": True}] * 2}, {"recording": {"name": "recording.mp4"}}):
        with pytest.raises(HarnessError):
            store.complete(worker, job["run_id"], job["lease"], StageResult(status="succeeded", evidence={**evidence, **change}))
    assert store.claim(worker, ["release"]) is None


def test_transaction_error_does_not_partially_rotate_credential(env):
    store, agent, worker = env
    approved(store, agent)
    job = claim(store, worker)
    with pytest.raises(HarnessError, match="credential_reuse"):
        store.issue("alpha", "worker", AGENT)
    assert store.authenticate(WORKER) == worker
    assert store.runs("alpha")[0]["status"] == "claimed"
    complete_build(store, worker, job)


def test_revoked_inflight_reconciliation_records_outcome_without_advancing(env):
    store, agent, worker = env
    approved(store, agent)
    pending = store.submit(agent, request("pending-two"))
    job = claim(store, worker)
    artifact = store.put_artifact(worker, job["run_id"], job["lease"], "place.rbxlx", b"private-fixture")
    store.revoke("alpha")
    assert store.review(pending["run_id"])["status"] == "cancelled"
    result = StageResult(status="succeeded", evidence={"artifact": artifact, "backend": "rojo"})
    reconciled = store.reconcile(job["run_id"], result)
    assert reconciled["status"] == "cancelled" and reconciled["stage"] == "build"
    with pytest.raises(HarnessError, match="inactive_run"):
        store.retry(job["run_id"])
    new_agent = store.issue("alpha", "agent", "new-agent-credential" * 3)
    new_worker = store.issue("alpha", "worker", "new-worker-credential" * 3)
    store.pause("alpha", False)
    assert store.claim(new_worker, ["inspect"]) is None
    assert store.observe(new_agent)["source"] is None
    assert store.submit(new_agent, request("new-version", version=2))["status"] == "pending_review"
