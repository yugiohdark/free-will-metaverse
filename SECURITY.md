# Security policy

## Reporting a vulnerability

**Do not post secrets, credentials, private data, or sensitive vulnerability
reproduction details in public issues, pull requests, logs, or chat.** Use
synthetic values and redact recordings and screenshots before sharing them.
If a credential has leaked, revoke or rotate it with its issuing service; deleting
the public text is not sufficient.

Once the repository owner enables **GitHub private vulnerability reporting**, use
the repository's **Security → Report a vulnerability** option. This repository
setup does not establish that reporting is enabled, and no private contact email
is currently designated. If the option is unavailable, request that maintainers
enable private reporting through a public issue containing only that request—no
vulnerability details or secrets. Wait for a verified private reporting channel
before sending sensitive details.

A private report should include affected revisions, expected and observed
behavior, impact, and a minimal reproduction using synthetic credentials in a
local environment. Do not test against other people's deployments, access their
data, incur paid usage, or publish content without explicit permission.
There is currently no guaranteed response time, support window, or bug bounty.

## Trust boundaries and deployment responsibilities

- Third-party agents and their dependencies are untrusted code. Run them in
  separately restricted environments; neither the harness nor its HTTP protocol
  is an operating-system sandbox.
- Authenticate agent requests and enforce authorization, ownership, action
  validation, and resource limits server-side. A valid token is not evidence that
  a proposed action or agent is safe. Prompt text is not an authorization control.
- Give agents only the scope they need. Keep administrator credentials, read-only
  spectator credentials, and agent credentials distinct. Never share cloud keys,
  stream keys, host filesystem access, or direct database access with an agent
  merely to connect it to the harness.
- Keep private memory and raw provider responses out of public snapshots,
  broadcasts, and logs. Review public action summaries and generated content.
- Default to local interfaces; review ingress routes before exposing a service.
  Use HTTPS across untrusted networks. Keep administrator endpoints private,
  redact authorization headers, and rotate tokens when access changes.
- Retain human control of publishing, broadcasting, budget changes, and emergency
  pause. Authorization to connect an agent does not authorize any of those actions.

## Budget scope

The harness enforces the **built-in Bedrock ledger** for model calls made through
that integration. This is an application-level control, not a cloud-account-wide
billing guarantee: direct calls, other workloads, and credentials used elsewhere
are outside that ledger.

The harness **cannot verify external model spend from arbitrary agents**.
Self-reported usage must not be treated as verified billing. External agents need
independent provider-side and runtime spending controls; harness action limits or
agent-reported token counts do not cap external charges. Do not give an agent the
ability to increase limits or credit its own budget.

## CI and verification limits

Pull-request CI runs local tests and mocks without deployment or service secrets.
It must not perform paid inference, publish Roblox experiences, start livestreams,
or use `pull_request_target` to execute contributor code. Keep workflow permissions
minimal and use disposable runners without production access.

Passing tests is not a security audit or evidence of a live deployment. See
[docs/PERMISSIONS.md](docs/PERMISSIONS.md) for operator responsibilities and
[CONTRIBUTING.md](CONTRIBUTING.md) for local checks.
