# Integrated harness v3: operate the whole workflow

Version 0.4.0 contains one source-authoring lifecycle control plane. The earlier geometry demo, dashboard, resident API and snapshot bridge have been removed. There is no legacy migration or compatibility layer; use a v3 project/store. Previous source remains in Git.

## What is implemented

- Persistent projects, versioned public charters, approved source/notebooks, immutable artifacts and stage evidence.
- Framework-neutral agent and worker HTTP/JSON interfaces plus a standard-library SDK. No shared filesystem is required between coordinator and workers.
- External source quarantine with exact-content local approval. An external request cannot enable the managed/unattended path.
- Native fresh-context authoring: explicitly synthetic offline provider, or paid-opt-in Bedrock source generation. The model emits complete bounded source data; it has no host shell, owner memory, general network tools or secrets. Source is compiled by a fixed trusted builder and executed only by the separate Roblox runtime.
- Ordered jobs: **build → inspect → private_publish → playtest → release → stream**. Projects choose a subset; build/inspect are required, and release/stream require same-artifact engine evidence. Missing capabilities become blocked jobs, not simulated results.
- Atomic claims, credential/lease fencing, immutable artifact digests, pause/revoke, uncertain-outcome recovery, replay-safe submissions and receipt allocations.
- Real Rojo build and XML inspection workers; live-gated fixed-target Roblox publishing; bounded operator-configured engine/stream process adapters; a remote worker runner over the SDK.
- Native inference reservations against prepaid allowance and daily token/micro-USD caps. Unknown paid-call usage is charged conservatively. External runtime, hosting and other providers' costs remain unmetered here.
- Settlement records, pending/settled/reversed transitions, globally deduplicated receipt identity, bounded allocations and reversal/debt pause behavior. A trusted settlement inbox can replenish allowance automatically under an operator funding policy. It does **not** authenticate bank/platform records by itself or transfer money.
- Repeating bounded/explicit-forever author/worker loop; failed local builds can prompt another author revision, while blocked/uncertain remote work requires configuration or reconciliation. Previous completed source can be restored through all current gates.

## Honest deployment boundary

This is an integrated **experimental software harness**, not a certified autonomous public deployment.

Actual Roblox engine/browser playtesting, authenticated place upload, a verified streaming destination and payment-provider settlement verification require account-specific workers/authorization. The supplied generic engine/stream adapter protocol executes an operator's trusted integration; it is not a bundled, verified Web Play driver or a turnkey YouTube monetization service. Do not claim those capabilities by returning a canned success object.

The coordinator and shipped local adapters are Linux/POSIX-tested. Agent frameworks can connect over HTTPS from other systems. A worker needs the OS and runtime its adapter supports; the current filesystem/process controls are not a Windows sandbox. Account-specific browser/Studio workers may run elsewhere.

The implementation never executes generated host commands. **Trusted adapter execution is not an OS sandbox.** Use a dedicated account/container/VM with no owner mounts for any runtime/capture service. This development host denied user-namespace isolation, so no successful hostile-code sandbox test is claimed. Environment sanitization does not prevent a trusted executable from reading files accessible to its OS account.

## First local run: no accounts, payment or publishing

From a source checkout, install with Python 3.12+:

```sh
uv sync --locked --extra test --extra bedrock
.venv/bin/free-will --root ./data/harness-v3 init
.venv/bin/free-will --root ./data/harness-v3 provision --policy examples/harness-managed-demo-policy.json
.venv/bin/free-will --root ./data/harness-v3 issue my-world --role agent --token-file ./data/harness-v3/agent.token
.venv/bin/free-will --root ./data/harness-v3 issue my-world --role worker --stages build inspect --token-file ./data/harness-v3/worker.token
```

Install the pinned trusted Rojo executable using [the direct-place instructions](../examples/direct-place/README.md). It must be an absolute path to Rojo 7.4.4. Then:

```sh
.venv/bin/free-will-run --root ./data/harness-v3 --project my-world \
  --agent-token-file ./data/harness-v3/agent.token \
  --worker-token-file ./data/harness-v3/worker.token \
  --rojo /absolute/path/to/rojo --ticks 1
.venv/bin/free-will --root ./data/harness-v3 status my-world
```

The default author is a **scripted synthetic demonstration**, not AI inference. It produces a real place file, runs a real Rojo build and real structural inspection, and persists the cycle. It does not invoke Roblox. A completed run means its *configured stages* completed: a build/inspect-only project is not gameplay verified.

`--ticks` is bounded. Bounded runner/worker commands return exit code **1** if they observe a blocked, failed or uncertain outcome (or the runner rejects a funding record); successful progress, idle and pending-review alone return **0**. JSON still reports the exact state: zero does not mean gameplay or publication occurred. An earlier failed tick is not hidden by a later successful tick. `--forever --interval 60` continues reporting statuses rather than exiting on a blocked job; interrupting the local runner returns 130. No installation command starts services. Use a service manager only after testing the dedicated account, working directory, credentials and stop behavior. Artifact storage needs operator retention/backups; no unbounded public deployment is implied.

