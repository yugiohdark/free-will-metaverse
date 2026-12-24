"""Shell exit codes reflect lifecycle outcomes, not merely successful JSON output."""
import json
import secrets
import subprocess
import sys

import pytest

from elsewhere import harness_cli, harness_remote, harness_run, harness_workers
from elsewhere.harness_store import HarnessStore
from elsewhere.harness_types import ProjectPolicy


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "state"
    store = HarnessStore(root)
    store.provision(ProjectPolicy(project_id="demo", charter="Synthetic exit-code fixture",
                                  source_mode="managed", allow_unattended_managed=True))
    paths = {}
    for role in ("agent", "worker"):
        token = secrets.token_urlsafe(32)
        store.issue("demo", role, token, ["build", "inspect"] if role == "worker" else None)
        path = root / (role + ".token")
        path.write_text(token)
        path.chmod(0o600)
        paths[role] = str(path)
    args = ["--root", str(root), "--project", "demo", "--agent-token-file", paths["agent"],
            "--worker-token-file", paths["worker"]]
    return store, paths, args


@pytest.mark.parametrize("status", ["blocked", "failed", "uncertain", "idle", "ready", "completed", "pending_review"])
@pytest.mark.parametrize("entrypoint", ["runner", "local", "remote"])
def test_outcome_exit_contract(project, monkeypatch, status, entrypoint):
    store, paths, args = project
    result = {"status": status}
    expected = int(status in {"blocked", "failed", "uncertain"})
    if entrypoint == "runner":
        monkeypatch.setattr(harness_run, "cycle", lambda *a, **k: {
            "author": {"status": "ready"}, "worker_steps": [result]})
        assert harness_run.main(args) == expected
    elif entrypoint == "local":
        monkeypatch.setattr(harness_workers, "run_once", lambda *a: result)
        assert harness_cli.main(["--root", str(store.root), "worker", "--token-file", paths["worker"]]) == expected
    else:
        monkeypatch.setattr(harness_remote, "run_remote_once", lambda *a: result)
        assert harness_remote.main(["--origin", "http://127.0.0.1:1", "--token-file", paths["worker"],
                                    "--stages", "build"]) == expected


@pytest.mark.parametrize("status", ["blocked", "failed", "uncertain"])
def test_author_failure_and_later_success_do_not_exit_zero(project, monkeypatch, status):
    _, _, args = project
    results = iter([{"author": {"status": status}, "worker_steps": []},
                    {"author": {"status": "ready"}, "worker_steps": [{"status": "completed"}]}])
    monkeypatch.setattr(harness_run, "cycle", lambda *a, **k: next(results))
    monkeypatch.setattr(harness_run.time, "sleep", lambda seconds: None)
    assert harness_run.main([*args, "--ticks", "2"]) == 1


def test_local_worker_keeps_earlier_failure(project, monkeypatch):
    store, paths, _ = project
    results = iter([{"status": "failed"}, {"status": "idle"}])
    monkeypatch.setattr(harness_workers, "run_once", lambda *a: next(results))
    assert harness_cli.main(["--root", str(store.root), "worker", "--token-file", paths["worker"],
                             "--ticks", "2"]) == 1


def test_forever_mode_reports_blocked_and_remains_interruptible(project, monkeypatch):
    _, _, args = project
    calls = []

    def cycle(*a, **k):
        calls.append(True)
        return {"author": {"status": "blocked"}, "worker_steps": []}

    def interrupt(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(harness_run, "cycle", cycle)
    monkeypatch.setattr(harness_run.time, "sleep", interrupt)
    assert harness_run.main([*args, "--forever"]) == 130
    assert calls == [True]


def test_real_runner_and_local_worker_subprocesses_fail_for_missing_builder(project):
    store, paths, args = project
    run = subprocess.run([sys.executable, "-m", "elsewhere.harness_run", *args],
                         capture_output=True, text=True, timeout=15)
    assert run.returncode == 1
    report = json.loads(run.stdout)
    assert report["worker_steps"][0]["status"] == "blocked"
    store.retry(store.runs("demo")[0]["run_id"])
    worker = subprocess.run([sys.executable, "-m", "elsewhere.harness_cli", "--root", str(store.root),
                             "worker", "--token-file", paths["worker"]],
                            capture_output=True, text=True, timeout=15)
    assert worker.returncode == 1
    assert json.loads(worker.stdout)["statuses"] == {"blocked": 1}
