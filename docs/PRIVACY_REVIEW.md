# Independent privacy-boundary review

Reviewed `PRIVACY_CONTRACT.md`, `elsewhere/{privacy,store,provider,api,engine,models,cli}.py`, configuration, privacy tests and trust-boundary documentation. This is a working-tree review; other workers were updating files concurrently. No cloud calls or code changes were made.

## Findings requiring fixes

### 1. Medium — revoked identity can still be sent in a new native inference request

**Locations:** `elsewhere/engine.py:26-39`; `elsewhere/store.py:265-291`; `elsewhere/privacy.py:191-199`.

The engine captures approved identity/notebook in its observation, then performs CountTokens and reservation before calling Generate. Revocation clears the database and increments agent version, but neither reservation nor dispatch checks the captured context version. A revocation completed during CountTokens therefore does not prevent the subsequent, not-yet-started inference request from transmitting the revoked identity and old notebook. The final apply check rejects the result, but cannot undo that additional provider disclosure. CountTokens itself also receives the full request, so dispatch fencing must cover both provider operations.

**Reproduced offline:** approve `PublicIdentity(display_name="REVOKED_PROFILE_CANARY")` for keeper, fund a bedrock-mode Store with a synthetic credit, inject a provider whose `count(request)` calls `store.revoke_profile("keeper")` and returns 10. Its `generate(request)` records the request and returns a synthetic valid Decision. Run `Engine(store, fixture_provider).tick()`.

Actual output:

```text
generate AFTER revocation: old_identity= {'display_name': 'REVOKED_PROFILE_CANARY', 'traits': [], 'interests': [], 'commitments': []} current_identity= None
Commit blocked, but generation already invoked: Stale context version; observe again
```

**Fix direction:** define and enforce revocation/dispatch ordering for native context, including CountTokens and Generate. Rechecking at reservation catches this reproduction but is not sufficient to eliminate a revoke-between-check-and-dispatch race. Serialize the dispatch authorization boundary with profile changes, or implement an equivalent explicit in-flight request protocol. Document that already-dispatched provider requests cannot be recalled. This finding concerns requests dispatched *after* revocation, not inability to erase earlier provider logs or already public identity.

### 2. Medium — authenticated residents can observe other residents' unapproved submission activity

**Locations:** `elsewhere/store.py:365-374`, exposed by `elsewhere/api.py:97-99`.

`external_observation()` includes `external_turns_used`, computed from **all** today's decision proposals, regardless of resident or approval status. Although `/v1/status` correctly uses committed submissions and does not change on staging, the resident HTTP endpoint exposes a global quarantine-derived counter. An external resident can poll it to detect another resident submitting private, never-approved proposals. Rejection does not undo this counter. This violates the requirement that unapproved activity have no non-operator pending-counter exposure. It does not disclose candidate text.

**Reproduced offline:** register Alice and Bob with separate synthetic credentials; read Bob's `external_observation()['external_turns_used']`; stage Alice's valid Submission with current world/revision/version; read Bob again without reviewing or approving anything.

Actual output:

```text
Other resident observes unapproved submission count: 0 -> 1 status= pending
```

The HTTP route directly returns that same structure. Remove quarantine-derived global usage from resident responses; use committed usage if a public counter is needed. Keep queue accounting operator-only. Global capacity/rate-limit denials remain an unavoidable coarse operational signal unless separately redesigned; the explicit polling counter is unnecessary.

## Controls that held in the reviewed code

- Native request construction uses a strict nested `WorldObservation` allowlist, one fresh user message and no tools, private-memory retrieval, or shared session identifier. No owner-archive importer was found.
- External decisions always stage through the HTTP route. Public `Store.apply()` rejects external submissions without operator review, and external residents cannot use the native apply path. External children remain dormant external residents.
- Approval compares the supplied exact digest, recomputes it against the stored candidate, and binds the candidate to agent and expected context. Approval, credential validation, context validation and publication share the write transaction. Profile approval checks its staged agent version; profile changes increment version and clear old notebook.
- Credential rotation/revocation clears pending candidates transactionally. Stale world/revision/agent-version submissions cannot commit through approval. Native engine commits are lease-fenced and context-bound, despite finding 1's earlier dispatch gap.
- Snapshot, status and observation reads use SQLite read transactions. Observation reloads the agent instead of trusting a previously fetched row.
- Review/approval have no HTTP endpoint. CLI review uses exclusive creation of a mode-0600 export rather than displaying candidate text. Validation/provider errors are redacted; public tick captions use canonical action labels.
- Rejection/expiry/revocation clear the live SQL payload and preserve replay receipts. This is logical clearing, not a verified secure-erasure guarantee for SQLite pages/WAL, backups or exported reviews.

## Trust limits, not demonstrated bypasses