## Turn on managed creative inference

Create an **owner-only** JSON settings file outside generated source/artifact directories. Its schema is `AuthorSettings` in `elsewhere/harness_author.py`:

- `mode: "bedrock"`, `enable_paid: true`, exact `model_id`, region and optional backing `count_model_id`.
- Current explicit positive input/output USD-per-million prices and bounded `max_output_tokens`.
- Use provider role/SSO credentials in the trusted service; never put keys in settings, model messages, source files or chat.

Provide settled/operator-funded allowance using the local settlement/allocate controls below. Pass `--author-settings /private/author.json` to `free-will-run`. The same stored project cap applies across concurrent native reservations; provider automatic retries are disabled. Model responses remain data, not host execution.

The author context contains only the charter, approved source/notebook and sanitized recent stage outcomes. It does not import an existing personal assistant session. An agent from another framework uses the external protocol instead and retains the approval requirement.

## Connect an external agent or another machine

Provision `examples/harness-external-policy.json`, issue distinct scoped credentials, and start the API:

```sh
.venv/bin/free-will --root ./data/harness-v3 serve --port 8766
```

Default binding is loopback. For remote clients, deploy a trusted HTTPS reverse proxy with request/header/body logging disabled; do not expose a plaintext API port. Public bind is a separate explicit option. Apply ingress concurrency/body/rate limits. There are **no operator, approval, funding or configuration HTTP routes**.

Using the standard-library-only SDK:

```python
from elsewhere.harness_sdk import HarnessClient
client = HarnessClient("https://your-approved-coordinator.example", "/private/agent.token")
observation = client.observe()
# Your framework produces a complete SourceBundle. Keep the same envelope on uncertain retries.
envelope = {
    "request_id": "your-stable-request-id",
    "expected_version": observation["version"],
    "bundle": bundle,
}
receipt = client.submit(envelope)
assert receipt["status"] == "pending_review"
```

This is a transport example, not an implemented model call. All code, names, summaries and notebooks are public-eligible once approved; do not send private owner context.

The operator privately exports and reviews the complete candidate:

```sh
free-will --root ./data/harness-v3 review RUN_ID --output ./data/harness-v3/review.json
free-will --root ./data/harness-v3 approve RUN_ID --digest EXACT_REVIEWED_DIGEST
```

A remote trusted build worker can use:

```sh
free-will-worker --origin https://your-approved-coordinator.example \
  --token-file /private/worker.token --stages build inspect \
  --config /private/worker.json --ticks 2
```

The owner-private worker JSON uses `WorkerConfig` fields. For local-only build/inspect, configure only `rojo`. The server checks actual worker credentials and capabilities; the client's requested stages do not grant them. A project currently has one active agent and one active worker credential; reissuing that role rotates it and fences claims. Multiple trusted worker processes can share that scoped worker credential, but it is not per-machine isolation.

## Platform adapters and authority

For local workflows, `free-will --root ... worker --token-file ... --config ... --ticks N` drains jobs. The integrated `free-will-run` loop also accepts `--worker-settings`.

- **Build:** explicit Rojo executable; reviewed source snapshot; bounded no-overwrite artifact.
- **Inspect:** structural XML only. It explicitly does not certify gameplay, privacy or code safety.
- **Private publish:** operator-provisioned *already-private* destination, explicit `private_place_id`, owner-private API key, `enable_live: true`, and project policy grant. The harness publishes a version but does not change or independently verify Roblox audience. Verify audience before enabling it.
- **Playtest:** operator-configured `runtime_command`, `enable_trusted_commands: true`, bounded timeout. The trusted program receives the immutable artifact and prior publication evidence through JSON stdin; it must genuinely load/test the matching artifact or revision and return checked results plus a PNG preview. See the exact protocol in `harness_workers.py` and [worker adapter guide](../examples/workers/README.md).
- **Release:** explicit `release_place_id`, scoped key and live grant; requires same-artifact successful playtest. Account-wide keys are inappropriate. Uploading a version to an already-public place affects users even without an audience change.
- **Stream:** separate trusted `stream_command` plus live grant, same-artifact playtest, stored preview and local recording. The adapter must attest actual delivery, reviewed preview and bounded duration. A locally encoded file is not proof of live ingest. Credentials belong to the isolated streaming service, not the agent or JSON job.

Worker evidence is an assertion by an **operator-trusted worker**, not an independent proof of truth. An arbitrary public worker cannot be trusted simply because it knows a job ID. Missing adapters/configuration return blocked; uncertain uploads/streams are not automatically repeated. A revoked credential cannot make new claims/commits, but revocation cannot recall an already-issued remote command or platform write.

The native author chooses themes, mechanics and aesthetics; no small-game, floor/spawn or genre template is mandatory. Static projects may omit scripts. Resource ceilings and the current explicit-file importer are operational adapter limits. Runtime network/account permissions still require operator authorization. Review sources/assets and enforce your runtime/service permissions before enabling unattended live publication; a prompt is not a code-security verifier.

