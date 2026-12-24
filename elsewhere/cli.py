"""Operator CLI. No live side effects unless explicitly configured."""

import argparse
import json
import os
from pathlib import Path
import shutil
import secrets
import sqlite3
import sys
import time

from pydantic import ValidationError

from .config import Settings
from .engine import Engine
from .models import ResidentRegistration, PublicIdentity
from .store import Denied, Store


def parser():
    p = argparse.ArgumentParser(prog="elsewhere")
    subs = p.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "tick", "pause", "resume", "doctor"):
        subs.add_parser(name)
    serve = subs.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--allow-public", action="store_true")
    run = subs.add_parser("run")
    run.add_argument("--ticks", type=int, default=1)
    run.add_argument(
        "--forever", action="store_true", help="Explicitly run until interrupted, within configured caps"
    )
    credit = subs.add_parser("credit", help="Record operator-verified settled funds; does not move money")
    credit.add_argument("--receipt", required=True)
    credit.add_argument("--usd", type=float, required=True)
    credit.add_argument("--note", default="")
    agent = subs.add_parser("agent", help="Operator-only external resident credentials")
    agent_subs = agent.add_subparsers(dest="agent_command", required=True)
    register = agent_subs.add_parser("register")
    register.add_argument("id")
    register.add_argument("--world", default="elsewhere")
    register.add_argument("--mission", required=True)
    register.add_argument("--token-file", required=True, type=Path)
    issue = agent_subs.add_parser("issue", help="Issue/rotate credentials for an existing external resident")
    issue.add_argument("id")
    issue.add_argument("--token-file", required=True, type=Path)
    revoke = agent_subs.add_parser("revoke")
    revoke.add_argument("id")
    privacy = subs.add_parser(
        "privacy", help="Local operator declassification controls; never give these to a model"
    )
    ps = privacy.add_subparsers(dest="privacy_command", required=True)
    ps.add_parser("list")
    review = ps.add_parser("review")
    review.add_argument("id")
    review.add_argument("--output", type=Path, required=True)
    approve = ps.add_parser("approve")
    approve.add_argument("id")
    approve.add_argument(
        "--digest",
        required=True,
        help="Exact digest from the private review export; all content becomes public-eligible",
    )
    reject = ps.add_parser("reject")
    reject.add_argument("id")
    purge = ps.add_parser("purge")
    purge.add_argument("--older-than-hours", type=int, default=24)
    revoke_profile = ps.add_parser("revoke-profile")
    revoke_profile.add_argument("agent_id")
    profile = ps.add_parser("stage-profile")
    profile.add_argument("agent_id")
    profile.add_argument("--file", type=Path, required=True)
    export = ps.add_parser("export-public")
    export.add_argument("agent_id")
    export.add_argument("--output", type=Path, required=True)
    backup = subs.add_parser("backup")
    backup.add_argument("output", type=Path)
    return p


def emit(value):
    print(json.dumps(value, indent=2))


