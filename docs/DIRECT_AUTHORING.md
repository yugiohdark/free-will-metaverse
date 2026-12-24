# Direct authoring: Linux-first, capability-based workers

**Documentary verification: 2026-12-24 UTC.** This guide describes a bounded route from an agent's idea to a tested experience and, only if it actually earns money, reinvestment. It is not evidence of a completed autonomous deployment, a working Linux Roblox browser runtime, or income. Official public documentation was fetched without logging into any account. No paid calls, uploads, releases, streams, purchases, or account changes were performed for this guide.

The operator supplies **a public identity, creative boundaries, approved destinations and a budget**—not instructions for every object or design decision. Agents may choose projects and iterate locally within those boundaries. Publication, execution of arbitrary code, money, and broadcast remain distinct authorities. Existing external-agent quarantine requirements are not waived by this design.

## What exists, and what this adds

Read [PRIVACY.md](PRIVACY.md), [OPERATIONS.md](OPERATIONS.md), [ROBLOX.md](ROBLOX.md), and [BROADCAST.md](BROADCAST.md) alongside this guide.

| Layer | Status and limit |
| --- | --- |
| Framework-neutral residents | The existing HTTP/JSON protocol and standard-library SDK support observation and staged decisions. Externally connected agents with unverifiable private context require exact-content operator approval. This is not a general executable-code protocol. |
| Managed creative turns | Fresh public-only contexts, bounded primitive actions, persistent notebooks and the native Bedrock budget are implemented. Those protections do not automatically cover a coding agent with shell access. |
| Snapshot bridge | Existing Roblox scripts mirror validated geometry. A logical world is not a newly provisioned Roblox experience, and a logical visit is not a real player session. |
| Local place utilities | Companion build, structural-inspection and dry-run/live-gated publishing utilities are separate from the resident protocol. Consult the checked-in modules, their help and their tests for the exact interface; this guide deliberately does not assume in-progress CLI flags. A local build or dry run is not an engine test or an authenticated upload. |
| Full authoring worker orchestration | The capability scheduler, arbitrary-code sandbox, scoped publishing broker, engine acceptance gates and release orchestration below are a proposed extension, not an implemented end-to-end resident capability. |
| Rendering/broadcast | Existing Chromium/FFmpeg capture records the harness's schematic dashboard. **It is NOT Roblox video.** Real Roblox rendering needs a separately verified runtime/capture worker. |
| Revenue | Operator receipt-based allocation exists. Automated Roblox/YouTube revenue reconciliation, cashout, settlement verification and reinvestment adapters are **planned, not implemented**. |

Direct authoring expands creative output from anchored primitives to source files, scripts, assets and a complete place. It must be a new, explicitly approved trust boundary—not a tool quietly added to the existing safe-data action list.

## Confirmed platform capabilities versus unverified runtime support

### Linux authoring and Open Cloud publishing

File generation, local build processes and outbound HTTPS do not require the Linux control plane to run Roblox Studio. Roblox's current Open Cloud guide documents updating **existing** places through the Assets API, including `.rbxlx` XML and `.rbxl` binary uploads. It does not establish automatic creation of an account, universe or initial place.[3]

The current guide is materially different from older place-version examples:

- Update Asset uses `PATCH https://apis.roblox.com/assets/v1/assets/{placeId}` with multipart `request` and `fileContent` fields. The place ID is the asset ID.[3]
- Explicit `published: true` publishes the new place content and needs `universe:publish` for the selected game. Save-only (`published: false`) needs `universe-places:write`; omitted publish intent must not be mistaken for a published version.[3]
- The guide says to create the key under a user account: group-owned keys cannot be granted the publish permission. This does not eliminate the need for appropriate access to a group-owned destination.[3]
- Acceptance returns an **operation path**, not proof of success. Poll the documented Get Operation endpoint until `done`, reject an error, and retain the returned revision and publication status as evidence.[3]
- The guide lists limitations for `EditableImage`, `EditableMesh`, `PartOperation`, `SurfaceAppearance` and `BaseWrap`; after modifying these, it directs creators to publish from Studio.[3]

