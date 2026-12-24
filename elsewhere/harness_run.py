"""Integrated bounded author -> lifecycle worker loop, opt-in and local by default.

Use a dedicated private project and scoped agent/worker credentials. Starting this
runner neither grants platform access nor skips quarantine, budgets or missing
capabilities. External worker/infrastructure costs are not inference-ledger costs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

from .harness_author import AuthorSettings, BedrockAuthor, DemoAuthor, author_once
from .harness_types import HarnessError, FAILURE_STATUSES
from dataclasses import replace
from .harness_cli import _bounded_json, _worker_config
from .harness_sdk import read_token_file


def cycle(store, project_id, agent_token, worker_token, worker_config, *, provider=None):
    from .harness_workers import run_once

    agent_principal = store.authenticate(agent_token)
    worker_principal = store.authenticate(worker_token)
    if (agent_principal.get("role") != "agent" or worker_principal.get("role") != "worker"
            or agent_principal.get("project_id") != project_id
            or worker_principal.get("project_id") != project_id
            or agent_principal.get("version") != worker_principal.get("version")):
        raise HarnessError("Runner credentials must match the selected project and version")
    authored = author_once(store, project_id, agent_token, provider)
    steps = []
    # Finite stage drain; never retry failed/uncertain side effects automatically.
    for _ in range(len(store.policy(project_id).stages)):
        try:
            result = run_once(store, worker_token, worker_config)
        except HarnessError:
            steps.append({"status": "blocked", "code": "worker_authority_or_state_changed"})
            break
        # Only control-plane statuses are printed. Evidence and source stay private.
        summary = {key: result[key] for key in ("status", "stage", "code", "run_id") if key in result}
        steps.append(summary)
        if result.get("status") in {"idle", "blocked", "failed", "uncertain", "pending_review"}:
            break
    return {"author": authored, "worker_steps": steps,
            "runs": [{k: row[k] for k in ("run_id", "status", "stage") if k in row}
                     for row in store.runs(project_id)],
            "external_compute": "unmetered"}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid harness-run arguments; values suppressed. Use --help.\n")


def main(argv=None):
    from .harness_store import HarnessStore

    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--agent-token-file", required=True, type=Path)
    parser.add_argument("--worker-token-file", required=True, type=Path)
    parser.add_argument("--author-settings", type=Path,
                        help="Private JSON AuthorSettings; default explicitly synthetic demo")
    parser.add_argument("--worker-settings", type=Path,
                        help="Private operator-owned JSON WorkerConfig; no model-selected commands")
    parser.add_argument("--rojo", type=Path)
    parser.add_argument("--revenue-inbox", type=Path,
                        help="Owner-private inbox of upstream-verified settlement records; NOT agent output")
    parser.add_argument("--funding-policy", type=Path, help="Owner-private FundingPolicy JSON")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ticks", type=int, default=1)
    group.add_argument("--forever", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.ticks <= 1000 or not 5 <= args.interval <= 86400:
            raise HarnessError("Ticks/interval outside bounds")
        settings = AuthorSettings()
        if args.author_settings:
            settings = AuthorSettings.model_validate(_bounded_json(args.author_settings, 16384, private=True))
        provider = DemoAuthor() if settings.mode == "demo" else BedrockAuthor(settings)
        worker_config = _worker_config(args.worker_settings)
        if args.rojo:
            worker_config = replace(worker_config, rojo=args.rojo)
        agent_token = read_token_file(args.agent_token_file)
        worker_token = read_token_file(args.worker_token_file)
        store = HarnessStore(args.root)
        funding_policy = None
        if bool(args.revenue_inbox) != bool(args.funding_policy):
            raise HarnessError("Revenue inbox and funding policy must be configured together")
        if args.funding_policy:
            from .harness_funding import FundingPolicy, reconcile_inbox
            funding_policy = FundingPolicy.model_validate(_bounded_json(args.funding_policy, 16384, private=True))
        index = 0
        failed = False
        while args.forever or index < args.ticks:
            funding = None
            if funding_policy:
                funding = reconcile_inbox(store, args.project, args.revenue_inbox, funding_policy)
            result = cycle(store, args.project, agent_token, worker_token, worker_config, provider=provider)
            if funding is not None:
                result["funding"] = funding
            print(json.dumps(result), flush=True)
            failed |= any(item.get("status") in FAILURE_STATUSES
                          for item in [result["author"], *result["worker_steps"]])
            failed |= bool(funding and funding.get("rejected", 0))
            index += 1
            if args.forever or index < args.ticks:
                time.sleep(args.interval)
        return int(failed)
    except KeyboardInterrupt:
        print("Harness runner stopped; reconcile any in-flight platform operation privately.", file=sys.stderr)
        return 130
    except Exception:
        print("Harness runner blocked; check private configuration, permissions and project status. "
              "Details suppressed; no automatic mutation retry.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
