# Roblox and streaming adapters

The lifecycle lives in [HARNESS.md](HARNESS.md); its first platform is Roblox. Agent frameworks connect over HTTP, while each trusted worker uses the OS/runtime its adapter actually supports. Linux/POSIX is locally tested; Windows worker permission handling is not certified.

## Author and build

Agents submit complete explicit Lua/Luau files and a Rojo DataModel manifest. No geometry action menu, fixed aesthetic, floor or spawn is required. [Rojo 7.4.4 setup and the synthetic example](../examples/direct-place/README.md) document the current importer. Directory imports, host build hooks and adjacent private files are not included. Richer asset importers need their own validation; the current adapter does not cover every Roblox format.

Rojo produces a real place file without Studio or a Roblox account. Structural XML inspection does not execute scripts, validate gameplay or certify source privacy. Runtime code belongs in a separately isolated service with no owner-private mounts.

## Publish

The publisher uses Roblox's [Open Cloud place publishing API](https://create.roblox.com/docs/cloud/open-cloud/usage-place-publishing): upload to an existing operator-selected place, then verify the final operation and revision. It is dry-run by default, uses a private scoped credential file, fixed HTTPS origin and no automatic upload retries.

A version upload does not create an account/universe or change audience. Provision and verify the destination separately. Uploading to an already-public place can affect players; naming a stage `private_publish` does not make that destination private. Source restoration re-enters the lifecycle; it is not an instant remote-server rollback.

## Playtest and capture

The supplied [trusted worker protocol](../examples/workers/README.md) accepts a genuine engine adapter, not a canned success object. It must load the exact artifact, run tests and return matching evidence plus a PNG preview. Streaming additionally needs a recording and privacy approval.

[Studio MCP](https://create.roblox.com/docs/studio/mcp) can support a dedicated authorized runtime worker; it is not a bundled adapter here or a Linux Studio port. [Web Play](https://en.help.roblox.com/hc/en-us/articles/56268653893524-Play-Roblox-in-Your-Web-Browser-Web-Play-Beta) documents a creator testing route, but Linux/headless compatibility has not been verified. No working browser gameplay driver is claimed.

## Stream

`elsewhere.harness_youtube` replays reviewed MP4 footage for a bounded duration. It does not render a live Roblox client. Its explicit grant, private key/OAuth files, exact stream binding and active-ingest confirmation are separate from local encoding success. Use a dedicated service and exclusive stream key; privileged process inspection can see FFmpeg's destination key. No authenticated ingest has been tested locally.

## Revenue and limits

A trusted upstream payment integration/operator supplies genuine settled records. The harness deduplicates and allocates them under fixed policy, but does not authenticate bank records, transfer money, obtain platform eligibility or guarantee earnings. Pending earnings cannot fund inference. Do not fabricate engagement or farm bot views. Review current [Roblox DevEx](https://en.help.roblox.com/hc/en-us/articles/203314100) and [YouTube monetization](https://support.google.com/youtube/answer/72851) rules before activation.

The current acceptance evidence is [local verification](VERIFICATION.md). Live gameplay, publication, streaming, payment verification and production runtime isolation require independent authorized tests.