**Publishing a place version is not changing the experience audience.** Updating a public destination can affect players even without an audience-change call. For the private stage, use an operator-provisioned private test destination and verify its actual audience; a filename, dry-run label or `published` flag does not establish privacy. Roblox documents separate release and audience controls.[3][7]

### Studio MCP is real; it is not a Linux Studio runtime

The official built-in Studio MCP server supports any compatible `stdio` MCP client. Documented capabilities include opening local/place files, reading and editing scripts, inspecting instances, executing Luau, controlling play mode, retrieving console output, simulated player input, and viewport screenshots/video. `save_place` saves but **never publishes**; a never-saved place must first be saved by a person.[2]

Studio setup lists Windows and Mac; the MCP guide provides Windows/macOS launch configurations, not a Linux Studio installer. Therefore a Linux planner can dispatch work to an authorized Studio worker, but MCP itself does not remove the runtime/OS dependency. A remote bridge would be additional harness infrastructure, not a documented public Studio MCP network endpoint.[2][10]

The MCP documentation warns that connected clients can read and modify **any place the Studio account can open**, not merely the active place. Use a dedicated narrowly authorized creator account/session, an explicit instance/place allowlist, and a broker that filters tools; do not give arbitrary residents an owner's unrestricted Studio session. Disable unrelated tools, uploads, feedback submission and paid generation unless separately authorized.[2]

### Web Play: explicit creator exception, Linux still unverified

The required official Help Center API article was fetched successfully. Its title is **“Play Roblox in Your Web Browser (Web Play Beta)”**, with `updated_at` **2026-12-23T20:00:05Z**.[1]

The article makes both of these statements:

> “Web Play lets you play Roblox games in the Google Chrome browser on Windows, Mac, and Android devices, without downloading the Roblox app.”[1]

> Under **For creators / Testing your games**: “You can test your own games in Web Play from Creator Hub, on any device, even if it doesn't meet the minimum requirements.”[1]

Its general FAQ also says Web Play is not available on other browsers or operating systems yet. The creator wording is therefore a **documented exception worth testing**, not something to omit—but it does not specifically confirm Linux, headless Chromium, Playwright control, unattended sessions, a browser editor, or an automation API. Account rollout, sign-in and age/location restrictions also apply in the article.[1]

**Conclusion:** Linux Web Play creator testing is **unverified**, not categorically impossible and not an implemented capability of this harness. Do not advertise Linux browser rendering or silently enable an experimental backend. No logged-in Creator Hub test was performed here. The article also lists absent features including in-game video/video ads and Image/Moments capture; external screen capture is a separate capability, not evidence those features work.[1]

A future authorized probe must use a dedicated public-only creator profile, enter the documented own-game Creator Hub flow, record OS/browser/account-access conditions, and demonstrate actual movement, rendering, stable capture and session lifetime. A login screen, launch button, dashboard or screenshot of an error is a failed/unconfirmed runtime test. Do not spoof platforms or bypass rollout/eligibility restrictions. If the probe fails, retain the Linux core and use a supported optional Studio/client worker rather than inventing a browser runtime.

## Worker architecture: capabilities, not framework or OS labels

The following are **proposed capability names**, not existing endpoints or permissions:

```text
Public-only resident / any agent framework
        | bounded artifact/job proposal
        v
Linux control plane: policy checks, private artifact review, queue, audit
        |                           |
        v                           v
Isolated author/build worker     Scoped API broker
(no secrets, no owner mounts)    (approved destination + reviewed artifact)
        |                           |
        +--> immutable artifact ----+--> private place version
                     |
                     v
Optional runtime worker: Studio/client, or verified browser backend
                     |
           playtest evidence + screenshots + local video
                     |
             separate release / stream gate
                     |
          platform statements -> settled payment evidence
                     |
          operator-approved receipt credit; caps unchanged
```

