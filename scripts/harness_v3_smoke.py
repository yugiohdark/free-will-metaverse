"""Real local HTTP/SDK + remote-worker + Rojo + revenue-ledger smoke test.

All identities, money records and creative source are synthetic fixtures. Real
local networking/build/storage are exercised; no Roblox/provider/stream/payout
call is made. Never present these receipts as actual revenue or gameplay proof.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

import uvicorn

from elsewhere.harness_api import HarnessApp
from elsewhere.harness_author import AuthorContext, DemoAuthor
from elsewhere.harness_funding import FundingPolicy, reconcile_inbox
from elsewhere.harness_remote import run_remote_once
from elsewhere.harness_run import cycle
from elsewhere.harness_sdk import HarnessClient
from elsewhere.harness_store import HarnessStore
from elsewhere.harness_types import ProjectPolicy, SourceBundle
from elsewhere.harness_workers import WorkerConfig


def secret_file(root, name, value):
    path = root / name
    path.write_text(value)
    path.chmod(0o600)
    return path


def run_smoke(rojo: Path):
    with tempfile.TemporaryDirectory(prefix="harness-v3-smoke-") as temporary:
        root = Path(temporary) / "state"
        store = HarnessStore(root)
        store.provision(ProjectPolicy(project_id="external-demo", charter="Synthetic transport example",
                                      stages=["build", "inspect", "private_publish"], allow_remote=True))
        agent_token, worker_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        store.issue("external-demo", "agent", agent_token)
        store.issue("external-demo", "worker", worker_token, ["build", "inspect", "private_publish"])
        agent_file = secret_file(root, "agent.token", agent_token)
        worker_file = secret_file(root, "worker.token", worker_token)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(HarnessApp(store), access_log=False, log_level="critical"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Local API did not become ready")
                time.sleep(0.02)
            agent = HarnessClient(f"http://127.0.0.1:{port}", agent_file)
            worker = HarnessClient(f"http://127.0.0.1:{port}", worker_file)
            observation = agent.observe()
            bundle = SourceBundle.model_validate_json(DemoAuthor().generate(
                AuthorContext(project_id="external-demo", version=1, charter="Synthetic fixture")).text)
            envelope = {"request_id": "synthetic-smoke-1", "expected_version": observation["version"],
                        "bundle": bundle.model_dump(mode="json")}
            receipt = agent.submit(envelope)
            assert receipt["status"] == "pending_review"
            assert agent.submit(envelope)["run_id"] == receipt["run_id"]
            assert agent.observe()["source"] is None
            assert worker.claim(["build"]) is None
            review_file = root / "review.json"
            cli = [sys.executable, "-m", "elsewhere.harness_cli", "--root", str(root)]
            subprocess.run(cli + ["review", receipt["run_id"], "--output", str(review_file)],
                           check=True, capture_output=True, timeout=15)
            reviewed = json.loads(review_file.read_text())
            subprocess.run(cli + ["approve", receipt["run_id"], "--digest", reviewed["digest"]],
                           check=True, capture_output=True, timeout=15)
            config = WorkerConfig(rojo=rojo)
            first = run_remote_once(worker, ["build", "inspect", "private_publish"], config)
            assert first["stage"] == "inspect"
            second = run_remote_once(worker, ["build", "inspect", "private_publish"], config)
            assert second["stage"] == "private_publish"
            blocked = run_remote_once(worker, ["build", "inspect", "private_publish"], config)
            assert blocked["status"] == "blocked"
            artifact = worker.get_artifact(receipt["run_id"], "place.rbxlx")
            assert b"SyntheticDemoMarker" in artifact
            assert agent_token.encode() not in artifact and worker_token.encode() not in artifact
            store.issue("external-demo", "agent", secrets.token_urlsafe(32))
            try:
                agent.observe()
                raise AssertionError("Revoked agent credential remained valid")
            except Exception as exc:
                assert getattr(exc, "status", None) == 401
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            sock.close()
            assert not thread.is_alive()

        store.provision(ProjectPolicy(project_id="managed-demo", charter="Create a small original world",
                                      source_mode="managed", allow_unattended_managed=True))
        native, local_worker = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        store.issue("managed-demo", "agent", native)
        store.issue("managed-demo", "worker", local_worker, ["build", "inspect"])
        for _ in range(2):
            result = cycle(store, "managed-demo", native, local_worker, WorkerConfig(rojo=rojo))
            assert all(row["status"] == "completed" for row in result["runs"])
        assert len(store.runs("managed-demo")) == 2

        inbox = Path(temporary) / "settlements"
        inbox.mkdir(mode=0o700)
        policy = FundingPolicy(allowed_sources=["synthetic-fixture"], allocation_basis_points=5000)
        record = {"receipt_id": "fixture-001", "source": "synthetic-fixture", "amount_micro_usd": 1000000,
                  "status": "pending", "evidence_reference": "synthetic record; no money transferred"}
        receipt_file = secret_file(inbox, "receipt.json", json.dumps(record))
        reconcile_inbox(store, "managed-demo", inbox, policy)
        assert store.budget("managed-demo")["balance_micro_usd"] == 0
        record["status"] = "settled"
        receipt_file.write_text(json.dumps(record))
        reconcile_inbox(store, "managed-demo", inbox, policy)
        reconcile_inbox(store, "managed-demo", inbox, policy)
        assert store.budget("managed-demo")["balance_micro_usd"] == 500000
        reservation = store.reserve("managed-demo", "synthetic-spend", 10, 100000)
        store.settle(reservation, 10, 100000)
        record["status"] = "reversed"
        receipt_file.write_text(json.dumps(record))
        reconcile_inbox(store, "managed-demo", inbox, policy)
        budget = store.budget("managed-demo")
        assert budget["paused"] and budget["available_micro_usd"] == 0
        restored = HarnessStore(root)
        assert len(restored.runs("managed-demo")) == 2
        assert restored.budget("managed-demo")["paused"]
        return {"real_http_sdk_and_remote_worker": "passed", "external_quarantine_and_cli_approval": "passed",
                "real_rojo_artifact_bytes": len(artifact), "managed_synthetic_cycles_completed": 2,
                "unconfigured_live_stage": "blocked", "credential_rotation": "passed",
                "synthetic_settlement_pending_dedup_reversal": "passed", "persistent_restart": "passed",
                "external_platform_calls": 0, "paid_inference_calls": 0, "money_transferred": False,
                "gameplay_verified": False, "synthetic_content_and_financial_fixtures": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rojo", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run_smoke(args.rojo), indent=2))


if __name__ == "__main__":
    main()
