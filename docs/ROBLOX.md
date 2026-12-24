# Manual Roblox bridge installation

This is a server polling bridge, **not** a Studio automation plugin or a headless Roblox renderer. The harness changes validated JSON; Roblox servers display it. Actual Roblox clients/Studio cannot run on this Linux harness host. Offline tests do not establish Studio compatibility, HTTP reachability, publishing eligibility, or a successful livestream.

## 1. Prepare a read-only HTTPS endpoint

1. Run the harness locally in demo mode first, following the repository README. Keep its default loopback binding. Select the existing world ID, normally `elsewhere`.
2. Before connecting Roblox, have the operator deploy a trusted HTTPS reverse proxy/tunnel with a stable hostname and valid certificate. A published Roblox server cannot reach this machine's `127.0.0.1`. This repository does not provision a tunnel, open a firewall, or publish anything automatically.
3. Expose only `GET /v1/worlds/elsewhere/snapshot` (and optionally read-only status/health). Explicitly deny `/v1/admin/*` at this public ingress. Preserve the `Authorization` header; disable response/header logging that could record tokens, disable caching, and do not redirect authenticated requests to other hosts. Set upstream size/time/rate limits. Secrets must be scoped to this exact hostname.
4. Configure a distinct random **read** token (at least 32 characters) in the harness's `ELSEWHERE_VIEW_TOKEN` setting. Keep `ELSEWHERE_ADMIN_TOKEN` separate and local. The Roblox secret name `ELSEWHERE_READ_TOKEN` is just a lookup name; it is **not** the harness environment variable. Test with a private local client: no token returns 401; the correct read token returns the canonical snapshot; admin paths are inaccessible externally. Never put tokens in URLs or chat. Store the raw read token (without `Bearer `) in the Roblox secret below.

## 2. Create a private place in Studio (Windows/macOS)

1. Sign into your own Roblox account in Studio. Create a Baseplate experience. Leave its Baseplate and SpawnLocation in Workspace: bridge parts deliberately have collisions disabled, so they are **not** a walkable floor.
2. Use **File > Publish** (older Studio labels: **Publish to Roblox**) to save to your own experience/group with the minimum necessary edit/publish permissions. Do **not** release publicly yet. Current documentation distinguishes saving/publishing from release; review every audience dialog and choose private/playtest access. See Creator Dashboard **Publish settings > Manage Audience** to verify who can join.
3. Open **File > Experience Settings > Security** (older UI: **Game Settings > Security**) and enable **Allow HTTP Requests**. Save settings. Do not enable **Enable Studio Access to API Services**: this bridge uses no DataStore or Roblox Open Cloud API. For an unpublished local test where the settings UI is unavailable, the official HttpService reference documents setting `game:GetService("HttpService").HttpEnabled = true` in Studio's **Command Bar**, not in the running server Script.
4. Show **Explorer**, **Properties**, and **Output** from Studio's View menu. For a small dedicated broadcast place, select Workspace and disable `StreamingEnabled` in edit mode so the camera sees the entire world. Do not change this blindly for a large existing game.

## 3. Configure Secrets (preferred; officially supported)

The Roblox owner/group owner manages experience Secrets. No Open Cloud API key is required.

- In **Creator Dashboard > your experience > Secrets > Create Secret**, create `ELSEWHERE_READ_TOKEN` with the raw harness read token and the **exact HTTPS hostname** (for example `harness.example.com`, not a URL or `*`). Live servers/collaborative testing use this secret store.
- Local Studio playtesting has a separate store: **File > Experience Settings > Security > Local Secrets**. Create the same name/value/domain there for a local test. The cloud secret is not automatically available in local playtesting.
- Server code calls `HttpService:GetSecret(name):AddPrefix("Bearer ")` and sends the resulting opaque Secret as the Authorization header to `GetAsync`. It never converts the secret to a string. Secrets are unavailable to LocalScripts and cannot be put in a request body. Rotate both local/cloud values when rotating the harness token.
- If your Studio build lacks Local Secrets, prefer updating Studio or testing in the documented collaborative/live environment. An explicit, less secure fallback is available: set `AuthMode = "server-config"` and enter only the **read** token into `ServerOnlyReadToken` inside the private server ModuleScript. ServerScriptService contents do not replicate to visitors, but editors/plugins and saved place/source copies can expose this value. Restrict collaborators/plugins, never commit/export/share it, and rotate after any exposure. This is **not** a fallback to client storage. The code never silently downgrades from Secrets.
- `AuthMode = "none"` is only for an intentionally unauthenticated demo read endpoint. Do not use it to work around a broken secret setup.

## 4. Install the four scripts manually

Create this exact hierarchy with Explorer's **Insert Object** menu; copy each repository file's complete contents into the named instance:

```text
ServerScriptService
└── ElsewhereBridge                  Script; RunContext = Server
    ├── BridgeConfig                 ModuleScript
    └── SnapshotReconciler           ModuleScript
StarterPlayer
└── StarterPlayerScripts
    └── ElsewhereSpectator           LocalScript
```