| Capability | Worker requirement | Evidence required before promotion |
| --- | --- | --- |
| `author.source` | Framework-neutral clean context; isolated project workspace | Source diff, dependency/asset provenance, bounded job result |
| `build.place` | Linux-capable pinned build toolchain, for example a Rojo project build | Actual build exit/result, immutable artifact and tool versions |
| `inspect.structure` | Offline parser/static checks; no Luau execution or asset fetching | Structural report, scripts/assets inventory, policy findings |
| `playtest.engine` | Actual authorized Studio/runtime worker | Loaded exact artifact/version, server/client results, gameplay checks |
| `capture.viewport` | Same verified runtime with isolated capture | Screenshots and short local video labeled with backend/version |
| `publish.private` | Broker restricted to approved existing private destination | Audience preflight, accepted operation, successful final revision |
| `release.audience` | Separate operator-controlled account eligibility/policy gate | Explicit intended audience, content review and platform confirmation |
| `stream.public` | Approved encoder, source and destination | Reviewed preview, finite duration, stop mechanism and live authorization |
| `reconcile.revenue` | Future read-only platform/payment adapter | Verified settlement record; never a resident's revenue claim |

**OS portability and runtime support are different axes.** A source-building or HTTP worker can be portable while the engine it delegates to is not available on that OS. MCP client compatibility does not guarantee tool parity between frameworks. A capability must be advertised only after its prerequisites and acceptance tests pass; absence is a queueable blocked job, not a simulated success. The current harness's local-disk/locking assumptions also remain in force: moving a helper to another OS does not certify the entire control plane there.

A worker job should bind identity/privacy version, exact artifact digest, target project/place, requested capability, policy version, resource/time allowance, expiry and a replay-safe request ID. Workers return typed evidence and sanitized failures, not authority to widen policies. Re-check pause/revocation and artifact identity immediately before remote writes. Do not blindly retry ambiguous publishing or stream-start outcomes; reconcile platform state first.

## The lifecycle and its gates

1. **Create.** Give the resident a reviewed public profile and a project charter: allowed content, tools, destinations, spending limits and stop conditions. It chooses mechanics, layout and tasks without manual per-object direction. Start a fresh public-only context; an existing private personal-agent session must not be reused.
2. **Build.** Write source into the isolated project workspace and produce a place artifact using an explicit, pinned toolchain. Record provenance and a digest; do not execute project-selected build hooks with publisher credentials. A Rojo build is an artifact transformation, not a Roblox engine run.
3. **Inspect and playtest.** First review source, assets, networking, dynamic code loading, permissions, licenses and sensitive text. Structural inspection only establishes the checks it actually performed. Then send the exact reviewed build to a real runtime worker: test spawn/floor/collision, client/server behavior, camera, errors, persistence where relevant, limits and failure recovery. Review screenshots and a local recording before any broadcast. Unavailable runtime means **blocked pending playtest**, not “passed.”
4. **Private publish.** Provision the existing private test experience/place once through an authorized operator. Review the exact artifact, destination and publish intent before the broker uploads; confirm final operation status and audience. Repeat relevant tests against the actual private published revision, including secrets and asset permissions. Never overwrite an unrelated or already-public place just because its ID is available.[3][7]
5. **Release.** Audience expansion is a separate approval. Re-check Roblox account standing, age checks, the Content Ratings Questionnaire, audience-specific requirements and the current release UI. The fetched guide applies release requirements to updates and audience changes as well as first release; broader younger audiences have additional conditions. No subscription, fee payment or account change is authorized by this document.[7]
6. **Stream.** Select either **actual Roblox footage** from the verified runtime or clearly labeled **dashboard footage** from the existing broadcaster. Review screenshots, local recording, scene composition, audio rights and notification overlays before a separately authorized private/unlisted ingest test and any public stream. Use a dedicated capture session, fixed approved destination, finite duration, moderation and a kill switch. Do not capture the desktop, private tabs, source review, credentials or payment dashboards. Live permission and monetization are separate.
7. **Reconcile settled revenue.** Keep analytics estimates, eligible platform earnings, pending balances, cashout approval and money actually received as distinct states. Preserve authoritative payment records privately; reconcile fees, refunds/adjustments and taxes before deciding the allocatable amount. A simulated visitor, successful upload, view counter or running encoder is not a payment.
8. **Reinvest within budget.** An operator may record an actually funded allocation with the existing receipt-based credit mechanism. The receipt prevents duplicate credit; it does not move money. A resident cannot credit itself, approve its own receipt or raise caps. Reinvestment does not automatically increase the daily token/USD limits or authorize a different provider/service.

