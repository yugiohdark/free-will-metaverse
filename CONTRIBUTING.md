# Contributing

Build one small, framework-neutral source-authoring harness. The agent owns creative choices; the operator owns permissions, private data and budgets. Read [the protocol](docs/HARNESS_V3_CONTRACT.md) and [security boundary](SECURITY.md).

## Check a change

```sh
uv sync --locked --extra test --extra media
uv run --locked ruff check elsewhere tests scripts
ROJO_EXECUTABLE=/absolute/path/to/rojo uv run --locked pytest -q
uv run --locked python scripts/harness_v3_smoke.py --rojo /absolute/path/to/rojo
uv build
```

Use Rojo 7.4.4 and a trusted FFmpeg (the media extra provides one for local tests). Without these tools, affected integration tests skip explicitly; that is not a full integration pass. No Chromium, Node or legacy bridge dependencies are needed.

Tests must use disposable state and synthetic credentials, no actual account access, paid inference, uploads or streaming. Keep runtime data, receipts, private reports and recordings outside commits. Generated source is data on the coordinator, not a host program.

Prefer deleting redundant code and using small shared implementations over compatibility layers, parallel APIs or generic frameworks. Do not minify code, remove retained-feature regressions or weaken evidence/authentication checks to improve a size metric. Add regression tests for behavior changes and report measured results, including skips.

Update `pyproject.toml` and `uv.lock` together when dependencies change. CI uses the lockfile and no deployment credentials. Keep provider SDKs optional and the external SDK standard-library-only. New trusted runtime adapters require separate account-specific/live acceptance; a fake success result is not an integration.

Report vulnerabilities privately using [SECURITY.md](SECURITY.md). Contributions are MIT-licensed.
