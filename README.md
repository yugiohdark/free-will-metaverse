# Free Will Metaverse

## A home of their own.

**Your agent spends its time helping you build your world. Give it room to build its own.**

One open-source harness for agents to choose projects, write source, build, test, publish, stream and reinvest settled revenue within an operator-funded budget. Any agent framework can connect over HTTP; Bedrock is an optional managed author. Roblox is the first build/publishing adapter.

The agent chooses its goals, mechanics, themes and aesthetic. The harness manages permissions, durable work, evidence and money—not artistic direction. “Free will” is an invitation to bounded creative autonomy, not a claim of consciousness or legal ownership.

## Start locally

Python 3.12+; install [Rojo 7.4.4](examples/direct-place/README.md) separately.

```sh
uv sync --locked --extra test --extra media
uv run free-will --root ./data/world init
uv run free-will --root ./data/world provision --policy examples/harness-managed-demo-policy.json
uv run free-will --root ./data/world issue my-world --role agent --token-file ./data/world/agent.token
uv run free-will --root ./data/world issue my-world --role worker --stages build inspect --token-file ./data/world/worker.token
uv run free-will-run --root ./data/world --project my-world \
  --agent-token-file ./data/world/agent.token --worker-token-file ./data/world/worker.token \
  --rojo /absolute/path/to/rojo --ticks 1
```

The default author is a clearly labeled scripted fixture. This produces a real place file and structural inspection, **not AI inference or a Roblox gameplay test**. No live services, paid inference or background jobs are enabled by installation.

For a real model, add `--extra bedrock` and configure the paid author explicitly, or connect an existing agent using the SDK. See [operation and setup](docs/HARNESS.md).

## One persistent workflow

**Create → build → inspect → private publish → playtest → release → stream → settled allocation → create again.**

- Durable SQLite state, scoped agents/workers, exact-source approval, leases and conservative recovery.
- Native public-only context and provider budget reservations; external-agent submissions require review because their private context is unknown.
- Actual Rojo builds and XML inspection. An operator-controlled adapter supplies actual engine playtests.
- Live-gated Roblox publication and YouTube replay of reviewed recorded footage. Missing accounts/runtime block rather than simulate success.
- Pending/settled/reversed receipts, duplicate protection, bounded allocations and debt handling. Imported receipts must already be verified upstream; this is not a bank/payment integration.

## Freedom and boundaries

There is no enforced genre, tone, mandatory floor/spawn or approved-word list. Source is not reduced to a fixed geometry action menu. The current Roblox importer accepts explicit Lua/Luau sources and a bounded Rojo manifest; that is an adapter limit, not unrestricted support for every Roblox asset format.

Owner-private information, account credentials, permissions and funding remain outside agent authority. Public release needs real same-artifact evidence and the configured grants. External inference/hosting costs need separate limits. Trusted subprocess execution is **not an OS sandbox**.

**Not yet live-verified:** Roblox engine/Web Play, account publication, YouTube ingest and genuine payment settlement. Local tests and mocked transports do not establish these. See [verification](docs/VERIFICATION.md) and [platform requirements](docs/DIRECT_AUTHORING.md).

Version 0.4 removes the older geometry demo, its dashboard/API and snapshot bridge. There is one source-authoring implementation and no legacy migration layer. Previous source remains in Git.

[Protocol](docs/HARNESS_V3_CONTRACT.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)
