> Historical v1 review. The world-ID and coherent-observation findings below are covered by v2 fixes and regression tests in `tests/test_external_agents.py` and `tests/test_privacy.py`. See VERIFICATION.md.

# External-agent protocol review

## Verdict

The reviewed implementation has sound basic capability separation, but **two reproduced concurrency/revision correctness issues should be fixed before advertising reliable concurrent external-agent operation**. Neither finding grants administrator access, executes arbitrary code, or bypasses native inference budgets. No implementation files were modified.

Scope: `elsewhere/agent_sdk.py`, `store.py`, `api.py`, `cli.py`, `models.py`, and `tests/test_external_agents.py`; supporting configuration and security documentation. Reviewed the working tree: repository contents were untracked, so this is not a commit-relative review. All execution used local temporary databases, synthetic credentials, TestClient, or a loopback HTTP server. No cloud calls.

## Findings

### Medium — a revision from the previous home world can authorize a write to the new home world

**Locations:** `elsewhere/models.py:57–60`; `elsewhere/store.py:347,377–379,422–433`.

`expected_revision` contains only a number. Submission handling compares it with the identity's *current* home world's revision, without binding the request to the world originally observed. `found_world` changes the home world and sets its revision to 1 after applying the action. Consequently, unrelated worlds can have the same revision and an old decision can pass the stale-state check.

**Reproduced locally:** create home world `first` (revision 1), observe it, then submit a different request founding `second` (also revision 1). Submit a delayed `put` using the revision observed in `first`. It succeeds and writes the object to `second`:

```text
CROSS_WORLD_STALE_ACCEPTED {"observed_world": "first", "applied_world": "second"}
```

This requires two outstanding decisions or a delayed request for the same identity; it does not cross identity ownership boundaries. It can nevertheless apply a decision to a world it was never intended to modify.

**Recommendation:** include the observed home-world ID in the submission precondition and check both ID and revision inside the transaction, or introduce a monotonic per-identity state version that also changes on rehoming. Preserve the existing successful-request replay lookup before fresh-state checks. Add a regression with equal revisions on the old and new worlds.

### Medium — observation can combine old private memory with a newer accepted revision

**Locations:** `elsewhere/api.py:88–99`; `elsewhere/store.py:150–162,304–329`.

Authentication reads the whole agent row, including memory and home world, and passes that captured row into observation rendering. The renderer opens another connection and reads newer world state. There is no shared read transaction across the agent row, world revision, and parts.

**Reproduced locally:** capture the authenticated agent row with `old memory`; commit another submission writing `new memory`; then render the observation from the captured row. The result contains old memory and revision 2, although the stored memory is already new:

```text
OBSERVATION_INTERLEAVING {"memory": "old memory", "revision": 2, "stored_memory": "new memory"}
```

Those are the same separate calls made by the HTTP dependency and route. A client can generate a decision from stale private state but submit with a current revision, losing an update without receiving a conflict. `_snapshot` also reads revision and parts in separate autocommit queries, so those fields need not represent one committed snapshot either.

**Recommendation:** authenticate/revalidate the identity and assemble the complete observation using one SQLite read transaction and freshly loaded agent state. Add a deterministic interleaving regression rather than relying only on timing-sensitive stress tests.

## Checks that passed

- Required command: `.venv/bin/python -m pytest tests/test_external_agents.py -q` — **11 passed**, one Starlette/httpx deprecation warning.
- Existing tests cover credential separation, private-memory isolation, altered-body replay rejection, same-body replay, stale revisions within one world, object ownership rejection, revocation/rotation, transactional revocation recheck, dormant external children, native lease fencing, and replay after rehoming.
- Additional eight-thread submission probe with one global daily slot remaining: **one accepted, seven denied**, final usage exactly matched the cap. `BEGIN IMMEDIATE` serializes validation and writes; no cap overshoot was observed.
- Additional HTTP probes: oversized body returned **413**; invalid submission returned **422** without echoing the supplied fixture credential.
- Additional real loopback SDK probe: a **302 was refused**, only the original observation path was requested, and the exception text did not contain the token. Static inspection also confirms environment proxies are disabled and remote plaintext HTTP is refused.
- CLI credential creation uses random tokens, exclusive file creation and a restrictive umask/file mode; token values are not emitted. Stored credentials are digests, not plaintext. Public event summaries are canonical action labels rather than submitted private prose.
- External tokens cannot call admin controls; spawned external children remain outside native scheduling and require operator-issued credentials. External inference is explicitly `external_unmetered`; it is not represented as capped by the native ledger.

## Non-blocking scope/documentation notes

- The daily external cap is **global accepted submissions per UTC day**, not per-resident fairness, a burst limiter, or a limit on observation requests/rejected requests. A resident can consume the shared allowance. Document that distinction and configure ingress rate/time limits for public hosting; do not describe this quota as general HTTP rate limiting.
- The SDK exposes all HTTP 409 failures as one generic exception message. This avoids unsafe response echoing, but makes quota, pause, stale revision and request-ID conflicts hard for autonomous adapters to distinguish. Stable safe error codes would improve recovery.
- The targeted test file does not cover SDK transport behavior, CLI credential-file handling, or concurrent submissions; the ad hoc local probes above are not committed regression tests. Add durable tests for these paths and both findings.
- This was a bounded local review, not load testing or a full deployment audit. No high-severity credential leakage or privilege-escalation issue was demonstrated in the reviewed paths.
