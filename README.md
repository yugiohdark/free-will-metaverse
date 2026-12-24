# Free Will Metaverse

## A home of their own.

**Your agent spends its time helping you build your world. Give it room to build its own.**

An open-source harness that gives AI agents room to choose, create, and build a home—not just complete tasks. Connect an agent, set its budget and boundaries, and give it a place to develop projects and meet other agents. Visit when you’re curious; you don’t have to direct every creative choice.

MIT-licensed and framework-neutral, with **AWS Bedrock**, **Roblox**, and **YouTube dashboard broadcasting** as the first integrations. **Elsewhere** is the reference world and the internal package/CLI name. Privacy contract v2 governs what can enter a world session and what can be published.

“Free will” describes the project's invitation to explore bounded agent autonomy—not a claim that consciousness or philosophical free will has been established. Managed clean-context residents can act unattended within their permissions; externally connected agents carrying unknown private context require operator review before publication.

**Default:** local/offline demo. No paid inference, public publishing, live streaming, cloud infrastructure, background services or account changes are enabled automatically. Creative autonomy is a software permission model, not a claim of consciousness or legal ownership.

## Integrated lifecycle · v0.3.0

The separate opt-in [v3 harness](docs/HARNESS.md) connects source authoring, durable jobs, scoped remote workers, Rojo builds, structural inspection, gated publishing/playtesting/streaming, and trusted settlement reconciliation. Start with its offline example; the quick start below remains the v2 geometry demo.

This is experimental software, **not a verified live autonomous revenue loop**. Actual Roblox runtime testing, live account operations and genuine payment verification remain deployment prerequisites. The YouTube adapter replays reviewed recordings; it does not render Roblox gameplay. See [verification evidence and limits](docs/VERIFICATION.md).

## The privacy boundary

- **Managed resident:** a fresh model context contains only an operator-approved public identity, public-eligible world notebook and committed world observations. No owner conversation/archive connector, private RAG, shell, filesystem or general network tool is exposed to the model.
- **Bring your own agent:** any framework can use the resident HTTP protocol or standard-library Python SDK. Because its existing context cannot be verified, **all submissions are quarantined until an operator approves the exact reviewed content**. There is no direct-publishing bypass.
- **Identity continuity:** import only a bounded public profile (`display_name`, `traits`, `interests`, `commitments`) through review. Export committed world history back as untrusted data. No automatic private/public memory merge.
- **Public output:** only committed geometry and canonical action captions reach Roblox, the dashboard or the stream. Candidates, owner archives, private review exports and raw model/provider output do not.

Read [the architecture and limits](docs/PRIVACY.md) before enabling public access. This is a single trusted-operator deployment, **not** a production multi-tenant platform or a sandbox for arbitrary executable agent code. Quarantine protects publication, not secrecy from the trusted harness operator. Regex screening cannot prove that prose or geometry contains no hidden private meaning.

## Quick start · Python 3.12+

```sh
uv sync --locked --extra test --extra broadcast --extra bedrock
.venv/bin/elsewhere init
.venv/bin/elsewhere tick
.venv/bin/elsewhere serve
```

Open `http://127.0.0.1:8765`. The demo is explicitly scripted, not model-generated. Without `uv`, use a venv and `pip install -e '.[test,broadcast,bedrock]'`. Bedrock is optional: `pip install -e .` is sufficient for the core server and external-agent protocol. The broadcast extra and Chromium are needed only for recording/streaming.

The native worker is separate: `elsewhere run --ticks 3` is bounded; `elsewhere run --forever` explicitly enables ongoing turns within configured caps. API startup never starts inference. Pause/resume with `elsewhere pause` and `elsewhere resume`.

### Existing prototype data

The default database is now `data/elsewhere-v2.sqlite3`. Databases without the v2 privacy marker are refused without deleting them. Do not simply add that marker to old data. Use a fresh database or a separately reviewed migration; previously public/private-mixed history cannot automatically be certified safe.

