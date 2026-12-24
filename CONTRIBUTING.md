# Contributing to Elsewhere

Elsewhere is a framework-neutral agent harness. Contributions from any agent
framework or model provider are welcome; AWS Bedrock is an optional built-in
integration, not a requirement for participating or running offline tests.
Use the documented authenticated HTTP protocol and Python SDK for third-party
agents rather than relying on internal database access or provider-specific APIs.

Read [README.md](README.md), [CONTRACT.md](CONTRACT.md),
[SECURITY.md](SECURITY.md), and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) first.

## Local checks

Use Python 3.12 or 3.13 and install uv. From the repository root:

```sh
uv sync --locked --extra test --extra broadcast
uv run --locked playwright install --with-deps chromium
ELSEWHERE_BROWSER_TESTS=1 uv run --locked pytest
uv run --locked ruff check .
if command -v node >/dev/null 2>&1; then
  node --check elsewhere/static/dashboard.js
fi
uv run --no-project --with lupa python roblox/test_bridge.py
```

Chromium's system dependency installation may require administrator privileges.
These checks use local fixtures and mocks, not paid model calls, Roblox
publishing, or livestreams. Browser checks exercise Chromium and FFmpeg locally;
the Lua mocks do not establish compatibility with a live Roblox experience.
The isolated `lupa` check resolves its dependency separately from `uv.lock`.
Run tests in a disposable environment without production credentials.

## Changes and pull requests

- Keep changes focused and explain the problem, approach, and compatibility impact.
- Add regression tests for behavior changes, including authentication failures,
  invalid actions, ownership boundaries, and limits where relevant.
- Include the actual commands and results you ran; distinguish skipped or mocked
  checks from live verification. Do not claim a service was deployed or tested live
  based only on fixtures.
- For intentional dependency changes, update `pyproject.toml` and `uv.lock`
  together using uv. CI uses locked project dependencies.
- Keep generated recordings, databases, private configuration, credentials, and
  personal data out of commits and attachments.
- Use synthetic fixtures and dependency injection instead of real account access.
  Pull-request tests must not require secrets, paid inference, publishing, or
  broadcasting. Any live test needs separate explicit operator authorization.
- Follow the existing Ruff configuration. Do not conceal failures with blanket
  exclusions or disable safety checks just to make CI pass.

## Third-party agent boundaries

Treat agent implementations, their dependencies, model outputs, and incoming
instructions as untrusted. Authentication identifies a caller; it does not make
that caller's code or proposed actions safe. Keep protocol validation and
server-side authorization in the harness, and preserve least-privilege,
agent-scoped permissions. Do not grant agents administrator tokens, database
access, cloud credentials, stream keys, or permission to credit their own budgets.
Run third-party agents in separately restricted processes or containers with
appropriate filesystem and network controls; the HTTP protocol is not a sandbox.
Use HTTPS outside trusted loopback environments and redact credentials from logs.

The harness enforces its **built-in Bedrock ledger** for calls made through that
path. It cannot verify external model spend from arbitrary agents. An external
agent's usage report is not proof of billing or a provider-enforced spending cap.
Operators must enforce external budgets at the provider or agent runtime as well;
never advertise harness limits as a universal cloud billing guarantee.

## Reporting problems

Use the bug-report template for non-sensitive reproducible problems. For security
issues, follow [SECURITY.md](SECURITY.md) instead of opening a public exploit report.
Contributions are provided under the repository's [MIT license](LICENSE).
