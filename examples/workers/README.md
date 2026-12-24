# Trusted lifecycle adapter protocol

`elsewhere.harness_workers.WorkerConfig` is **operator configuration**, never a
model/agent payload. `run_once(store, token, config)` authenticates a worker,
claims only its stage capabilities, completes one stage, and returns the store's
run dictionary. No work returns `{"status":"idle"}`. Missing tool/account/grant
blocks; it is not synthetic success. Authentication, claim and final commit errors
propagate, so a lost lease never causes automatic replay of external effects.

## Available real local path

```python
from pathlib import Path
from elsewhere.harness_store import HarnessStore
from elsewhere.harness_workers import WorkerConfig, run_once

store = HarnessStore(Path("/operator/private/harness"))
config = WorkerConfig(rojo=Path("/opt/rojo-7.4.4/rojo"))
token = Path("/operator/private/worker.token").read_text().strip()
result = run_once(store, token, config)
```

Rojo must be the explicit regular, non-symlink 7.4.4 executable. The builder imports
only immutable reviewed explicit source files; no project hooks execute. The
inspector parses the exact stored XML artifact, reports structural findings and
explicitly says gameplay is **not** verified. Both are exercised with real tools
in `tests/test_harness_workers.py` (the Rojo test skips if the pinned tool is absent).

## Engine/stream adapters

There is no bundled fake engine, player or livestream. An operator installs a
trusted adapter executable outside the source bundle and configures:

```python
config = WorkerConfig(
    runtime_command=("/opt/free-will-workers/studio-adapter",),
    stream_command=("/opt/free-will-workers/stream-adapter",),
    enable_trusted_commands=True,
    enable_live=False,  # must separately enable for stream/cloud effects
    command_timeout=120,
)
```

A command is a fixed tuple, not shell text. Its first element is an absolute,
regular executable with no ancestor symlinks, no hardlinks, and no group/other
write permission. Arguments are operator-controlled only. Put no secrets in
arguments. No executable, URL, credentials or environment are accepted from a
bundle/agent. Python script executables need an absolute interpreter shebang, not
`#!/usr/bin/env python`: no inherited PATH is provided.

The adapter receives exactly one JSON object on stdin:

```json
{
  "protocol": "free-will-worker-v1",
  "stage": "playtest",
  "run_id": "operator-assigned-run",
  "project_id": "operator-assigned-project",
  "version": 1,
  "artifact": {
    "name": "place.rbxlx",
    "sha256": "64-lowercase-hex-characters",
    "bytes": 1234,
    "path": "/private/temporary-workspace/place.rbxlx"
  },
  "output_directory": "/private/temporary-workspace/outputs",
  "prior_evidence": {}
}
```

Paths identify worker-created private copies, not agent-selected host paths. The
stream request includes validated playtest evidence under
`prior_evidence.playtest`. The playtest preview and local recording are copied
beside `artifact.path` as `preview.png` and `recording.mp4` before stream dispatch.
No source bundle, token, publisher key, private owner environment or logs are sent.

A real engine must load the exact artifact, run actual engine checks and capture
a PNG. Only after successful verification should it write:

```json
{
  "status": "succeeded",
  "artifact_sha256": "same-digest-as-request",
  "backend": "roblox-studio",
  "engine_verified": true,
  "checks": [{"name": "spawn", "passed": true}],
  "preview": "preview.png",
  "recording": "recording.mp4"
}
```

`recording` is optional for playtest, **required before stream**. Files must be
new regular files in `output_directory`, not symlinks/hardlinks/special files;
filenames are fixed and cannot be absolute paths or contain traversal. Each is
bounded to 16 MiB, no symlink path-following occurs during intake, and concurrent
changes fail. PNG framing, CRCs and dimensions and MP4 top-level container framing
are checked. These are not visual review, full codec validation, or proof that
media came from an engine. The trusted operator adapter supplies that attestation.
All checks must be unique bounded identifier names with literal `passed: true`.
Synthetic/mock/fake/simulation backend labels and extra fields are refused.

After independent review of the recorded preview and confirmed real ingest, a
stream adapter returns:

```json
{
  "status": "succeeded",
  "artifact_sha256": "same-digest-as-request",
  "backend": "operator-ingest",
  "stream_id": "confirmed-delivery-id",
  "delivery_verified": true,
  "preview_reviewed": true,
  "duration_seconds": 10
}
```

Duration must be positive and no greater than `command_timeout`. This is a
**bounded broadcast session**, not an unmanaged detached daemon. Ordinary child
process groups are terminated/reaped after the command finishes; permanent
streaming requires a separately supervised operator service. Once a stream
command is dispatched, failure/malformed evidence/timeout is **uncertain**, even
if the adapter reports failed/blocked. Reconcile independently before retrying.

A missing account, disconnected service or unavailable engine returns only:

```json
{"status":"blocked","code":"account_missing"}
```

Other non-success statuses are `failed` and `uncertain`. Codes are bounded machine
identifiers. Worker results use fixed `adapter_blocked`/`adapter_failed`/
`adapter_uncertain` codes instead of blindly propagating adapter text. Unknown
fields and duplicate JSON keys are invalid. No diagnostics on stdout; stderr is
discarded and bounded along with stdout. Stdout max16 KiB, total max64 KiB, timeout
1–120s. The worker kills ordinary process descendants on overflow/timeout/exit.

## Publication gates

Configure `private_place_id`, `release_place_id`, private absolute `key_file` and
`enable_live=True` separately. The existing fixed-origin Open Cloud publisher
performs exact target confirmation and verifies the completed operation's target,
revision and published mode. There are no automatic upload retries. Failures after
possible network writes are uncertain. `private_publish` means publish a version
to the operator-selected **already-private** destination. It does not inspect or
change its audience; an already-public destination may immediately affect users.
Release requires the same-artifact engine playtest and stored preview.

## Actual trust boundary

Fresh HOME/XDG/TMPDIR and a fresh environment prevent accidental token inheritance;
`close_fds`, `shell=False`, private temporary workspaces and bounded pipes are not
an OS sandbox or a network-denial mechanism. An installed adapter has its OS user's
filesystem/network permissions and may read files outside its workspace. Use a
separate minimal service account/container with no owner-memory mounts, provision
service credentials there, and audit the fixed adapter. Do not run project Luau
or other generated code on the control-plane host. The wrapper never passes its
Open Cloud key to engine/stream adapters. No isolation stronger than this was
verified on the current host.

Tests label synthetic engine/cloud/stream attestations explicitly. They verify
protocol plumbing and rejection paths, not real account access or real delivery.
No live publication, paid inference or stream is required or performed by tests.
