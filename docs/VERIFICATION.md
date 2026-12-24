# Verification · source-authoring harness 0.4

## Executed locally

- Full retained-feature suite: **636 passed**, no skips, with explicit Rojo 7.4.4 and local FFmpeg available.
- Ruff, locked dependency validation and Git whitespace checks passed.
- Real HTTP/SDK/remote-worker smoke passed: external quarantine and exact CLI approval, actual Rojo build and artifact transfer, structural inspection, correctly blocked unconfigured publication, two synthetic managed cycles, credential rotation, synthetic receipt deduplication/reversal and persistence after restart.
- Creative-freedom regressions cover unchanged artistic text, a configurable model output budget and a real scriptless sculpture build with no mandatory floor or spawn.
- Independent delta review found no blocking regressions and reproduced the preceding 609-test tree in a clean environment. Its preexisting CLI-exit warning was then fixed: bounded runner/local-worker/remote-worker commands report blocked/failed/uncertain outcomes with nonzero exit status. The final 636-test run includes 27 new exit-status regressions, real CLI subprocess checks and unchanged forever-mode interruption behavior.

These are local execution results, not live Roblox or YouTube evidence. No paid inference, platform uploads, authenticated gameplay, streams, payouts or money transfers occurred.

## Refactor scope

Application source under `elsewhere/` decreased from **6,499 to 3,905 physical lines (about 40%)**, including the new shared IO module and excluding tests/docs. This is a genuine reduction, not a claimed 50% or a minification result. Dependencies in the lock decreased from 38 to 24 packages across all extras. The clean 0.4.0 wheel passed its CLI checks and the full local HTTP/build/ledger smoke outside the checkout, with no legacy modules included.

The older geometry implementation, dashboard, snapshot bridge, duplicate resident API and their feature-specific tests were removed. All source-authoring, lifecycle, funding, platform-adapter and publication tests were retained; the publisher isolation test now targets the current agent modules. New regressions cover shared file/process IO and strict configuration paths.

The native author no longer imposes a small-game/floor/spawn template. Static work may have no scripts. Permissions, quarantine for unknown external context, budgets, scoped leases and same-artifact release evidence remain enforced. Shared helpers replace duplicate file reads, JSON validation, token validation and process-pipe handling. No legacy migration layer is maintained.

## What is not established

Local structural checks are not engine gameplay, privacy approval or a hostile-code sandbox. Trusted subprocess adapters require dedicated deployment isolation. Roblox account/audience verification, real runtime capture, authenticated YouTube delivery, real model billing and genuine settled-payment authentication still require authorized platform-specific acceptance. The settlement inbox trusts its upstream source; it neither authenticates bank records nor transfers funds.

GitHub CI is configured to install pinned Rojo and run the retained workflow on Python 3.12/3.13. Local results do not establish a hosted CI result. Older verification milestones are in Git history, not a second maintained implementation.
