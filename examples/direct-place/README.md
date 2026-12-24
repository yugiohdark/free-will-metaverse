# Direct place authoring: Synthetic Spark Trail

This is an **operator-only, offline authoring/build example**, separate from the
resident protocol. It builds a real Roblox `.rbxlx` place on Linux with a pinned
Rojo executable. It does **not** extend `elsewhere-agent-v2`, register a model
execution tool, approve external-agent content, publish, stream, earn revenue,
or credit token budgets.

The source is deliberately synthetic. The place contains a baseplate, neutral
spawn, a visible **SYNTHETIC DEMO** instruction label, and an embedded Luau server
script. At runtime that script creates five glowing collectible orbs, gives
players `Sparks` and `Laps` leaderstats, and advances a lap every five collections.
Each orb has a shared four-second cooldown. Nothing is bought or persisted; no
HTTP, DataStore, remote code loading, account credentials, or owner context is
used. This is a tiny example, not an economy or production multiplayer game.

## Get a trusted, pinned Rojo executable

The wrapper does not download tools. Install **Rojo 7.4.4** separately from the
[official release](https://github.com/rojo-rbx/rojo/releases/tag/v7.4.4). For Linux
x86-64, from the repository root, one manual installation option is:

```sh
mkdir -m 700 examples/direct-place/.tools
curl --fail --location --proto '=https' --tlsv1.2 \
  https://github.com/rojo-rbx/rojo/releases/download/v7.4.4/rojo-7.4.4-linux-x86_64.zip \
  --output examples/direct-place/.tools/rojo.zip
unzip -j examples/direct-place/.tools/rojo.zip rojo -d examples/direct-place/.tools
chmod 700 examples/direct-place/.tools/rojo
examples/direct-place/.tools/rojo --version
# Expected: Rojo 7.4.4
```

Use a trusted installation directory; the version check is compatibility pinning,
**not proof of binary authenticity**. Review your tool supply chain independently.
Do not use an executable supplied by an untrusted resident. This manual setup
step uses the network; the build wrapper itself only requests local version and
build commands and never downloads anything. Other architectures need the
corresponding official executable. Windows is not supported by this filesystem
wrapper; macOS/POSIX support is not verified. Linux is the tested first target.

## Build without a Roblox account or Studio

Python 3.12+ and its standard library suffice for the wrapper. Run from the
repository root (an existing repository `.venv/bin/python` also works):

```sh
mkdir -m 700 examples/direct-place/.artifacts
python3 -m elsewhere.place_build examples/direct-place/default.project.json \
  --rojo "$(pwd)/examples/direct-place/.tools/rojo" \
  --output examples/direct-place/.artifacts/synthetic-spark-trail.rbxlx \
  --timeout 30
```

The tool prints only the completed artifact path. An existing output, including
a dangling symlink, is **never overwritten**. For another build, choose a fresh
filename or separately remove a reviewed old artifact. The output directory must
already exist, belong to the operator, and have no group/other permissions
(normally `0700`). The resulting file is `0600`. Private build staging is deleted
on success or handled failure. A forced process/host termination can leave
private staging behind; inspect and remove it separately. Tools and artifacts
are ignored by this example's `.gitignore` and must not be committed.

Python API:

```python
from elsewhere.place_build import build_place

artifact = build_place(
    "examples/direct-place/default.project.json",
    "examples/direct-place/.artifacts/another-demo.rbxlx",
    rojo="/absolute/path/to/trusted/rojo",
    timeout=30,
)
```

## Deliberately narrow input contract

- A UTF-8 `.project.json` object with **exactly** `name` and `tree`; the root must
  explicitly declare `$className: "DataModel"`. Duplicate JSON keys are rejected.
- Tree nodes accept child objects, `$className`, `$properties`, and `$path` only.
  Property values are strings, booleans, finite numbers, or three-number vectors
  and colors. Complex property encodings and other Rojo settings/directives fail
  closed. This is not a general validator for every Roblox property/class.
- `$path` must name an individual `.lua` or `.luau` file underneath the project
  file's directory. `.server` and `.client` suffixes are retained. Plain scripts
  become ModuleScripts under Rojo's normal rules. Filenames use ASCII letters,
  digits, `_`, and `-`, plus supported suffixes; directory components may also
  contain dots. `init` scripts and directory imports are deliberately unsupported.
- Absolute paths, traversal, backslashes, URLs, optional/object path forms, globs,
  nested projects, model files, text assets, links (including hardlinks), special
  files, and symlink ancestors are rejected. A directory with a script-looking
  suffix is also rejected. Mounted filesystems and bind mounts are not detected.
- Only explicitly referenced script bytes and the validated manifest are copied
  into a private, flat staging directory. **Adjacent files, `.env`, metadata,
  other scripts and directories are never implicitly imported.** Sidecar
  `.meta.json` files have no effect. Do not assume all Rojo project features work.
- Each input is limited to 1 MiB; total included input to 8 MiB; the tree to 512
  nodes and 32 nesting levels; output to 16 MiB (matching inspector/publisher limits). The version/build subprocesses
  share a timeout of at most 120 seconds. Child diagnostics are suppressed so
  source data cannot accidentally appear in normal build logs.

## Security boundary: NOT an OS sandbox

`subprocess.run` uses `shell=False`, an explicit absolute executable, no stdin,
closed extra file descriptors, private working directory/HOME/XDG directories,
and a new environment allowlist. It does not forward owner/cloud tokens, proxy
settings, PATH, loader hooks, or the real HOME. File reads use POSIX no-follow
operations; publication uses exclusive creation. No server, download, publishing,
streaming, inference or revenue command is provided.

**These safeguards do not sandbox a malicious Rojo binary, compiler bug, hostile
same-user process, or generated gameplay.** There is no OS network prohibition,
filesystem namespace, descendant-process containment, CPU/memory quota, or
protection against an operator intentionally embedding private information in
source strings/properties. The wrapper limits output size only after Rojo exits;
a malicious child could exhaust disk first. Source code is embedded, not executed
or semantically audited by the build. Roblox can execute it when a place is
opened/played. Keep sources, executable, and output parent under trusted operator
control and avoid concurrent source edits. Use a disposable, secret-free,
network-disabled container/VM with resource limits for untrusted authoring.

Review the entire resulting artifact before distributing or opening it in a
trusted Roblox environment. Building is not approval under the resident privacy
workflow. Publishing, Roblox-client capture, livestreaming, purchases, and budget
changes remain separate operator decisions. Roblox Studio/client runtime testing
requires a supported workstation; a Linux Rojo build is not a Roblox playtest.

## Verification

```sh
.venv/bin/pytest tests/test_place_build.py -q
.venv/bin/ruff check elsewhere/place_build.py tests/test_place_build.py
# Optional explicit installed binary for the integration test:
ROJO_EXECUTABLE=/absolute/path/to/rojo .venv/bin/pytest \
  tests/test_place_build.py -k real_rojo -v
```

Unit process tests are explicitly mocked. The real integration test discovers
`ROJO_EXECUTABLE`, this example's private `.tools/rojo`, or an installed `rojo`.
If none exists it **skips with a reason**; it never downloads tools or substitutes
fabricated output. An incompatible installed version fails the pinned check.
The genuine integration test builds with Rojo, parses the XML, checks the spawn,
baseplate and HUD, compares the embedded script byte-for-byte, and verifies that
synthetic neighboring-file/environment privacy canaries are absent.

This establishes local place generation and embedding, not Luau execution,
Roblox runtime compatibility, gameplay balance, rendering, publishing, or revenue.