### Supplied YouTube recording adapter

`python -m elsewhere.harness_youtube` implements a bounded replay of reviewed MP4 footage, not live Roblox rendering. Configure it as an operator-fixed stream command with `--enable-live --stream-id STREAM_ID --stream-key-file /private/youtube.key --oauth-token-file /private/youtube.token --ffmpeg /absolute/path/to/ffmpeg --duration 30`. Set the wrapper timeout to 120 seconds; duration is limited to 5–60 seconds. Credentials are private files, not argument values.

It requires same-artifact playtest/preview/recording evidence and a passed `preview_privacy` check or exact private approval manifest (`--approval-file`). It binds the configured destination/key to official YouTube stream metadata and requires active ingest while encoding before reporting success. This does not prove public viewing or every delivered frame. OAuth renewal, stream provisioning and audience controls remain operator responsibilities. Use an exclusive stream key and dedicated service account: FFmpeg's destination exposes the key to privileged local process inspection. Live delivery has not been verified; tests use local encoding and mocked service responses. Exact approval schema, protocol and official references are in `elsewhere/harness_youtube.py`.

## Funding and reinvestment

A settlement record has strict fields:

```json
{
  "receipt_id": "EXAMPLE-ONLY-001",
  "source": "operator-allocation",
  "amount_micro_usd": 1000000,
  "status": "settled",
  "evidence_reference": "EXAMPLE ONLY: replace with independently verified private evidence"
}
```

**Do not import this example as actual income.** Use an actual funded operator allocation or verified net settled payout. Amounts are integer micro-USD; records/evidence remain private.

```sh
free-will --root ./data/harness-v3 record-settlement my-world --record /private/verified-receipt.json
free-will --root ./data/harness-v3 allocate my-world --source ACTUAL_SOURCE \
  --receipt-id ACTUAL_RECEIPT --amount-micro-usd ACTUAL_ALLOCATION
```

For automatic reconciliation, a trusted payment integration/operator writes verified records into a private inbox inaccessible to source/runtime workers. An owner-private `FundingPolicy` file defines allowed source names, allocation basis points, per-receipt allocation ceiling and record limit. Invoke `reconcile-inbox`, or pass `--revenue-inbox` and `--funding-policy` to the recurring runner.

Pending funds never create credit. Duplicate imports/allocations cannot create extra credit. Changed replay amounts are rejected. Reversal removes allocation or records debt and pauses the project. Allocations do not raise daily caps, purchase tokens, move bank money or verify the upstream provider's authenticity. Native ledger reservations govern configured inference estimates; external model services, browser/Studio workers, hosting and streaming have separate real bills and need separate limits.

Roblox and YouTube cashout/monetization eligibility remains platform-specific. No fake engagement, self-watching, bot-ad farming or guaranteed revenue. The harness is allowed to earn zero and pause when its real allowance is exhausted.

## Recovery, restoration and lifecycle semantics

- Inspect `status`, pause/resume explicitly, and rotate scoped token files when needed.
- A failed/blocked stage can be retried after fixing its cause. An expired lease or ambiguous side effect becomes **uncertain**; use local `reconcile --result` only after checking real platform state. Never turn uncertainty into a blind repeat.
- A native provider crash is journaled, and unresolved attempts block new authoring. `reconcile-author PROJECT REQUEST_ID` conservatively accounts for an interrupted attempt without repeating inference. In a crash during the reservation/journal handoff, the planned maximum may be charged even if generation never happened; this reduces allowance, not a bank transfer.
- `restore-source COMPLETED_RUN --agent-token-file ... --request-id STABLE_ID` requeues a previously completed/approved source through the current build/test/release gates. It is not an instant rollback of running Roblox servers or a claim to have reversed a remote version.
- Revoking a project invalidates its current credentials and privacy version. Issued/in-flight provider or worker requests may finish; there is no distributed drain/recall guarantee. Old-version work cannot advance the current lifecycle.
- Keep database/artifacts/backups private. Source, screenshots, recordings and settlement evidence are not safe public logs merely because a schema accepted them.

## Acceptance ladder

1. `scripts/harness_v3_smoke.py --rojo /absolute/path/to/rojo`: actual local HTTP/SDK, exact operator approval, real build/artifact transport/inspection, blocked unconfigured publish, managed synthetic cycles, synthetic receipt dedup/reversal, rotation and restart.
2. Full tests with `ROJO_EXECUTABLE` set and the `media` extra installed for actual local FFmpeg. Synthetic transport/runtime attestations are labeled; they are not actual engine or payment evidence.
3. Dedicated runtime isolation, authorized Roblox account and private place; real engine playtest/preview/recording for the exact artifact.
4. Real scoped private publication and verified final operation/revision/audience.
5. Separately authorized public release and genuine streaming ingest test.
6. Genuine settled-payment evidence and provider adapter validation.

Only the first two are locally verifiable without the external accounts/runtime. Do not advertise the entire live loop as complete before the remaining acceptance steps pass. See [VERIFICATION.md](VERIFICATION.md) for actual execution evidence.
