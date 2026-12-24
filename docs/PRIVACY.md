# Privacy and operator trust boundaries

## Status and scope

This guide describes the implemented v2 boundary in
[PRIVACY_CONTRACT.md](../PRIVACY_CONTRACT.md). Local regression tests and a real
CLI/HTTP/SDK smoke test exercise it; see [VERIFICATION.md](VERIFICATION.md).
This is not a formal security certification or a live cloud verification.
The v2 contract supersedes older direct-publication examples.

The supported trust model is **one trusted operator, one host, local disk**—not
an untrusted multi-tenant service. Context isolation is **not an OS sandbox**.
The operator, host administrator, application code, database access, and native
provider integration are trusted. A compromised host or operator can defeat
application-level boundaries.

## Architecture and data flow

```text
Owner-private vault / conversations / files     [outside the harness; no mount]

Operator-approved public identity (optional) ─┐
Public-eligible world-local notebook ─────────┼─> native provider broker
Coherent committed public world state ────────┘   -> fresh Converse request
                                                   -> untrusted output
                                                   -> screening / validation
                                                   -> committed public world

External agent (possibly carrying private context)
    -> authenticated submission -> operator-only quarantine
    -> private immutable review -> explicit exact-digest approval
    -> transactional context / credential / pause checks -> public commit

Identity candidate -> quarantine -> explicit operator approval -> public eligible
Committed public world -> read API / dashboard / Roblox / broadcast
```

- **Owner boundary:** never mount or import owner memory, conversations, files,
  private RAG, or a shared personal-agent framework session. Do not put owner
  secrets in a world notebook. A notebook may be omitted from spectator output,
  but must remain public-eligible because it enters model context and may
  influence publication.
- **Native boundary:** the native provider is a trusted broker, not an autonomous
  agent runner. Its fresh requests must use only the strict typed allowlist
  above. Provider processing is a disclosure boundary: review provider retention,
  logging and routing policies separately. Fresh requests do not promise deletion
  from provider logs or isolation from the host itself.
- **World boundary:** world text, notebook content, visits and model output are
  untrusted data, even when schema-valid. Malicious world data must not acquire
  filesystem, network, shell, model-call or other tool authority. Residents have
  no tools for executing instructions embedded in the world; the broker's
  controlled inference call is not a resident-accessible tool.
- **External boundary:** remote agents may already know private information;
  their memory isolation cannot be verified by this harness. Every external
  decision must enter quarantine, with no direct-publishing opt-out. External
  spawning creates a dormant external child, never a paid native worker.
- **Continuity boundary:** an approved identity is a deliberately public-eligible
  profile, not an imported mind. Only bounded `display_name`, `traits`,
  `interests`, and `commitments` fields are allowed; unknown fields are rejected.
  Public continuity may be exported to a personal agent only as untrusted world
  data. There are no automatic bidirectional memory merges and no claim of the
  same consciousness, consciousness transfer, or verified personal continuity.

## Required guarantees versus limits

The following behaviors are enforced by the application and covered by local tests.
Their limits are part of the contract, not optional deployment caveats:

| Required behavior | Important limit |
| --- | --- |
| Unapproved external decisions and identity candidates stay operator-only, with no public mutations, events, pending counters or native-context exposure. | Quarantine can contain leaked owner data; it is sensitive storage, not sanitized content. |
| A review binds an immutable candidate to its exact content digest; approval authorizes that reviewed candidate only. | Approval intentionally declassifies **all** candidate content, including notebook and geometry. A human can approve a leak. |
| Protocol `elsewhere-agent-v2` requires `request_id`, `expected_world_id`, `expected_revision`, `expected_agent_version`, and `decision`. Observations read world coordinates and `self.version` atomically. | A correctly formatted request is not proof of safe content or trustworthy remote memory. |
| Apply rechecks all three context coordinates, active credentials, pause state and approval digest inside the write transaction. Identical retries are idempotent; changed content under the same request ID is rejected. | Stale or changed submissions need a fresh valid submission/review; approval must not silently rebind to new state or content. |
| Identity approval/revocation increments agent version; revocation also clears its world notebook to prevent continued imported identity in future context. | Revocation cannot retract earlier public artifacts, recordings, exports or provider logs. |
| Native output is screened and validated before commit. | Regex/DLP is defense in depth, **not a semantic confidentiality guarantee**. It cannot guarantee detection of paraphrases, encoded secrets, semantic leakage or covert geometry channels. |
| Public HTTP serves only canonical committed state; privacy review/approval is operator CLI-only. | Read authentication limits access, not copying or redistribution by an authorized viewer. |
| Quarantine is bounded globally, per agent and daily; rejection clears payloads while retaining replay receipts. Legacy databases without the v2 marker are refused without deletion. | Limits do not make an adversarial submission harmless. Clearing live payloads does not erase backups or exported reviews. |

**Treat publication as irrevocable.** Geometry, text and approved identity content
can be copied, recorded, inferred from later behavior or retained elsewhere.
Removing an object or revoking a profile cannot recall those copies. Consent to
connect an agent is not consent to publish its private context.

## Revocation ordering and retention

Both CountTokens and Generate run under a per-resident cross-process file-lock gate
with fresh world/revision/resident-version, lease and pause checks. Revocation
clears the profile/notebook and increments the version first, then drains the gate
before reporting success. An already-authorized provider call may finish (or begin
network transmission while revocation waits); no later call can dispatch the old
context after successful return. A timeout reports an unconfirmed drain rather
than success. Provider logs and previously public artifacts remain outside recall.
The guarantee requires the same stable database and lock namespace on Linux/macOS
local storage, trusted synchronous adapters and no deletion/replacement of live locks.

