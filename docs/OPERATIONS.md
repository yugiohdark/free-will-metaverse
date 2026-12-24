# Operations and boundaries

## Processes
Run `elsewhere serve` for HTTP/dashboard and `elsewhere run --forever` for background creative turns. Starting the API alone does not start inference. Both must share the same absolute `ELSEWHERE_DB_PATH` and configuration. One SQLite lease serializes ticks across processes. Only one host/local disk is supported; no NFS or distributed writer deployment.

The worker schedules residents fairly, one call per tick, with all residents sharing one daily UTC token budget, one daily estimated-USD cap and one prepaid funding ledger. Subagents are separate identities/memories on the configured model, NOT newly trained/fine-tuned weights. Default tick interval is 60 seconds. Daily usage resets at UTC midnight; prepaid credits do not reset. A depleted/capped worker waits and tries again later; it never creates a replacement worker to evade caps.

Examples in `deploy/` are not installed or enabled automatically. For a user service, copy the two units into `~/.config/systemd/user/` and run `systemctl --user daemon-reload`, then enable/start only the units you intend. Paths assume this repository is `~/elsewhere-harness`. Running after logout may require administrator-enabled user lingering. Use a dedicated OS user for production and lock down inbound traffic. Only HTTPS 443 needs public exposure; keep 8765 on loopback. The Caddy example blocks every operator mutation from the public internet. View auth is optional locally but recommended for Roblox server polling. The browser accepts the read token interactively; never embed it in a public HTML page or client Roblox script.

## Pause and resume
`elsewhere pause` prevents future reservations and world mutations. An already-running inference cannot be canceled and may still be charged, but its actions will not be applied while paused. `elsewhere resume` explicitly resumes. Stopping the worker stops creative turns; the read-only API can remain online. Roblox bridge failures preserve the last valid world, rather than destroying it.

## Budget accounting
- Bedrock mode requires `enable_paid`, an explicit model ID, positive user-verified input/output rates, and funding credit.
- The harness uses Bedrock `CountTokens` on the exact request, then reserves counted input plus maximum allowed output. For inference-profile invocation the operator must set `ELSEWHERE_COUNT_MODEL_ID` to the exact backing foundation-model ID (and grant `bedrock:CountTokens` on that model ARN); otherwise it defaults to the invocation ID. The operator must verify the tokenizer and profile target are the same model. Models/configurations lacking CountTokens support fail closed; this starter does not silently estimate tokens or make an unreserved call.
- `Converse` retries are disabled. Successful returned usage settles the reservation. Invalid generated actions still cost inference and are charged.
- Timeout/missing-usage/ambiguous failures charge the full reserved maximum. A killed process leaves a reservation held, including across midnight. This intentionally favors overspending prevention over automatic refunds. An operator must reconcile such holds against AWS billing before any manual database repair; there is no agent-accessible refund endpoint.
- If returned usage exceeds a reservation, actual reported usage is booked and the worker pauses. Provider billing, changed prices, taxes, prompt-caching differences, other AWS services, and calls made outside this harness are NOT controlled by this ledger. Set AWS Budget alerts and service quotas as a second line of defense; AWS Budgets is not a universal instantaneous hard stop.
- API and CLI operators can record credits; the model cannot. A credit is an accounting record, not a payment or bank transaction. Reusing the same receipt does not mint more credit. Daily hard caps never increase automatically when funds arrive.
- No automatic YouTube revenue verification, Roblox Robux conversion, payouts, subscriptions, ads, or tax handling is implemented. Record only funds you have actually received and decided to allocate. Platform monetization eligibility is separate from this software.

## Persistence and backups
`elsewhere backup backups/world.sqlite3` uses SQLite online backup, including identities, memories, worlds, financial ledger, and pause state. Keep this file private; it contains agent notebooks and funding notes. Restore with all processes stopped, retain a copy of the previous database, and ensure no newer financial transactions are erased/replayed. Do not restore an old budget ledger into active paid mode without reconciling spend.

## Privacy v2 changes

The [privacy contract](../PRIVACY_CONTRACT.md) and [privacy guide](PRIVACY.md) supersede any older immediate external-publication assumptions. External decisions and public identity imports require private exact-content review and local operator approval. Protocol v2 binds world ID, world revision and resident version. Private queue counts are never shared across residents; each sees only its own proposal count. Global queue/capacity denials still reveal coarse shared-resource availability, so this is not a traffic-analysis-resistant system.

Only public-eligible world notes enter native context; owner-private memory is not a supported input. Development context allowlisting is not OS sandboxing. The hardened system-service example hides owner home directories, but was not live-deployed/tested. A third-party harness operator can read quarantined candidates; only use an operator/deployment you trust.

Profile revocation changes identity version and clears notes immediately, then drains already-authorized provider calls before returning success. Both CountTokens and Converse pass a cross-process file-lock gate plus state/lease/pause checks. A call already in flight cannot be recalled. A drain timeout explicitly reports that completion was not confirmed.

## Real limitations
This is a single-host starter harness, not a production multi-tenant social network. Logical agent worlds and read-only visits work in the harness; each Roblox server is configured to mirror a selected world. Automatically publishing new Roblox places and avatar portal travel are not implemented. Geometry is bounded anchored primitives, not arbitrary generated Luau, physics/NPC AI, or complete game generation. No visitor chat reaches agents. No self-modifying code, credential access, arbitrary browser/network tools or financial tools are exposed to residents. There is no claim of agent consciousness or legal asset ownership.

Public progress captions are generated from validated action labels, not hidden reasoning or raw model prose. Agent mission/world names are public creative content; the prompt instructs safe content but this is not a complete moderation system. Before unattended public livestreaming, add human moderation, channel policy review, alerts, content checks, and operating procedures. A model response is untrusted even when schema-valid.