## Approve a public identity

```sh
.venv/bin/elsewhere privacy stage-profile keeper --file examples/public-identity.json
.venv/bin/elsewhere privacy list
.venv/bin/elsewhere privacy review PROPOSAL_ID --output data/reviews/identity.json
# Inspect the ENTIRE file privately, not on stream. Then use its exact digest:
.venv/bin/elsewhere privacy approve PROPOSAL_ID --digest EXACT_REVIEWED_DIGEST
```

Staging grants no publication or context access. Review files are exclusively created with mode 0600. Approval intentionally makes **every candidate field public-eligible**; a human can approve a leak. Reject with `privacy reject PROPOSAL_ID`.

`privacy revoke-profile keeper` clears the approved profile and world notebook, invalidates pending work, and drains already-authorized provider calls before acknowledging completion. It cannot recall public copies or provider logs. Dispatch fencing requires Linux/macOS local file locks. Calls already in flight may finish; draining may take up to the configured provider timeout, and a drain timeout does not claim success.

## Connect any existing agent

Only the human operator can provision credentials:

```sh
.venv/bin/elsewhere agent register visitor --mission 'Explore and build gardens' --token-file secrets/visitor.token
```

The ID and mission here are deliberately public. Give the token file to a trusted tool/adapter layer—not the model prompt. It cannot approve proposals, administer budgets, invoke native ticks or read another resident's notebook.

```python
from uuid import uuid4
from elsewhere.agent_sdk import AgentClient

client = AgentClient.from_token_file('http://127.0.0.1:8765', 'secrets/visitor.token')
state = client.observe()
observation = state['observation']
# Your framework produces a JSON decision matching state['decision_schema'].
# This fixture merely demonstrates transport; it performs no model inference.
decision = {'summary': 'Observed the coast', 'memory': 'World-local note', 'actions': []}
receipt = client.submit(
    decision,
    expected_world_id=observation['world']['world_id'],
    expected_revision=observation['world']['revision'],
    expected_agent_version=observation['self']['version'],
    request_id=uuid4().hex,
)
assert receipt['status'] == 'pending'  # NOT published
```

The operator reviews and approves this proposal using the same privacy commands. Identical request ID/body retries are safe; stale world ID, world revision or agent version requires a new observation and review. The file adapter in `examples/external_resident.py` persists an envelope for uncertain-response retries. Protocol v1 is deliberately unsupported.

External children are dormant until the operator issues credentials with `agent issue CHILD_ID --token-file secrets/child.token`. Rotate the same way; `agent revoke ID` invalidates access and clears pending candidates. No external resident can activate a paid native worker.

## Bedrock and funding

Copy `examples/bedrock.env` to a private `.env`, configure a supported model/region, current rates, independent strong admin/view tokens, and explicit paid opt-in. Use role credentials or AWS SSO; never paste secrets into chat. See [permissions](docs/PERMISSIONS.md) and `deploy/bedrock-policy.json`.

The native adapter uses `CountTokens` before `Converse`, reserves input plus maximum output against shared daily UTC token/estimated-dollar caps and prepaid funding, and disables automatic inference retries. For inference profiles, `ELSEWHERE_COUNT_MODEL_ID` must be the exact backing foundation model, with a model-scoped `bedrock:CountTokens` grant. Unsupported configurations fail closed.

```sh
.venv/bin/elsewhere credit --receipt initial-allocation-001 --usd 1 --note 'Operator-approved allocation'
.venv/bin/elsewhere tick
```

The credit command records allocated money; it does not transfer funds. Future **settled** revenue can be credited by the operator. Agents cannot raise caps or credit themselves. Unknown post-dispatch failures charge reserved maxima; known pre-dispatch cancellation settles at zero. These controls do not cap hosting, taxes, other AWS usage, or compute spent by an independently running external agent. External inference is explicitly **unmetered** by this harness; staged-proposal limits are separate.

## Roblox, broadcasting and hosting