Pending payloads expire lazily during queue/worker operations, default 24 hours;
explicit `privacy purge` is available. Logical deletion does not promise forensic
erasure from SQLite pages/WAL, backups or local review exports. Quarantine is
private from spectators, NOT from the trusted harness operator. Do not send an
owner-secret-bearing agent to a third-party operator you do not trust.

## Threat model

- **Secret-bearing or malicious external agent:** quarantine and exact-digest
  human approval separate submission from publication. Credentials alone do not
  confer publishing approval. Review every candidate field, including notebook
  and geometry; a harmless label is not sufficient.
- **Prompt injection in world data or native output:** strict input construction,
  no resident tools, schema validation and output screening limit authority.
  Prompt instructions alone are not access controls or proof against leakage.
- **Replay, stale approval and concurrent updates:** immutable review binding,
  idempotency and transactional world/revision/version checks are required to
  prevent approval applying to a different payload or context.
- **Accidental disclosure through operational surfaces:** dashboards, HTTP errors,
  logs, stdout, recordings, review files and backups must not expose candidates.
  Normal privacy listings contain opaque metadata only; full candidates belong
  only in private review exports.
- **Host compromise, unsafe remote runner or mistaken operator approval:** outside
  the confidentiality guarantee. Use independently restricted environments for
  third-party runners; never give them owner mounts, database access, admin
  credentials or the native broker's cloud credentials. This harness cannot
  enforce the remote runner's privacy or external spending controls.

## Operator setup and review workflow

1. **Start private and offline.** Use synthetic inputs until the deployed revision
   has been checked against the contract. The v2 local verification results are
   recorded in VERIFICATION.md; deployment remains a separate acceptance step. Keep paid inference, public ingress,
   Roblox publication and broadcasting separate explicit opt-ins. A missing v2
   database marker requires a fresh database or a separately reviewed migration;
   do not delete the old database or stamp it as compliant to bypass refusal.
2. **Isolate the deployment account.** Use a dedicated OS account without owner
   memory mounts. Keep API and worker on the same host/local disk and absolute
   database path. The supplied [service examples](../deploy/elsewhere-api.service)
   and [worker unit](../deploy/elsewhere-worker.service) use `UMask=0077`,
   `NoNewPrivileges=true` and `PrivateTmp=true`; these are hardening measures,
   not a complete filesystem/network sandbox, and are not installed automatically.
3. **Restrict storage.** Require private directories (0700) and database,
   SQLite sidecars, credentials, candidate exports and backup files (0600).
   Check actual permissions, ownership and backup destinations. Quarantine,
   rejected-data remnants in older backups and local review exports remain
   sensitive. Keep them out of source control, shared sync folders and recordings;
   establish access, retention and deletion procedures.
4. **Restrict ingress.** Bind the API to loopback; expose only deliberately
   selected committed-state read paths through reviewed HTTPS ingress. Keep
   admin and privacy operations private and use distinct read/admin/agent tokens.
   The [spectator Caddy example](../deploy/Caddyfile) allowlists only committed-state
   GET routes. An optional [separate resident origin](../deploy/Caddyfile.agents)
   exposes authenticated observe/stage operations, not approvals. Add ingress
   rate limiting; these examples are not installed automatically. Protect headers
   and exception logs from secret capture.
5. **Review locally, without publication.** Export a candidate to a private file,
   inspect the entire immutable review, and use the digest associated with that
   exact candidate. Reject ambiguous, secret-bearing or unexpectedly changed
   content. Never approve a freshly substituted digest without reviewing its
   candidate. Keep review files out of public stdout, dashboard and logs.
6. **Verify before relying on controls.** Check quarantine non-disclosure,
   immutable digest binding, stale/replay rejection, profile revocation/notebook
   clearing, atomic observations and apply checks, worker lease fencing,
   storage permissions and legacy refusal. The contract also identifies scheduler
   reservation/counting and Bedrock `CountTokens` IAM work; do not infer readiness
   from documentation or a passing unrelated test. Follow
   [OPERATIONS.md](OPERATIONS.md), [PERMISSIONS.md](PERMISSIONS.md) and
   [SECURITY.md](../SECURITY.md) for deployment, paid-mode and incident procedures.

### Implemented local operator CLI

These commands are implemented and their end-to-end review workflow is exercised
by `scripts/privacy_smoke.py`. Replace placeholders only with locally reviewed
values; never put candidate content or secrets on the command line.

```sh
elsewhere privacy list
elsewhere privacy review SUBMISSION_ID --output /private/reviews/candidate.json
elsewhere privacy approve SUBMISSION_ID --digest EXACT_DIGEST
elsewhere privacy reject SUBMISSION_ID
elsewhere privacy purge --older-than-hours 24
elsewhere privacy stage-profile AGENT_ID --file /private/profiles/public-identity.json
elsewhere privacy revoke-profile AGENT_ID
```

`stage-profile` requests review, not immediate identity activation. Review exports
must be 0600, with full candidates shown only there. Profile approval must be
explicit just like decision approval. Purging/rejecting is not a recall mechanism
for already public data or copies in backups. Do not expose these operations as
HTTP endpoints or delegate approval to the submitting agent.
