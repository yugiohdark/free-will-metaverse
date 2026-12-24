"""Local operator control plane: python -m elsewhere.harness_cli --help.

Credentials are generated into exclusive private files, never argv or stdout.
Review exports and all generated runtime data stay under the private store root.
Revoking does not recall an already-issued remote write. Runtime worker cost is
external/unmetered; project budgets currently constrain native codegen only.
"""
from __future__ import annotations

import argparse
from dataclasses import fields
import ipaddress
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from .harness_sdk import _read_file, read_token_file
from .harness_types import ProjectPolicy, Settlement, StageResult, STAGES, SourceBundle, SubmitRequest, FAILURE_STATUSES


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally prints unknown arguments, potentially including secrets.
        self.exit(2, "error: invalid arguments; use --help\n")


def _bounded_json(path, limit=2 * 1024 * 1024, *, private=False):
    from .harness_api import _json
    return _json(_read_file(path, limit, private=private))


def _private_output(root: Path, path: Path, data: bytes):
    """Exclusive private output under the root; refuse symlink path components."""
    root = root.absolute()
    path = path.absolute()
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise ValueError("output must be under private root") from None
    if not relative.parts or ".." in relative.parts:
        raise ValueError()
    current = root
    for component in relative.parts[:-1]:
        current /= component
        if current.is_symlink():
            raise ValueError()
        current.mkdir(mode=0o700, exist_ok=True)
        info = current.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
            raise ValueError()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def parser():
    p = _Parser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path.home() / ".local/share/free-will-harness", help="owner-private v3 runtime root")
    commands = p.add_subparsers(dest="command", required=True, parser_class=_Parser)

    def command(name, help, *positionals, **required):
        c = commands.add_parser(name, help=help)
        for field in positionals:
            c.add_argument(field)
        for field, options in required.items():
            c.add_argument("--" + field.replace("_", "-"), required=True,
                           **(options if isinstance(options, dict) else {"type": options}))
        return c

    command("init", "initialize private local store")
    command("provision", "create project from strict policy JSON; no funds granted", policy=Path)
    c = command("issue", "generate/rotate scoped credential into private file; never prints token", "project_id",
                role={"choices": ["agent", "worker"]},
                token_file={"type": Path, "help": "new file under --root; existing file is not overwritten"})
    c.add_argument("--stages", nargs="+", choices=STAGES, help="required explicit stage scope for workers only")
    command("review", "export immutable candidate privately for exact digest review", "run_id",
            output={"type": Path, "help": "new private JSON file under --root"})
    command("approve", "approve exact reviewed digest locally, never over HTTP", "run_id", digest=str)
    for name in ("status", "pause", "resume", "revoke"):
        command(name, "local operator project " + name, "project_id")
    command("retry", "retry blocked/failed stage; uncertain stages require reconcile", "run_id")
    command("reconcile", "resolve uncertain stage using independently verified result/evidence JSON",
            "run_id", result=Path)
    command("record-settlement", "import private authoritative monetary record, not a transfer or earnings claim",
            "project_id", record={"type": Path, "help": "strict Settlement JSON with stable source/receipt identity"})
    command("allocate", "allocate settled funds to native codegen; does not raise hard caps or pay worker costs",
            "project_id", source=str, receipt_id=str, amount_micro_usd=int)
    command("reconcile-author", "resolve an interrupted native author conservatively; never repeat inference",
            "project_id", "request_id")
    command("restore-source", "re-run a previously completed approved source through all current gates", "run_id",
            agent_token_file=Path, request_id={"help": "stable replay-safe restoration request ID"})
    command("reconcile-inbox", "reconcile upstream-verified settlement files under an operator funding policy",
            "project_id", inbox=Path, policy=Path)
    c = command("serve", "serve agent/worker-only API; remote binds require an external TLS proxy")
    c.add_argument("--host", default="127.0.0.1")
    c.add_argument("--port", type=int, default=8765)
    c.add_argument("--allow-public-bind", action="store_true", help="explicit grant: terminate TLS at trusted proxy; no request/header/body logs; do not expose plaintext port")
    c = command("worker", "run operator-trusted adapters; external/unmetered costs, no automatic service", token_file=Path)
    c.add_argument("--config", type=Path, help="private WorkerConfig JSON; live/command enablement defaults false")
    group = c.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true", help="one tick (default)")
    group.add_argument("--ticks", type=int, default=1, help="bounded count 1..1000, no automatic retries of uncertain work")
    return p