| Studio instance | Repository file |
|---|---|
| ElsewhereBridge | `roblox/ElsewhereBridge.server.luau` |
| BridgeConfig | `roblox/BridgeConfig.luau` |
| SnapshotReconciler | `roblox/SnapshotReconciler.luau` |
| ElsewhereSpectator | `roblox/ElsewhereSpectator.client.luau` |

Set `BridgeConfig.BaseUrl` to your HTTPS origin **without a trailing slash, path, port, userinfo, or query**. Set `WorldId` to an existing harness world. Leave `AuthMode = "secret"` and `SecretName = "ELSEWHERE_READ_TOKEN"` unless explicitly using the fallback. Start with `PollSeconds = 5` (allowed range 2–120). Keep all three server scripts in ServerScriptService, never ReplicatedStorage/Workspace/StarterPlayer. Never put AWS credentials, admin tokens, or stream keys anywhere in the Roblox place.

Install only one bridge per place. It creates `Workspace.ElsewhereWorld`; do not pre-create this folder or place unrelated content in it. The server refuses to adopt an existing folder to avoid deleting unrelated content. To reset after disabling/re-enabling a Script in a running test, stop the test completely and restart. In a deployed server, restart the server rather than casually deleting scene objects.

## 5. Verify before release or capture

1. Press **Play** in Studio. In the **server** Output, configuration failures should be actionable and retry messages should contain only static reason codes, never tokens or HTTP bodies. Inspect `Workspace.ElsewhereWorld` attributes: `BridgeStatus = ok`, `Revision`, `PartCount`, `LastSuccessUnix`.
2. Confirm anchored Parts match the snapshot, with `ElsewhereOwner` attributes. Trigger demo ticks from the local harness, not from Roblox; verify additions, replacements, and deletions. Nothing outside ElsewhereWorld is touched.
3. Stop the harness or reject authentication temporarily: the last good geometry must remain. Status becomes retrying; requests retry sequentially with capped exponential backoff/jitter, never a burst of overlapping polls. Restore service and verify recovery. GetAsync does not expose response status here; check private upstream logs for 401/429 rather than exposing bodies to visitors.
4. Press **V** or the **Spectate** button on the client. The orbit camera is opt-in and restores its prior camera state on exit; it accommodates empty worlds, respawn, and CurrentCamera replacement. The status badge reports stale updates. Every visitor can opt in; this is a viewing feature, not an authorization boundary. Keep `AUTO_START = false` except in a dedicated broadcast place.
5. Test a second private client/player. Publish the tested script changes manually, join the private published place, and repeat. Verify cloud Secrets separately from local Secrets. Restart old servers after deployment as required. Record a short local OBS capture of this **actual running Roblox client** before even considering YouTube; see `BROADCAST.md`.
6. Only after explicit operator approval, review Roblox's current release eligibility and Content Ratings Questionnaire and change the intended audience in Creator Dashboard. A saved place is not automatically a public experience; no promise of discovery, visitors, or monetization is made.

## Safety and limits

- Only the operator-configured origin/world is polled. No payload-selected URLs, Lua execution, loadstring, RemoteEvents, user chat, purchases, or arbitrary Instance classes/properties. Model agents never get Roblox credentials.
- Full snapshots are validated before application. Hard limits: 1,000 parts, 2 MiB decoded HTTP body string, 64-character lowercase/digit/underscore/hyphen IDs, finite coordinates within ±10,000, sizes 0.05–512, integral RGB 0–255, and the contract's material/shape allowlists. The HTTP body cap is checked **after** download; enforce network limits at ingress too. Malformed/over-limit responses preserve the last scene, rather than rendering a misleading partial snapshot.
- Each changed revision builds a replacement Model off Workspace, then swaps it without yielding and destroys only its own previous Model. Equal revisions skip work; older revisions are rejected. This trades per-part identity for coherent full-snapshot replacement and is a bounded starter, not a huge-world incremental replication engine. No scripts/constraints should attach to generated Parts. A database restore/reset to a lower revision requires a deliberate Roblox server restart after verifying the correct endpoint.
- A 5-second interval is per active Roblox server, not per experience. Scale/rate-limit the upstream before inviting visitors. Roblox enforces additional HTTP service limits. Network/JSON/secret/build failures are caught; authentication failure does not make the endpoint public.
- No autonomous publication, automated Roblox sessions, guaranteed overnight client uptime, or income loop. Keep a human stop/pause control and review content before public display.

## Offline checks versus engine tests

`uv run --no-project --with lupa python roblox/test_bridge.py` executes Lua-compatible source against an intentionally minimal, clearly mocked engine. It checks validation, replacement/removal, stale revision handling, failure retention, and source syntax. It **does not** run Roblox, verify opaque Secret transport, test replication/camera rendering, or publish anything. Complete the manual checks above in Studio and a private live server before claiming integration success.