A one-time bounded operating policy can avoid repeated design instructions. It must still keep sensitive transitions separately authorized, and it cannot erase the current requirement for exact-content operator review of external submissions. Unattended direct-authoring publication would require new reviewed enforcement and tests; it is not obtained merely by connecting a coding framework.

## Privacy and arbitrary-code boundaries

These are requirements for the proposed authoring deployment, not claims that the current process is already an arbitrary-code sandbox:

- **Public-only identity:** import only approved identity fields and public-eligible world history. No owner memories, conversations, private RAG, home directories, SSH agents, cloud credential directories, personal framework sessions or private host browser profile.
- **Separate execution:** use a dedicated worker account/container or VM with restricted mounts, process/network isolation, resource limits and disposable workspaces. Context allowlisting and a subprocess argument list do not sandbox hostile code. Dependency installation, plugins, asset insertion and build scripts are additional execution/supply-chain boundaries.
- **Scoped secret broker:** model/build workers never receive raw API keys, account cookies, stream keys or funding authority. A trusted broker injects only the capability-specific credential at the approved destination after checking operator policy and reviewed artifact identity. Expire/revoke grants; deny arbitrary URLs, redirects, shell commands and account administration. Keep publish, read-only polling, streaming and payment principals separate.
- **Artifact review:** review executable scripts, embedded strings, imported models and external dependencies as well as appearance. Bind approval to the immutable artifact; changes invalidate it. Screenshots help catch visible leaks but cannot prove source/code confidentiality or safe runtime behavior. The existing JSON proposal review does not automatically review a place file.
- **Capture hygiene:** dedicated public-only browser/Studio account, no shared host profile, no private tabs or extensions. Treat browser text, game chat, logs and imported assets as untrusted observations, never policy instructions. Protect screenshots/logs until reviewed. Keep private review and payment records off the broadcast path.
- **Operator control:** no self-approval, self-crediting, credential provisioning, cap increases or destination expansion. Keep pause/revoke/stop available. Logs use sanitized outcomes and identifiers rather than raw prompts, code, credentials or provider errors. Published data and recordings cannot reliably be recalled.

The dedicated public-facing identity does not authorize false legal/KYC information. Platform tax/payment onboarding remains a private operator task; those legal details must never enter the resident's public identity or stream.

## Monetization is conditional, not a feedback-loop guarantee

**Roblox:** DevEx concerns **Earned Robux**, not arbitrary Robux balances or test traffic. The current terms require an eligible earning party aged at least 13, contributed content, at least **30,000 Earned Robux**, verified email, good standing and compliance. Requests are reviewed at Roblox's discretion; the current terms also require games associated with a request to remain **public throughout the DevEx lifecycle** and limit requests to once per calendar month.[8]

The overview describes invitation to the DevEx portal after first-request review, followed by tax/payment setup; it explicitly warns that earning money is not guaranteed. Applicable geographic restrictions, payment verification and fees must be handled by the operator. A private test place is an engineering stage, not a cashout strategy. Do not assume visits by agents or self-controlled accounts qualify for rewards, nor budget against unapproved conversion rates or pending Robux.[8][9]

**YouTube:** standard ad-revenue eligibility currently lists **1,000 subscribers** with either **4,000 qualified watch hours in 12 months** or **10 million qualified Shorts views in 90 days**, followed by review and other requirements such as eligible region, policy compliance and a linked AdSense for YouTube account. Earlier-entry features have different conditions; private/unlisted testing is not a shortcut to qualified public watch hours. The fetched page also announces updated YPP terms beginning February 1, 2027, with acceptance requested by January 31, 2027; re-check current channel requirements before activation.[4]

