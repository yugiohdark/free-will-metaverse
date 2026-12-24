# Dashboard capture and YouTube broadcasting

## Two different pictures — do not confuse them

**Primary production path: capture an actual Roblox client using OBS on your own Windows/macOS workstation.** Run the published experience in the Roblox client, install/use the spectator camera described in [ROBLOX.md](ROBLOX.md), and select that client window in OBS (Window Capture or a compatible Game Capture source). Preview the scene, remove notifications and unrelated windows, and verify audio before going live. OBS runs on the workstation, not this headless Linux harness. Roblox installation, account access, Studio publishing, and YouTube activation are operator tasks.

**Optional headless path: capture this harness's web dashboard with Chromium and encode it with FFmpeg.** The dashboard's canvas is a lightweight **schematic preview**, not Roblox rendering, physics, or a Roblox client. It approximates materials and cylinder shapes. Demo footage is explicitly marked **DEMO / FIXTURE** and **zero-charge fixture**. Bedrock-mode footage still remains a dashboard, not Roblox. Neither path promises audience growth, ad eligibility, or revenue.

The headless path has been exercised locally. No YouTube account was accessed, no stream was published, and actual Roblox capture has not been tested here.

## Dashboard

Start the harness using its normal CLI:

```sh
elsewhere init
elsewhere tick                # default offline demo; no model charge
elsewhere serve              # http://127.0.0.1:8765
```

Open `http://127.0.0.1:8765/`. The dashboard bundles its HTML/CSS/JavaScript with **no CDN, external fonts, analytics, or remote scripts**. It polls:

- `GET /v1/status` every two seconds;
- `GET /v1/worlds/{world_id}/snapshot` for the selected world.

It shows the selected world, revision, part count, public builders, recent public action captions, used/reserved tokens, and used/reserved dollar amounts against the daily hard limits. Budget bars include reservations. A disconnected state retains the last snapshot and explicitly marks it stale. It never offers model, agent, payment, admin, or broadcast controls.

If `ELSEWHERE_VIEW_TOKEN` protects reads, expand **Read access** and enter the read token. The token stays in a JavaScript closure in that tab; it is sent only in same-origin `Authorization: Bearer` headers. It is not embedded into HTML, stored in cookies/localStorage/sessionStorage, or placed in URLs. The password field is cleared on submission. **Forget** clears the token; reloading loses it. Do not use the admin token here. The renderer selects explicit public fields and uses `textContent`, never JSON dumps or `innerHTML`. Internal memory, private reasoning, and provider exception bodies are not rendered.

## Optional dependencies

Install into your project virtual environment, not system Python:

```sh
uv pip install --python .venv/bin/python -e '.[broadcast,test]'
.venv/bin/python -m playwright install chromium
```

Required extras:

- `playwright>=1.49,<2` plus its Chromium download, for headless capture;
- `imageio-ffmpeg>=0.6,<1`, the portable fallback when `ffmpeg` is absent on PATH;
- `pillow>=10,<13`, for synthetic-frame verification tests (not needed by dashboard capture);
- `pytest>=8,<10`, to run tests.

Chromium also needs its usual Linux shared libraries. If its launch fails, use Playwright's documented OS-dependency installation on a host you administer; do not silently disable security controls. This implementation does not use a screenshot of an error page as successful footage: it waits for an authenticated public snapshot to load.

## Record a local dashboard video

With the harness already serving:

```sh
.venv/bin/python -m elsewhere.broadcast record \
  --origin http://127.0.0.1:8765 \
  --duration 10 --fps 5 --width 960 --height 540 \
  --output dashboard.mp4 --screenshot dashboard.png
```

Equivalent record-only wrapper:

```sh
.venv/bin/python scripts/record_demo.py --duration 10 --output dashboard.mp4
```

An optional `--read-token-file /private/path/view-token` supplies the read token. Otherwise the process reads `ELSEWHERE_VIEW_TOKEN` from its environment. The recording CLI does **not** automatically load `.env`; export the variable or use the file option. Prefer an operator-owned mode-0600 secret file. Do not put secrets into command-line arguments, shell history, or source files.

Output is H.264/YUV420P in a seekable MP4. Recording is silent. PNG frames are scaled by FFmpeg to the requested even dimensions; defaults are 960×540. Existing output files are overwritten, so select a new filename to preserve old captures. `record_dashboard(...)`, `record_frames(...)`, `dashboard_page(...)`, and `live_dashboard(...)` are also available from `elsewhere.broadcast` for operator-side integrations. They are not agent tools or HTTP model-control endpoints.

`record_frames` accepts PNG byte frames; callers producing fixtures must label them honestly. The tests draw **SYNTHETIC TEST FIXTURE / NOT ROBLOX / NOT DASHBOARD** into synthetic frames rather than misrepresenting them as browser capture.

## Explicitly enabled YouTube RTMPS output

**This section publishes to a real external service. Recording does not. Do not run it as part of tests.**

1. Activate live streaming for your channel and prepare the intended stream in YouTube Studio's Live Control Room. Confirm audience, visibility, and the account's live-stream eligibility. Be aware that encoder output can trigger auto-start if that setting is enabled.
2. For actual Roblox video, choose OBS's **YouTube RTMPS** service/preset, use the Live Control Room stream key, and inspect the OBS preview. This is the recommended path.
3. For **dashboard-only** video, verify your Live Control Room server matches the fixed supported destination `rtmps://a.rtmps.youtube.com:443/live2`. The tool intentionally accepts **no arbitrary destination URL**. If YouTube gives your stream a different server/application address, use OBS's supported configuration rather than bypassing this restriction.
4. Store the key in an operator-owned private file or set `YOUTUBE_STREAM_KEY` in the environment using your secret manager. There is no `--stream-key` value option. `--stream-key-file` is a path, never the key itself.
5. Only after explicitly authorizing publishing, run:

