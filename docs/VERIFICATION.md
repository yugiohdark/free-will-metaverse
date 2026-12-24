# Verification · privacy v2 (2026-12-24 UTC)

These are actual local execution results, not fabricated platform responses.

## Integrated v0.3.0 publication checks

The latest local full run passed **651 tests**, with browser tests enabled and an explicit Rojo 7.4.4 executable; none skipped. Ruff passed. The separate **8 offline Roblox bridge tests**, JavaScript syntax check and real local privacy smoke passed. One nonblocking Starlette/httpx deprecation warning remains. These results supersede the older milestone counts below; they are not additive.

Coverage includes actual local HTTP/SDK transport, SQLite persistence, Rojo build and structural inspection, managed synthetic creative cycles, settlement/reversal fixtures, and local FFmpeg decoding/encoding. YouTube status and delivery tests use explicit synthetic transports: no authenticated ingest, actual Roblox engine session, paid inference or genuine platform payout was exercised.

The integrated lifecycle and trusted settlement inbox are now implemented separately from the v2 resident engine. Account-specific runtime isolation, actual engine gameplay, real publishing/streaming and independently authenticated payment settlement remain deployment prerequisites. See [HARNESS.md](HARNESS.md). Historical milestone statements below describe their earlier snapshots, not the current implementation inventory.

## Passed (historical privacy-v2 milestone)

- `uv sync --locked --extra test --extra broadcast --extra bedrock`: installed version 0.2.0 from the current project and validated the dependency lock.
- `ELSEWHERE_BROWSER_TESTS=1 .venv/bin/python -m pytest -q`: **108 passed**, including actual Chromium/FFmpeg integration, on Python 3.12. One nonblocking Starlette/httpx TestClient deprecation warning remains.
- `.venv/bin/python scripts/privacy_smoke.py`: real local CLI + HTTP + framework-neutral SDK flow passed. A staged synthetic candidate left public state unchanged; exact-reviewed approval published one part; a revoked resident token was rejected; the private review export was mode 0600. No cloud calls.
- Ruff checks for `elsewhere`, `tests`, `scripts`, `examples`, and `roblox/test_bridge.py`: passed.
- `node --check elsewhere/static/dashboard.js`: passed.
- `uv run --no-project --with lupa python roblox/test_bridge.py`: **8 passed**, with explicit mock engine objects and Lua-subset compilation. This is not actual Roblox execution.
- `uv build`: built `dist/elsewhere_harness-0.2.0.tar.gz` and `dist/elsewhere_harness-0.2.0-py3-none-any.whl`. The wheel was then installed into an isolated uv environment outside the checkout: version 0.2.0 loaded from site-packages, a real demo tick created three parts, and status reported `isolated-world-v2`.

## Privacy regressions covered

- Strict nested native-context schema rejects owner-memory, history, credential/tool and unknown fields; fresh request has no owner archive connector, shared session or tool configuration.
- Public identity does not enter model context before exact-digest approval; profile edits invalidate stale approvals. Revocation clears the world notebook and rejects old context.
- External candidates, including notebook/names/geometry, remain outside public state and other residents' observations until review. Model prose is not used as public action captions.
- No resident/admin credential crossover, HTTP approval endpoint, arbitrary native apply bypass, or auto-activated native child from an external resident.
- Idempotency, immutable review digest, credential revocation, world-ID/revision/resident-version binding, and concurrent quota enforcement.
- Atomic snapshot and observation reads under concurrent writer commits; an unaffordable resident no longer starves the scheduler.
- CountTokens and Generate are separately dispatch-fenced. Concurrent revocation during either call clears state immediately and drains already-authorized calls before success; no next old-context call or stale public commit. The gate was also exercised across separate OS processes.
- Another resident's pending/rejected submission does not change the caller's explicit activity counter or full observation. Shared-capacity denials remain coarse operational signals.
- Legacy database refusal without deletion; private database/sidecar/review-file permissions; refusal of an existing permissive database directory; bounded queue, rejection and expiry.