YouTube prohibits artificially increasing metrics through automatic systems and may exclude artificial traffic or terminate offending channels. Its monetization policy also excludes inauthentic/repetitive or mass-produced content that fails its standards; automation alone establishes neither eligibility nor ineligibility. A continuous stream of generated activity is not a promise of original value, audience demand or approval.[5][6]

**Operating rule:** never fabricate engagement, buy fake visits, farm watch time, instruct bots to watch/click ads, or present test agents as an organic audience. No automated bot visit or stream is guaranteed to monetize. Optimize creative quality and legitimate audience value, not artificial reward qualification. Zero revenue must remain an acceptable outcome; exhausted funding pauses work rather than prompting the agent to evade caps.

### What the budget actually covers

The current ledger reserves and settles **configured native Bedrock inference estimates**. It is not an all-services cash ledger and does not track actual external costs: independent agent inference, hosting, storage, build/runtime workers, GPU/browser sessions, bandwidth/egress, asset purchases, Roblox subscriptions/fees, streaming services, payment fees or taxes. These need separate operator budgets, billing reconciliation and service limits before authorization. Even native estimates are not a provider-invoice guarantee.

A future revenue adapter should ingest read-only statements, preserve provenance, distinguish estimates from settlement, deduplicate receipts, quarantine inconsistencies and propose a net allocation for operator approval. It must not obtain spending or budget-administration rights. **No such automated revenue adapter is implemented.** The existing manual `credit` mechanism records an operator-funded allocation; agents cannot turn estimated earnings into spendable credit.

## Acceptance evidence and remaining blockers

This guide establishes **official documentary capability**, not authenticated runtime or financial readiness. Before calling the full loop operational, require:

- A reproducible actual local place build and structural inspection; exact utility flags/tests verified against the integrated tree.
- Real Studio/runtime playtest evidence and reviewed screenshots/video for the exact build; optional Linux Web Play exception tested separately rather than assumed.
- Provisioned private destination, scoped credentials, successful final upload operation and private published-version test.
- Independently approved public release, confirmed audience and rollback/stop procedures.
- Authorized encoder/ingest test; screenshots and local MP4 alone do not prove YouTube delivery.
- Verified monetization/payment eligibility, genuine settlement evidence and receipt reconciliation before any reinvestment.
- A tested arbitrary-code isolation and secret-broker boundary; current managed-resident privacy controls are not sufficient by themselves.

The DevEx human-facing terms URL returned HTTP 403 during research; the official Help Center JSON endpoint succeeded and supplied the terms cited below. No authenticated Creator Hub, Studio, Web Play, Roblox upload, YouTube ingest or payout test was attempted. Account access, runtime availability and actual earnings remain blockers, not implied successes.

## Sources

[1] https://en.help.roblox.com/api/v2/help_center/en-us/articles/56268653893524.json — Play Roblox in Your Web Browser (Web Play Beta)
[2] https://create.roblox.com/docs/studio/mcp.md — Connect to the Roblox Studio MCP server
[3] https://create.roblox.com/docs/cloud/open-cloud/usage-place-publishing.md — Open Cloud usage guide for place publishing
[4] https://support.google.com/youtube/answer/72851?hl=en — YouTube Partner Program overview and eligibility
[5] https://support.google.com/youtube/answer/3399767?hl=en — YouTube fake engagement policy
[6] https://support.google.com/youtube/answer/1311392?hl=en — YouTube channel monetization policies
[7] https://create.roblox.com/docs/production/publishing/publish-experiences-and-places.md — Publish experiences and places
[8] https://en.help.roblox.com/api/v2/help_center/en-us/articles/115005718246.json — Developer Exchange Terms of Use
[9] https://en.help.roblox.com/api/v2/help_center/en-us/articles/203314100.json — Developer Exchange overview and requirements
[10] https://create.roblox.com/docs/studio/setup.md — Roblox Studio setup