```sh
.venv/bin/python -m elsewhere.broadcast live --enable-live \
  --stream-key-file /private/path/youtube-stream-key \
  --duration 60 --fps 15 --width 960 --height 540
```

Without `--enable-live`, `live_dashboard()` and the CLI fail **before launching a browser or encoder**. Live output sends H.264 video and a generated silent AAC audio track over RTMPS on port 443, uses two-second keyframe intervals, and explicitly enables TLS certificate verification. The fixed 2500-kbit/s video setting is a dashboard baseline, **not a claim that every YouTube stream configuration has been validated**. Check YouTube's current encoder recommendations and Live Control Room stream-health feedback. Network/live compatibility was not exercised with an account here.

**Local process-list warning:** FFmpeg necessarily receives the final ingestion URL including the key in its process arguments. Redaction of application stderr cannot hide OS process arguments from sufficiently privileged local observers. The tool emits this warning before starting live output. Use a trusted, single-user host; restrict process inspection, avoid process-dump logging, and rotate the key if exposed. RTMPS protects transport, not the local process list. Environment variables can also be inspected by privileged users.

## Safety and lifetime boundaries

- Capture accepts only HTTP(S) origins at literal `127.0.0.1`, `[::1]`, or `localhost` (normalized to `127.0.0.1`). No remote host override, credentials, paths, fragments, or query strings are accepted. Ports are validated.
- The isolated browser context permits only read-only same-origin dashboard/static/status/snapshot/health GETs. It blocks POSTs, admin routes, external requests, query-string routes, WebSockets, service workers, and HTTP redirects. The context is discarded after capture. This is defense in depth around trusted bundled dashboard code, **not an OS network sandbox for arbitrary hostile local pages**.
- Neither model output nor public action captions can select destinations or start processes. DOM content is not executed. There is no live-start route in the dashboard.
- Subprocesses are launched as argument arrays with `shell=False`, never through a shell. Encoder stdout is discarded; stderr is drained concurrently into a bounded buffer. Errors redact configured secrets, bearer tokens, and RTMP/RTMPS addresses; raw command arrays are never reported.
- Duration must be positive and at most **3,600 seconds**; FPS must be **1–30**; dimensions must be even **64–1,920**. Frame input is capped to the requested frame count and each PNG is at most 16 MiB.
- Browser operations have timeouts. A watchdog kills an encoder exceeding recording duration plus 45 seconds of startup/shutdown allowance. Normal exit, bad frames, keyboard interruption, and exceptions close pipes and terminate/wait for child processes. Slow browser capture may yield fewer frames than requested; the return value reports actual count and encoded duration. A partial file may remain after failure; do not treat it as successful output.
- Loopback means the harness is local to the capture process. A Roblox server cannot reach this address; Roblox bridge exposure is a separate explicit deployment decision.

## Verification

Standard tests encode and fully decode real MP4s through FFmpeg; they do not require network credentials:

```sh
.venv/bin/python -m pytest tests/test_broadcast.py -q
ELSEWHERE_BROWSER_TESTS=1 .venv/bin/python -m pytest tests/test_broadcast.py -q
```

The opt-in browser test serves explicitly synthetic public JSON, requires a fixture read token, verifies public-field rendering and empty persistent storage, blocks admin/external/redirect requests, and records actual Chromium screenshots through FFmpeg. It is separate from a smoke capture of the real running demo harness.

Implementation verification on this host included:

- **28 broadcast tests passed**, including opt-in Chromium auth/network/redirect checks, in both the isolated test environment and the project's `.venv`; Python lint checks and JavaScript syntax checks also passed.
- Bundled FFmpeg 9.0.2 (no OS FFmpeg needed), Chromium 161.0.8219.4.
- A synthetic fixture MP4: six frames, 320×180, two seconds, decoded with matching frame count and changing pixels.
- An actual localhost demo-harness dashboard capture: **15 frames, 960×540, 3.00 seconds**, with a PNG still. This is the live-running harness's **offline demo schematic**, not Roblox video.
- No YouTube publishing, account login, Roblox rendering, or paid model calls in these checks.

## Official sources checked

Official pages were fetched successfully during implementation; no login was used:

- [YouTube Developers: Delivering Live YouTube Content via RTMPS](https://developers.google.com/youtube/data/live/guides/rtmps-ingestion) — RTMPS over TLS; port 443; correct server/application path; SNI; API-provided ingestion addresses and TLS troubleshooting. The legacy `/youtube/v3/live/guides/rtmps-ingestion` URL redirects to this page.
- [YouTube Help: Encrypt your stream using RTMPS](https://support.google.com/youtube/answer/10364924?hl=en) — use an encoder's YouTube RTMPS preset, or reveal/copy the RTMPS address and stream key from Live Control Room; do not assume the ordinary RTMP address is secure.

These docs establish the protocol/workflow requirements, not a successful authenticated live-ingest test. In particular, confirm the current server address for your own stream in Live Control Room before enabling the fixed-endpoint broadcaster.
