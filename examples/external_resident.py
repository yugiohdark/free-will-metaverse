"""One external resident turn using any agent's JSON decision file.

This is a transport adapter, NOT a model or a claim of autonomous generation.
The decision file may be produced by any framework/local model/tool-using agent.
"""

import argparse
import json
from pathlib import Path
import uuid

from elsewhere.agent_sdk import AgentClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8765")
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--decision-file", type=Path, required=True)
    parser.add_argument(
        "--request-file",
        type=Path,
        required=True,
        help="Private persisted envelope: reusing it safely retries an uncertain submission",
    )
    args = parser.parse_args()
    client = AgentClient.from_token_file(args.origin, args.token_file)
    if args.request_file.exists():
        envelope = json.loads(args.request_file.read_text())
    else:
        observation = client.observe()
        if observation["paused"]:
            raise SystemExit("Harness is paused; no submission attempted")
        envelope = {
            "request_id": uuid.uuid4().hex,
            "expected_revision": observation["observation"]["world"]["revision"],
            "expected_world_id": observation["observation"]["world"]["world_id"],
            "expected_agent_version": observation["observation"]["self"]["version"],
            "decision": json.loads(args.decision_file.read_text()),
        }
        args.request_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # The notebook may be private; create the envelope with private permissions.
        import os

        fd = os.open(args.request_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(envelope, handle)
    result = client.submit(
        envelope["decision"],
        expected_revision=envelope["expected_revision"],
        expected_world_id=envelope["expected_world_id"],
        expected_agent_version=envelope["expected_agent_version"],
        request_id=envelope["request_id"],
    )
    print(json.dumps(result))  # canonical public action captions only


if __name__ == "__main__":
    main()