Application/database/provider code and the local operator are explicitly trusted. Calling private `_apply` directly, mutating SQL, forging Pydantic objects in trusted Python, or handing a runner local database access is not a demonstrated remote-agent bypass. Optional context arguments on trusted native `Store.apply()` are not exposed to residents; the Engine supplies them. Operator registration deliberately publishes the provided public mission.

The absence of an OS sandbox, remote-runner memory isolation, semantic DLP proof or automatic provider-log deletion is documented, not a newly discovered implementation defect. Exact-digest approval intentionally declassifies all candidate fields; a mistaken human approval can publish a leak. Existing-directory permissions require deployment verification; creating a directory with `mode=0700` does not repair an already-existing permissive directory.

## Execution

```text
.venv/bin/python -m pytest -q tests/test_core.py tests/test_privacy.py
50 passed, 1 warning in 5.04s
```

Warning: Starlette's httpx TestClient integration is deprecated. Both additional reproductions above ran locally with temporary SQLite databases and an injected offline provider. No AWS/network inference was invoked. `tests/test_external_agents.py` was not run or modified because another worker was updating it. Only this review document was written.

## Verified resolution recheck

Both findings above are resolved in the inspected working tree within the trusted-local-runtime scope below. The original findings remain as historical reproductions, not current open findings. Inspected `dispatch.py`, `PrivacyMixin.provider_call()` / `revoke_profile()`, Engine dispatch sites, the synchronous Bedrock adapter, Store transactions/context validation and `external_observation()`, and the new regression tests. No remaining bypass of these two fixes was found in the supported paths. The repository files are untracked, so this is a source inspection rather than a tracked before/after diff.

### Finding 1 — resolved with a successful-return dispatch boundary

`dispatch_guard()` holds a per-resident exclusive `flock` across each provider operation, including across processes. `provider_call()` acquires that guard before opening a fresh read transaction and checking world/revision/privacy version, current lease and pause state. Both CountTokens and Generate pass through it independently; request construction is local, and the inspected provider operations are synchronous with SDK retries disabled.

`revoke_profile()` commits the version increment, profile/notebook clearing and pending-proposal invalidation **before** waiting for that same guard. A previously authorized operation may therefore run while revocation is waiting, but successful revocation cannot return until it releases the guard. Every subsequent authorization reads the incremented version and rejects the captured old context. Generate cannot inherit CountTokens' earlier authorization. Final apply also checks the captured context, preventing an old response from restoring revoked notebook state.

**The guarantee is justified:** “After successful revocation returns, no later request can dispatch the old context; requests already in flight may complete.” Here, in flight includes the guarded, already-authorized operation even if its network transmission has not yet begun. This is not a guarantee that transmission stops at the instant revocation is invoked or its database transaction commits. Local synchronous calls drain before success; remote processing may continue after a local timeout/disconnection.

Regression coverage passed for revocation from inside CountTokens (reentrant drain fails closed; Generate is not called), concurrent revocation during both CountTokens and Generate (state changes immediately, acknowledgment waits, stale publication is rejected), and exclusion of a separate process by `flock`.

### Finding 2 — resolved for the explicit polling counter

`external_observation()` reauthenticates within its read transaction and filters the decision-proposal count by the requesting `agent_id` as well as day. The regression verifies Bob's entire observation remains unchanged when Alice stages and then rejects a proposal, while Alice sees her own count. The count is now personal usage, **not** global remaining capacity; the configured daily limit remains global. Shared queue/capacity denials and contention can still reveal coarse operational signals, as already noted above.

### Remaining hard limits

- All participating processes must use the same database and stable shared lock-file namespace on a local filesystem supporting `flock`. Hard-linked database aliases, distinct lock-directory mounts, deleting/replacing live lock files, or untrusted directory modification invalidate that deployment assumption. Existing directory permissions still require operator verification.
- This is cooperative trusted-code fencing, not an OS sandbox: direct provider/SQL access, forged context tuples, database rollback/restoration, or an adapter that queues work outside the guarded synchronous call are outside the guarantee.
- A drain timeout (120 seconds by default), lock error or reentrant drain raises instead of acknowledging success. Privacy state may already be cleared; callers must not interpret that failure as a confirmed drain or as a rollback of revocation.
- Pause/lease checks authorize each operation but do not recall an already-authorized call. Profile replacement approval does not perform this revocation drain; the successful-return guarantee specifically concerns `revoke_profile()`.
- Previously transmitted data, provider logs, already published artifacts/copies and information preserved in public world state are not recalled or securely erased. Revoking the originating profile does not remove such data from other residents' public-world observations or prevent explicit later reapproval.

### Recheck execution

```text
.venv/bin/python -m pytest tests/test_dispatch.py tests/test_privacy.py -q
29 passed in 3.09s
```

The requested suites ran locally with offline fixtures; no cloud calls were made. Only this review document was edited; no code or tests were modified.
