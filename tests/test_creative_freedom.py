"""V3 keeps artistic decisions in source, not in an enforced demo template."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import pytest

from elsewhere.harness_author import AuthorContext, AuthorSettings, BedrockAuthor, SYSTEM
from elsewhere.harness_store import HarnessStore
from elsewhere.harness_types import ProjectPolicy, SourceBundle, SubmitRequest
from elsewhere.harness_workers import WorkerConfig, run_once


@pytest.mark.parametrize("theme", [
    "A silent abstract sculpture without avatars or a floor",
    "A melancholy nocturnal city with unconventional physics",
    "A satirical interactive poem: 星々 / étoiles / stars",
    "A surreal horror maze in monochrome",
])
def test_creative_text_roundtrips_without_style_filter(tmp_path, theme):
    store = HarnessStore(tmp_path / "state")
    store.provision(ProjectPolicy(project_id="art", charter=theme, source_mode="managed",
                                  allow_unattended_managed=True))
    token = secrets.token_urlsafe(32)
    store.issue("art", "agent", token)
    bundle = SourceBundle(project={"name": theme, "tree": {"$className": "DataModel"}},
                          summary=theme, notebook=theme)
    receipt = store.submit(store.authenticate(token), SubmitRequest(
        request_id="one", expected_version=1, bundle=bundle), managed=True)
    review = store.review(receipt["run_id"])
    assert theme in json.dumps(review, ensure_ascii=False)
    assert bundle.files == {}


def test_prompt_has_no_demo_design_mandate():
    assert "Choose your own goals, themes, mechanics" in SYSTEM
    assert "Include a floor and spawn" not in SYSTEM
    assert "Keep the game small" not in SYSTEM
    assert "Static works need no scripts" in SYSTEM
    settings = AuthorSettings(mode="bedrock", enable_paid=True, model_id="synthetic-fixture",
                              input_usd_per_million=1.0, output_usd_per_million=1.0,
                              max_output_tokens=16384)
    provider = BedrockAuthor(settings, client=object())
    request = provider.request(AuthorContext(project_id="art", version=1, charter="Unconventional art"))
    assert "toolConfig" not in request
    assert settings.max_output_tokens == 16384


def test_scriptless_art_builds_without_floor_or_spawn(tmp_path):
    rojo = os.environ.get("ROJO_EXECUTABLE")
    if not rojo:
        pytest.skip("Explicit Rojo executable required for real build")
    store = HarnessStore(tmp_path / "state")
    store.provision(ProjectPolicy(project_id="art", charter="Abstract sculpture", source_mode="managed",
                                  allow_unattended_managed=True))
    agent, worker = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    store.issue("art", "agent", agent)
    store.issue("art", "worker", worker, ["build", "inspect"])
    bundle = SourceBundle(project={"name": "Abstract", "tree": {"$className": "DataModel",
        "Workspace": {"$className": "Workspace", "Sculpture": {"$className": "Part",
            "$properties": {"Anchored": True, "Size": [2, 7, 2], "Position": [0, 3, 0]}}}}},
        summary="Static sculpture with no mandatory game template")
    receipt = store.submit(store.authenticate(agent), SubmitRequest(
        request_id="sculpture", expected_version=1, bundle=bundle), managed=True)
    config = WorkerConfig(rojo=Path(rojo))
    assert run_once(store, worker, config)["stage"] == "inspect"
    assert run_once(store, worker, config)["status"] == "completed"
    artifact = store.get_artifact(store.authenticate(worker), receipt["run_id"], "place.rbxlx")
    assert b'SpawnLocation' not in artifact
    assert b'Sculpture' in artifact
    assert b'<Item class="Script"' not in artifact


def test_python_module_reports_invalid_cli_exit():
    result = subprocess.run([sys.executable, "-m", "elsewhere", "invalid-command"],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "invalid-command" not in result.stderr


def test_runner_reuses_strict_configuration_before_authoring(tmp_path, monkeypatch):
    from elsewhere import harness_run
    settings = tmp_path / "worker.json"
    settings.write_text('{"enable_live": "yes"}')
    settings.chmod(0o600)
    called = []
    monkeypatch.setattr(harness_run, "cycle", lambda *a, **k: called.append(True))
    assert harness_run.main(["--root", str(tmp_path / "state"), "--project", "art",
        "--agent-token-file", str(tmp_path / "missing-agent.token"),
        "--worker-token-file", str(tmp_path / "missing-worker.token"),
        "--worker-settings", str(settings)]) == 1
    assert not called
