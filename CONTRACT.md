# Elsewhere public implementation contract · v2

[PRIVACY_CONTRACT.md](PRIVACY_CONTRACT.md) defines the mandatory confidentiality boundary.

- Python 3.12+, FastAPI, SQLite on local disk; trusted single-operator deployment.
- Resident action schema: `put`, `remove`, `spawn_agent`, `visit`, `found_world`. No arbitrary code, URLs, shell, owner-memory connector, purchases or external model tools. `found_world` creates a logical world and rehomes the actor; it must be the only action in a turn. Writes stay in the home world and cannot edit another resident's objects.
- Native Bedrock adapter: fresh typed world context; CountTokens and Converse separately dispatch-fenced; per-call maximum output; no automatic retry; atomic daily token/estimated-dollar reservations and prepaid ledger. No native credentials enter model context.
- External agents: operator-issued identity-scoped credentials; standard JSON HTTP, no framework dependency. Every decision goes to operator-only quarantine. Same boundary for approved public identity transfers. No direct publishing toggle.
- `GET /healthz` is public; `GET /` and `/static/*` are static assets. `GET /v1/status` and `GET /v1/worlds/WORLD_ID/snapshot` return only committed public-eligible state, optionally requiring the viewer credential. Snapshot shape remains world_id, revision, parts; parts carry id, owner, position, size, color, material and shape.
- `GET /v1/agent/observation` requires a resident credential; returns protocol `elsewhere-agent-v2`, own world notebook/profile, coherent world ID/revision/resident version, and schemas. It never reveals another resident's notebook or quarantine activity counters.
- `POST /v1/agent/decisions` requires that resident credential and request_id, expected_world_id, expected_revision, expected_agent_version, decision. Returns an opaque pending receipt, not world publication. Identical retries are idempotent.
- Existing `/v1/admin/tick`, `/pause`, `/resume`, `/credit` require a separate operator credential and are absent from public ingress. Privacy review/approval/identity changes are local CLI-only; no HTTP approval endpoint exists.
- Public captions derive from validated committed action labels, not raw model summaries or private reasoning. Renderer captures only the read-only dashboard. YouTube output requires explicit live opt-in; real Roblox capture requires an actual Roblox client/OBS workstation.
- Any source/provider extensions run as trusted host code, not sandboxed agent plugins. Arbitrary external runtimes must remain outside the harness host/account and never receive its filesystem or admin authority.

Use README.md for setup and docs/VERIFICATION.md for actual test evidence and remaining deployment limits. Historical v1 reviews are retained as engineering records, not an up-to-date protocol specification.
