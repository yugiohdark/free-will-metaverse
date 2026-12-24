"""Offline regressions for shared v3 intake, parser schemas and transactions."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from elsewhere import harness_api, harness_cli, harness_sdk, harness_store, platform_io
from elsewhere.harness_remote import Parser
from elsewhere.harness_types import HarnessError, ProjectPolicy


@pytest.mark.parametrize("argv, expected", [
    (["init"], {}),
    (["provision", "--policy", "policy.json"], {"policy": Path("policy.json")}),
    (["issue", "demo", "--role", "worker", "--stages", "build", "--token-file", "worker.token"],
     {"project_id": "demo", "role": "worker", "stages": ["build"], "token_file": Path("worker.token")}),
    (["review", "run", "--output", "review.json"], {"run_id": "run", "output": Path("review.json")}),
    (["approve", "run", "--digest", "digest"], {"run_id": "run", "digest": "digest"}),
    *[([name, "demo"], {"project_id": "demo"}) for name in ("status", "pause", "resume", "revoke")],
    (["retry", "run"], {"run_id": "run"}),
    (["reconcile", "run", "--result", "result.json"], {"result": Path("result.json")}),
    (["record-settlement", "demo", "--record", "record.json"], {"record": Path("record.json")}),
    (["allocate", "demo", "--source", "source", "--receipt-id", "receipt", "--amount-micro-usd", "100"],
     {"source": "source", "receipt_id": "receipt", "amount_micro_usd": 100}),
    (["reconcile-author", "demo", "request"], {"project_id": "demo", "request_id": "request"}),
    (["restore-source", "run", "--agent-token-file", "agent.token", "--request-id", "restore"],
     {"agent_token_file": Path("agent.token"), "request_id": "restore"}),
    (["reconcile-inbox", "demo", "--inbox", "inbox", "--policy", "policy.json"],
     {"inbox": Path("inbox"), "policy": Path("policy.json")}),
    (["serve"], {"host": "127.0.0.1", "port": 8765, "allow_public_bind": False}),
    (["worker", "--token-file", "worker.token", "--once"],
     {"token_file": Path("worker.token"), "once": True, "ticks": 1}),
])
def test_operator_command_schema(argv, expected):
    args = vars(harness_cli.parser().parse_args(argv))
    assert args["command"] == argv[0]
    assert all(args[key] == value for key, value in expected.items())


@pytest.mark.parametrize("argv", [
    ["issue", "demo", "--token-file", "token"],
    ["review", "run"], ["approve", "run"], ["reconcile", "run"],
    ["record-settlement", "demo"],
    ["restore-source", "run", "--agent-token-file", "token"],
    ["reconcile-inbox", "demo", "--inbox", "inbox"],
    ["worker", "--token-file", "token", "--once", "--ticks", "2"],
])
def test_required_options_and_exclusivity(argv, capsys):
    with pytest.raises(SystemExit) as error:
        harness_cli.parser().parse_args(argv)
    assert error.value.code == 2
    assert capsys.readouterr().err == "error: invalid arguments; use --help\n"


def test_remote_parser_uses_same_secret_safe_errors(capsys):
    with pytest.raises(SystemExit):
        Parser().parse_args(["--SYNTHETIC_PRIVATE_VALUE"])
    assert "SYNTHETIC_PRIVATE_VALUE" not in capsys.readouterr().err


def test_shared_wire_limits_and_artifacts():
    assert harness_api.JSON_LIMIT == harness_sdk.JSON_LIMIT == 2 * 1024 * 1024
    assert harness_store.MAX_ARTIFACT_BYTES == harness_api.ARTIFACT_LIMIT == 16 * 1024 * 1024
    assert harness_store.ARTIFACT_NAMES is harness_api.ARTIFACT_NAMES is harness_sdk.ARTIFACT_NAMES


@pytest.mark.parametrize("body", [b'{"nested":{"key":1,"key":2}}', b'{"number":NaN}', b'[]'])
def test_bounded_json_retains_strict_object_parsing(tmp_path, body):
    path = tmp_path / "data.json"
    path.write_bytes(body)
    with pytest.raises(ValueError):
        harness_cli._bounded_json(path)


@pytest.mark.parametrize("kind", ["symlink", "ancestor", "hardlink", "fifo", "oversized"])
def test_shared_file_intake_rejects_unsafe_inputs(tmp_path, kind):
    path = tmp_path / "data.json"
    path.write_bytes(b"{}")
    if kind == "symlink":
        other = tmp_path / "link"
        other.symlink_to(path)
        path = other
    elif kind == "ancestor":
        other = tmp_path / "directory-link"
        other.symlink_to(tmp_path, target_is_directory=True)
        path = other / path.name
    elif kind == "hardlink":
        os.link(path, tmp_path / "hard")
    elif kind == "fifo":
        path.unlink()
        os.mkfifo(path)
    else:
        path.write_bytes(b"x" * 33)
    with pytest.raises((ValueError, OSError)):
        harness_cli._bounded_json(path, 32)


def test_worker_config_permissions_checked_on_open_inode(tmp_path, monkeypatch):
    path = tmp_path / "worker.json"
    path.write_text("{}")
    path.chmod(0o600)
    original = platform_io.os.open

    def changed_mode(name, flags, *args, **kwargs):
        if Path(name).name == path.name:
            path.chmod(0o644)
        return original(name, flags, *args, **kwargs)

    monkeypatch.setattr(platform_io.os, "open", changed_mode)
    with pytest.raises(ValueError):
        harness_cli._worker_config(path)


def test_shared_intake_rejects_mutation_during_read(tmp_path, monkeypatch):
    path = tmp_path / "data.json"
    path.write_text("{}")
    original = platform_io.os.read

    def changed_contents(fd, size):
        data = original(fd, size)
        if data:
            path.write_text('{"changed": true}')
        return data

    monkeypatch.setattr(platform_io.os, "read", changed_contents)
    with pytest.raises(ValueError):
        harness_cli._bounded_json(path)


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt, OSError])
def test_transaction_context_rolls_back_all_exception_types(tmp_path, error):
    store = harness_store.HarnessStore(tmp_path / "store")
    store.provision(ProjectPolicy(project_id="demo", charter="Synthetic public fixture"))
    expected = HarnessError if error is OSError else error
    with pytest.raises(expected):
        with store._tx() as db:
            db.execute("UPDATE projects SET balance=123 WHERE id='demo'")
            raise error("synthetic")
    assert store.budget("demo")["balance_micro_usd"] == 0
    with store._tx() as db:
        db.execute("UPDATE projects SET balance=456 WHERE id='demo'")
    assert store.budget("demo")["balance_micro_usd"] == 456


def test_sdk_keeps_standard_library_only_import_graph():
    code = '''
import sys
from importlib.abc import MetaPathFinder
class NoFrameworks(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'pydantic', 'fastapi', 'uvicorn', 'boto3'}:
            raise ImportError('framework import forbidden')
sys.meta_path.insert(0, NoFrameworks())
from elsewhere.harness_sdk import HarnessClient
assert callable(HarnessClient)
'''
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
