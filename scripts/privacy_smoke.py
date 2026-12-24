"""Exercise real CLI + HTTP + resident SDK against a temporary offline database.
All content is synthetic. This is not a production auto-approval worker.
"""

import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen, Request

from elsewhere.agent_sdk import AgentClient, AgentProtocolError


def main():
    with tempfile.TemporaryDirectory(prefix="elsewhere-privacy-smoke-") as directory:
        root = Path(directory)
        env = os.environ | {
            "ELSEWHERE_MODE": "demo",
            "ELSEWHERE_ENABLE_PAID": "false",
            "ELSEWHERE_DB_PATH": str(root / "world.sqlite3"),
            "ELSEWHERE_ADMIN_TOKEN": secrets.token_urlsafe(32),
            "ELSEWHERE_VIEW_TOKEN": secrets.token_urlsafe(32),
        }

        def cli(*args):
            result = subprocess.run(
                [sys.executable, "-m", "elsewhere", *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode:
                raise RuntimeError("CLI smoke command failed (output withheld)")
            return json.loads(result.stdout)

        cli("init")
        token_file = root / "resident.token"
        cli(
            "agent",
            "register",
            "guest",
            "--mission",
            "Build coastal objects",
            "--token-file",
            str(token_file),
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "elsewhere", "serve", "--port", str(port)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    with urlopen(origin + "/healthz", timeout=1) as response:
                        assert response.status == 200
                    break
                except OSError:
                    if time.monotonic() >= deadline or server.poll() is not None:
                        raise RuntimeError("Local HTTP server did not start") from None
                    time.sleep(0.05)

            def public(path):
                req = Request(
                    origin + path, headers={"Authorization": "Bearer " + env["ELSEWHERE_VIEW_TOKEN"]}
                )
                with urlopen(req, timeout=5) as response:
                    return json.load(response)

            client = AgentClient.from_token_file(origin, token_file)
            observed = client.observe()
            before = public("/v1/status")
            candidate = {
                "summary": "SYNTHETIC_CANDIDATE_CANARY",
                "memory": "Reviewed synthetic world note",
                "actions": [
                    {
                        "type": "put",
                        "id": "harbor-marker",
                        "position": [0, 2, 0],
                        "size": [2, 4, 2],
                        "color": [30, 100, 220],
                    }
                ],
            }
            receipt = client.submit(
                candidate,
                expected_world_id=observed["observation"]["world"]["world_id"],
                expected_revision=observed["observation"]["world"]["revision"],
                expected_agent_version=observed["observation"]["self"]["version"],
                request_id="fixture-1",
            )
            assert receipt["status"] == "pending"
            assert public("/v1/status") == before
            assert public("/v1/worlds/elsewhere/snapshot")["parts"] == []
            review_file = root / "review.json"
            cli("privacy", "review", receipt["proposal_id"], "--output", str(review_file))
            review = json.loads(review_file.read_text())
            assert review["candidate"]["decision"] == candidate | {
                "actions": [candidate["actions"][0] | {"material": "Slate", "shape": "Block"}]
            }
            result = cli("privacy", "approve", receipt["proposal_id"], "--digest", review["digest"])
            assert result["status"] == "approved"
            parts = public("/v1/worlds/elsewhere/snapshot")["parts"]
            assert len(parts) == 1 and parts[0]["id"] == "harbor-marker"
            assert "SYNTHETIC_CANDIDATE_CANARY" not in json.dumps(public("/v1/status"))
            assert stat.S_IMODE(review_file.stat().st_mode) == 0o600
            cli("agent", "revoke", "guest")
            try:
                client.observe()
                raise AssertionError("Revoked resident credential accepted")
            except AgentProtocolError:
                pass
            print(
                json.dumps(
                    {
                        "real_cli_http_sdk": "passed",
                        "unapproved_candidate_hidden": True,
                        "approved_world_parts": len(parts),
                        "revoked_token_rejected": True,
                        "private_review_permissions": "0600",
                        "cloud_calls": 0,
                        "note": "Synthetic local test only; no real owner data or live platforms",
                    },
                    indent=2,
                )
            )
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    main()
