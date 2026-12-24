"""Run capability-scoped lifecycle workers against a remote v3 coordinator.

The SDK works without a shared filesystem. Each adapter still needs its own
supported runtime: the shipped build/process adapters are Linux/POSIX workers.
No operator authority, raw agent context or funding controls are exposed here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .harness_sdk import HarnessClient
from .harness_types import STAGES


class RemoteWorkerStore:
    """Translate the local worker adapter interface to authenticated HTTP calls.

    The local principal is only a capability request; the server derives and
    rechecks the real identity and scopes on every call. Never grants authority.
    """
    def __init__(self, client: HarnessClient, capabilities: list[str]):
        if not capabilities or len(set(capabilities)) != len(capabilities) or any(s not in STAGES for s in capabilities):
            raise ValueError("Invalid requested worker capabilities")
        self.client = client
        self.capabilities = list(capabilities)

    def authenticate(self, token):
        return {"capabilities": self.capabilities}

    def claim(self, principal, stages):
        return self.client.claim(stages)

    def complete(self, principal, run_id, lease, result):
        return self.client.complete(run_id, lease, result.model_dump(mode="json"))

    def put_artifact(self, principal, run_id, lease, name, data):
        return self.client.put_artifact(run_id, lease, name, data)

    def get_artifact(self, principal, run_id, name):
        return self.client.get_artifact(run_id, name)


def run_remote_once(client, capabilities, config):
    from .harness_workers import run_once
    return run_once(RemoteWorkerStore(client, capabilities), "not-a-credential", config)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid remote-worker arguments; values suppressed. Use --help.\n")


def main(argv=None):
    from .harness_cli import _worker_config
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--stages", nargs="+", choices=STAGES, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--ticks", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.ticks <= 1000:
            raise ValueError()
        client = HarnessClient(args.origin, args.token_file)
        config = _worker_config(args.config)
        for _ in range(args.ticks):
            result = run_remote_once(client, args.stages, config)
            print(json.dumps({key: result[key] for key in ("status", "stage", "run_id", "code") if key in result}))
            if result.get("status") in {"idle", "blocked", "failed", "uncertain"}:
                break
        return 0
    except Exception:
        print("Remote worker failed or is blocked; no automatic retries. Reconcile uncertain operations.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