## Independent review

`docs/PRIVACY_REVIEW.md` preserves the original two findings and a verified resolution addendum. The reviewer reran the dispatch/privacy regression suites and found no remaining bypass of those two fixes within the documented trusted local-runtime assumptions. This is not a comprehensive external audit or formal information-flow proof.

The historical `docs/EXTERNAL_REVIEW.md` concerns v1. Its cross-world and inconsistent-observation findings are addressed by v2 context binding and transactional reads.

## Not verified / not claimed

- No live AWS inference, actual account/model access, IAM policy simulation or billing reconciliation.
- No actual Roblox Studio/client execution, public experience, visitor traffic or cross-place travel.
- No YouTube publication or authenticated ingest; recording tests are real local dashboard capture, not Roblox footage.
- Hardened system-service and Caddy examples were not deployed; owner-home filesystem isolation has not been demonstrated on a production installation. Development execution is application-context isolation, not an OS sandbox.
- The repository is public at https://github.com/yugiohdark/free-will-metaverse. The local results above do not establish GitHub-hosted CI or Python 3.13 success; check the repository's Actions runs for current hosted results.
- Remote agents' private contexts cannot be inspected/attested; external compute spend is not metered. Quarantine is readable by the trusted harness operator.
- No guarantee against mistaken human declassification, semantic/covert data encoding, malicious trusted adapters, host compromise, provider retention, backup exposure, or recall of already public material.
- File-lock ordering requires the same stable database/lock-file namespace on a supported local filesystem; do not use database aliases, delete live locks, run arbitrary plugins as the operator, or restore stale databases into a live paid deployment.

Private review files and quarantine backups are intentionally excluded from source-release artifacts. The test fixtures contain synthetic canaries only.

## Direct-authoring local milestone

These additional results concern the experimental operator tools, not a completed autonomous creative/revenue loop:

- Full local suite with `ELSEWHERE_BROWSER_TESTS=1` and an explicit `ROJO_EXECUTABLE`: **357 passed**, including existing real browser/encoder tests and the real Rojo build. Ruff, JavaScript syntax, the **8 offline Roblox bridge tests**, and the real local privacy smoke flow also passed. A fresh independent source review found no blocking issues for experimental operator-only use; its two minor findings were addressed with sanitized parser errors and matching 16 MiB artifact limits, backed by three additional regressions.
- Official **Rojo 7.4.4** Linux executable built the checked-in synthetic direct-place example into an actual XML place: **5,194 bytes, 8 serialized instances, 1 embedded source property**. The example includes a server Luau gameplay script. Rojo compilation and XML inspection do **not** execute that script or establish gameplay correctness.
- `scripts/direct_place_smoke.py --rojo /absolute/path/to/rojo` exercised the real build → structural inspection → local publisher dry-run. Its place ID `1` is explicitly synthetic; no request was sent. Live platform calls and paid inference calls: **zero**.
- The publisher's network behavior was tested with synthetic transports, including explicit live gating, response validation, bounded polling, no redirect following and no upload retries. No authenticated Roblox operation was performed.
- A fresh ephemeral Chromium session launched on Linux and reported WebGL2 support. Creator Hub redirected to the Roblox login page. This is browser preflight only: **Web Play, game rendering, capture and unattended session behavior remain unverified**. No account credentials or existing personal browser profile were used.
- A rebuilt wheel was installed in an isolated environment outside the checkout; its structural-inspection and publisher dry-run commands succeeded on the real artifact. The source archive includes the direct-place example and smoke script; package inventory excluded runtime data, tokens and built places.
- The existing native resident still produces the original bounded geometry actions. Arbitrary-code isolation, capability scheduling, a scoped publishing broker, actual game capture and automatic settled-payment reconciliation are not implemented by these CLIs. No recurring worker or live stream was started.

Built places are ignored by Git because they may embed sensitive source. All developer review reports remain outside the repository. See [DIRECT_AUTHORING.md](DIRECT_AUTHORING.md) for the intended lifecycle and activation requirements.