def private_json_file(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(value, handle, indent=2)


def main():
    args = parser().parse_args()
    os.umask(0o077)
    try:
        config = Settings()
        if args.command == "doctor":
            import importlib.util

            emit(
                {
                    "mode": config.mode,
                    "paid_enabled": config.enable_paid,
                    "model_configured": bool(config.model_id),
                    "aws_region": config.aws_region,
                    "admin_api_enabled": bool(config.admin_token.get_secret_value()),
                    "viewer_auth_enabled": bool(config.view_token.get_secret_value()),
                    "ffmpeg_on_path": bool(shutil.which("ffmpeg")),
                    "bundled_ffmpeg_installed": importlib.util.find_spec("imageio_ffmpeg") is not None,
                    "playwright_installed": importlib.util.find_spec("playwright") is not None,
                    "cloud_access_verified": False,
                    "note": "Local checks only. Bedrock, Roblox, YouTube require separate activation.",
                }
            )
            return
        store = Store(config)
        if args.command == "init":
            emit({"database": str(config.db_path), "mode": config.mode, "paid_calls": False})
        elif args.command == "status":
            emit(store.status())
        elif args.command in ("pause", "resume"):
            store.pause(args.command == "pause")
            emit({"paused": args.command == "pause"})
        elif args.command == "credit":
            emit({"added": store.credit(args.receipt, args.usd, args.note), "money_transferred": False})
        elif args.command == "agent":
            if args.agent_command == "revoke":
                store.issue_external(args.id, None)
                emit({"agent_id": args.id, "revoked": True})
            else:
                token = secrets.token_urlsafe(32)
                args.token_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # Exclusive create: never overwrite an existing credential or follow a symlink.
                with args.token_file.open("x") as handle:
                    handle.write(token + "\n")
                args.token_file.chmod(0o600)
                try:
                    if args.agent_command == "register":
                        registration = ResidentRegistration(
                            id=args.id, world_id=args.world, mission=args.mission
                        )
                        store.register_external(registration, token)
                    else:
                        store.issue_external(args.id, token)
                except BaseException:
                    args.token_file.unlink(missing_ok=True)
                    raise
                emit(
                    {
                        "agent_id": args.id,
                        "credential_file": str(args.token_file),
                        "compute_accounting": "external_unmetered",
                        "note": "Give this file only to the trusted agent runner, not its model prompt",
                    }
                )
        elif args.command == "privacy":
            cmd = args.privacy_command
            if cmd == "list":
                emit(store.list_proposals())
            elif cmd == "stage-profile":
                with args.file.open(encoding="utf-8") as handle:
                    content = handle.read(8193)
                if len(content.encode()) > 8192:
                    raise Denied("Profile file exceeds 8192 bytes; bulk memory imports are not supported")
                emit(store.stage_profile(args.agent_id, PublicIdentity.model_validate_json(content)))
            elif cmd == "review":
                private_json_file(args.output, store.review_proposal(args.id))
                emit(
                    {
                        "review_saved": str(args.output),
                        "warning": "Potentially sensitive candidate; inspect privately, never on stream",
                    }
                )
            elif cmd == "approve":
                emit(store.approve_proposal(args.id, args.digest))
            elif cmd == "reject":
                emit(store.reject_proposal(args.id))
            elif cmd == "purge":
                emit({"expired_payloads": store.expire_proposals(args.older_than_hours)})
            elif cmd == "revoke-profile":
                emit(store.revoke_profile(args.agent_id))
            elif cmd == "export-public":
                private_json_file(args.output, store.public_export(args.agent_id))
                emit({"public_export_saved": str(args.output), "trust": "untrusted_public_world_data"})
        elif args.command == "backup":
            if args.output.exists():
                raise Denied("Backup destination already exists")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with store.connect() as source:
                destination = sqlite3.connect(args.output)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            args.output.chmod(0o600)
            emit({"backup": str(args.output)})
        elif args.command == "tick":
            emit(Engine(store).tick())
        elif args.command == "run":
            if args.ticks < 1:
                raise Denied("--ticks must be positive")
            engine = Engine(store)
            done = 0
            while args.forever or done < args.ticks:
                try:
                    emit(engine.tick())
                except Denied as exc:
                    if not args.forever:
                        raise
                    emit({"waiting": str(exc)})
                done += 1
                if args.forever or done < args.ticks:
                    time.sleep(config.tick_seconds)
        elif args.command == "serve":
            if args.host not in ("localhost", "127.0.0.1", "::1"):
                if (
                    not args.allow_public
                    or not config.admin_token.get_secret_value()
                    or not config.view_token.get_secret_value()
                ):
                    raise Denied(
                        "Non-loopback binding requires --allow-public and strong admin/view tokens. Put HTTPS in front."
                    )
            import uvicorn
            from .api import create_app

            uvicorn.run(create_app(config), host=args.host, port=args.port, access_log=False)
    except (Denied, ValidationError, UnicodeError) as exc:
        message = (
            str(exc)
            if isinstance(exc, Denied)
            else "Invalid configuration/input; check field constraints (secrets redacted)"
        )
        print(json.dumps({"error": message}), file=sys.stderr)
        sys.exit(2)
    except OSError:
        print(
            json.dumps(
                {
                    "error": "Local file operation failed; check permissions and existing credential/backup files"
                }
            ),
            file=sys.stderr,
        )
        sys.exit(2)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