def _worker_config(path):
    from .harness_workers import WorkerConfig
    if path is None:
        return WorkerConfig()
    data = _bounded_json(path, 16384, private=True)
    if set(data) - {field.name for field in fields(WorkerConfig)}:
        raise ValueError()
    for key in ("rojo", "key_file"):
        if key in data and data[key] is not None:
            if not isinstance(data[key], str):
                raise ValueError()
            data[key] = Path(data[key])
    for key in ("runtime_command", "stream_command"):
        if key in data and data[key] is not None:
            value = data[key]
            if (not isinstance(value, list) or not 1 <= len(value) <= 32 or
                    any(not isinstance(item, str) or not item or len(item) > 4096 or "\x00" in item for item in value)):
                raise ValueError()
            data[key] = tuple(value)
    for key in ("enable_live", "enable_trusted_commands"):
        if key in data and type(data[key]) is not bool:
            raise ValueError()
    for key in ("private_place_id", "release_place_id"):
        if key in data and data[key] is not None and (not isinstance(data[key], str) or not data[key].isdigit()):
            raise ValueError()
    if "command_timeout" in data and (type(data["command_timeout"]) is not int or not 1 <= data["command_timeout"] <= 120):
        raise ValueError()
    return WorkerConfig(**data)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        from .harness_store import HarnessStore
        root = args.root.absolute()
        # Reject symlink roots/ancestors rather than exporting secrets through them.
        if any(part.is_symlink() for part in (root, *root.parents)):
            raise ValueError()
        store = HarnessStore(root)
        command = args.command
        output = {"status": "ok"}
        exit_code = 0
        if command == "init":
            pass
        elif command == "provision":
            store.provision(ProjectPolicy.model_validate(_bounded_json(args.policy)))
        elif command == "issue":
            if (args.role == "agent" and args.stages) or (args.role == "worker" and not args.stages):
                raise ValueError()
            token = secrets.token_urlsafe(48)
            _private_output(root, args.token_file, (token + "\n").encode())
            try:
                store.issue(args.project_id, args.role, token, capabilities=args.stages)
            except Exception:
                args.token_file.unlink(missing_ok=True)
                raise
            output = {"status": "issued", "project_id": args.project_id, "role": args.role}
        elif command == "review":
            review = store.review(args.run_id)
            _private_output(root, args.output, json.dumps(review, allow_nan=False, indent=2).encode())
            output = {"status": "exported"}
        elif command == "approve":
            store.approve(args.run_id, args.digest)
        elif command == "status":
            # Store status contract excludes source and credentials. Explicitly
            # retain only operational run fields, never evidence or candidate text.
            allowed = {"run_id", "project_id", "version", "status", "stage", "digest", "code"}
            output = {"runs": [{k: v for k, v in row.items() if k in allowed} for row in store.runs(args.project_id)],
                      "budget": store.budget(args.project_id), "worker_costs": "external/unmetered"}
        elif command in {"pause", "resume"}:
            store.pause(args.project_id, paused=command == "pause")
        elif command == "revoke":
            store.revoke(args.project_id)
            output["notice"] = "Already-issued remote work is not recalled."
        elif command == "retry":
            store.retry(args.run_id)
        elif command == "reconcile":
            store.reconcile(args.run_id, StageResult.model_validate(_bounded_json(args.result)))
        elif command == "record-settlement":
            store.record_settlement(args.project_id, Settlement.model_validate(_bounded_json(args.record)))
        elif command == "allocate":
            if args.amount_micro_usd <= 0:
                raise ValueError()
            store.allocate(args.project_id, args.source, args.receipt_id, args.amount_micro_usd)
        elif command == "reconcile-author":
            from .harness_author import reconcile_author
            output = reconcile_author(store, args.project_id, args.request_id)
        elif command == "restore-source":
            old = store.review(args.run_id)
            if old["status"] != "completed" or not old["approved"]:
                raise ValueError()
            principal = store.authenticate(read_token_file(args.agent_token_file))
            if principal["project_id"] != old["project_id"] or principal["role"] != "agent":
                raise ValueError()
            observed = store.observe(principal)
            candidate = store.submit(principal, SubmitRequest(request_id=args.request_id,
                expected_version=observed["version"], bundle=SourceBundle.model_validate(old["bundle"])))
            output = store.approve(candidate["run_id"], candidate["digest"])
        elif command == "reconcile-inbox":
            from .harness_funding import FundingPolicy, reconcile_inbox
            from .place_publish import _read_file
            policy = FundingPolicy.model_validate_json(_read_file(args.policy, 16384, private=True))
            output = reconcile_inbox(store, args.project_id, args.inbox, policy)
        elif command == "serve":
            loopback = args.host.lower() == "localhost"
            if not loopback:
                loopback = ipaddress.ip_address(args.host).is_loopback
            if (not loopback and not args.allow_public_bind) or not 1 <= args.port <= 65535:
                raise ValueError()
            import uvicorn
            from .harness_api import HarnessApp
            uvicorn.run(HarnessApp(store), host=args.host, port=args.port, access_log=False, log_level="critical",
                        server_header=False, timeout_keep_alive=5, limit_concurrency=32, h11_max_incomplete_event_size=16384)
            return 0
        elif command == "worker":
            if not 1 <= args.ticks <= 1000:
                raise ValueError()
            from .harness_workers import run_once
            config = _worker_config(args.config)
            counts = {}
            for _ in range(args.ticks):
                result = run_once(store, read_token_file(args.token_file), config)
                status = result.get("status", "unknown") if isinstance(result, dict) else "unknown"
                if status not in {"idle", "ready", "claimed", "completed", "succeeded", "failed", "blocked", "uncertain"}:
                    status = "other"
                counts[status] = counts.get(status, 0) + 1
            output = {"ticks": args.ticks, "statuses": counts, "worker_costs": "external/unmetered"}
            exit_code = int(bool(FAILURE_STATUSES.intersection(counts)))
        print(json.dumps(output, allow_nan=False, separators=(",", ":")))
        return exit_code
    except KeyboardInterrupt:
        print("error: interrupted; dispatched operations may still have effects", file=sys.stderr)
        return 130
    except Exception:
        print("error: operation rejected or failed; inspect private state before retrying", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