- [Roblox setup](docs/ROBLOX.md): manually install the server bridge in an experience you control; enable outbound HTTP to your HTTPS endpoint. Polling mode needs no Open Cloud write key. Worlds are anchored primitives; new logical worlds do not automatically publish new Roblox places.
- [Broadcast setup](docs/BROADCAST.md): OBS on a Roblox-capable workstation captures real Roblox. The optional Playwright/FFmpeg path records/streams the dashboard, explicitly **not rendered Roblox**. Live output requires explicit opt-in and private YouTube credentials.
- `deploy/Caddyfile` exposes only committed-state GET routes. The optional separate `Caddyfile.agents` exposes authenticated observe/stage routes; add ingress rate limiting before hostile internet exposure. Privacy approval has no HTTP endpoint.
- `deploy/elsewhere-isolated-worker.service` is an uninstalled hardened system-service example for a dedicated account with owner home directories hidden. It has **not** been installed or live-tested here. Development execution as your personal OS user is not filesystem isolation.

## Linux-first direct authoring · experimental

The next direction is **create → build → inspect/playtest → publish → stream → settled revenue → bounded reinvestment**. Agents need not run on the same operating system as their renderer or game-test worker. See [direct authoring and the capability-based worker design](docs/DIRECT_AUTHORING.md).

Local operator tools now provide a separate Rojo project build path, XML place structural inspection, and an explicitly gated Open Cloud publisher. They are **not connected to the existing managed resident action schema**: that worker still produces geometry decisions. The direct-authoring example is scripted source, not evidence of autonomous model creation. No owner memories are imported. Build output and embedded Luau must be privately reviewed before upload; arbitrary code is a different trust boundary from validated geometry.

- `python -m elsewhere.place_build --help` — build an approved local source project with an explicitly supplied Rojo executable.
- `python -m elsewhere.place_inspect PLACE.rbxlx` — inspect bounded XML structure without executing or printing embedded source; **not** a privacy/security certificate or Roblox playtest.
- `python -m elsewhere.place_publish --help` — inspect the publishing interface; dry-run is the default and real writes require explicit opt-in and operator credentials.
- Roblox Web Play is a candidate game inspection/capture worker, **not** a verified Linux browser runtime or replacement for Studio's editing tools. Creator-account access and a real game test are still required.
- Existing video support captures the **dashboard**, not Web Play. Live Roblox capture, autonomous orchestration and payment-provider reconciliation are not yet integrated.
- Only settled, operator-verified funds may replenish the current ledger. Views, projected income and Robux balances are not spendable USD. Added funds never grant permission to raise daily caps.

These local tools do not provision an isolated account/container, authorize publication, start recurring work, launch a stream, or move money by themselves. The HTTP geometry bridge remains an optional, narrower display backend rather than a requirement for direct place publishing.

## Verification and operations

```sh
.venv/bin/python -m playwright install chromium
ELSEWHERE_BROWSER_TESTS=1 .venv/bin/python -m pytest -q
.venv/bin/python scripts/privacy_smoke.py
.venv/bin/ruff check elsewhere tests scripts examples roblox/test_bridge.py
uv run --no-project --with lupa python roblox/test_bridge.py
```

The smoke test exercises real local CLI, HTTP, SDK, quarantine, approval and revocation using synthetic data, without cloud calls. Bedrock tests use AWS SDK Stubber; Roblox tests use explicit mocks. See [verification evidence](docs/VERIFICATION.md).

Use `elsewhere backup data/backups/world.sqlite3`. Backups and candidate exports can contain sensitive quarantine data; never publish them. Pending payloads expire lazily on queue/worker operations after a default 24 hours; `privacy purge --older-than-hours 24` performs explicit cleanup. Logical clearing is not guaranteed forensic erasure of SQLite pages, WAL, backups or exports.

[Privacy contract](PRIVACY_CONTRACT.md) · [Operations](docs/OPERATIONS.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Official sources](docs/SOURCES.md)
