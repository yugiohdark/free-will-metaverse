"""Offline operator build tests: mocked process tests plus an explicit real-Rojo test.

No Roblox runtime, network, paid APIs or publishing are exercised. The integration
test uses ROJO_EXECUTABLE, the local example's private tool, or installed rojo;
without one it SKIPS explicitly, rather than presenting mocks as a genuine build.
"""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import xml.etree.ElementTree as ET

import pytest

from elsewhere import place_build as pb

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "examples" / "direct-place"
MOCK_XML = b'<roblox version="4"><Item class="Workspace" referent="mock"/></roblox>'


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "Demo.server.luau").write_text('print("synthetic demo")\n')
    project = root / "default.project.json"
    project.write_text(json.dumps({
        "name": "Synthetic demo",
        "tree": {
            "$className": "DataModel",
            "ServerScriptService": {"Demo": {"$path": "src/Demo.server.luau"}},
        },
    }))
    out = tmp_path / "private"
    out.mkdir(mode=0o700)
    binary = tmp_path / "rojo"
    binary.write_text("Mock placeholder: subprocess.run is patched; never executed.")
    binary.chmod(0o700)
    return project, out / "demo.rbxlx", binary


def edit_project(project, change):
    manifest = json.loads(project.read_text())
    change(manifest)
    project.write_text(json.dumps(manifest))


@pytest.fixture
def mocked_rojo(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if args[1] == "--version":
            kwargs["stdout"].write(f"Rojo {pb.ROJO_VERSION}\n".encode())
        else:
            Path(args[-1]).write_bytes(MOCK_XML)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(pb.subprocess, "run", run)
    return calls


def test_mocked_build_private_snapshot_environment_and_cleanup(inputs, mocked_rojo, monkeypatch):
    project, output, binary = inputs
    for name in ("AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "LD_PRELOAD", "OWNER_MEMORY"):
        monkeypatch.setenv(name, "SYNTHETIC_PRIVATE_CANARY")
    (project.parent / ".env").write_text("SYNTHETIC_PRIVATE_CANARY")
    # This adjacent sidecar is never passed to Rojo.
    (project.parent / "src" / "Demo.meta.json").write_text('{"properties":{"Disabled":true}}')
    original_run = pb.subprocess.run
    inspected = []

    def inspect(args, **kwargs):
        staging = kwargs["cwd"]
        assert stat.S_IMODE(staging.stat().st_mode) == 0o700
        assert set(kwargs["env"]) == {
            "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "TMPDIR", "LANG", "LC_ALL", "NO_COLOR",
        }
        assert "SYNTHETIC_PRIVATE_CANARY" not in repr(kwargs["env"])
        assert kwargs["shell"] is False
        assert kwargs["close_fds"] is True
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["stderr"] == subprocess.DEVNULL
        assert 0 < kwargs["timeout"] <= 30
        if args[1] == "build":
            manifest = json.loads(Path(args[2]).read_text())
            reference = manifest["tree"]["ServerScriptService"]["Demo"]["$path"]
            assert reference == "source0.server.luau"
            assert (staging / reference).read_text() == 'print("synthetic demo")\n'
            assert {item.name for item in staging.iterdir()} == {
                "default.project.json", "source0.server.luau", "home",
            }
            inspected.append(True)
        return original_run(args, **kwargs)

    monkeypatch.setattr(pb.subprocess, "run", inspect)
    assert pb.build_place(project, output, rojo=binary, timeout=30) == output
    assert inspected == [True]
    assert output.read_bytes() == MOCK_XML  # explicitly mocked, NOT real Rojo evidence
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert list(output.parent.iterdir()) == [output]
    assert len(mocked_rojo) == 2
    assert all(not call[1]["cwd"].exists() for call in mocked_rojo)


@pytest.mark.parametrize("reference", [
    "../outside.server.luau", "/tmp/private.server.luau", "src/../Demo.server.luau",
    "src/./Demo.server.luau", "src//Demo.server.luau", "src\\Demo.server.luau",
    "C:/private.server.luau", "https://example.invalid/code.luau", "src", "src/",
    "src/model.rbxmx", "src/private.txt", "src/default.project.json", "src/init.lua",
    "src/init.server.luau", "", {"optional": "src/Demo.server.luau"}, ["src/Demo.server.luau"],
])
def test_rejects_unsupported_path_forms_before_execution(inputs, mocked_rojo, reference):
    project, output, binary = inputs
    edit_project(project, lambda doc: doc["tree"]["ServerScriptService"]["Demo"].update({"$path": reference}))
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []
    assert list(output.parent.iterdir()) == []


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory", "fifo", "parent_symlink"])
def test_rejects_linked_and_special_script_inputs(inputs, mocked_rojo, kind):
    project, output, binary = inputs
    script = project.parent / "src" / "Demo.server.luau"
    if kind == "parent_symlink":
        original = script.parent
        original.rename(project.parent / "original")
        original.symlink_to(project.parent / "original", target_is_directory=True)
    else:
        script.unlink()
        target = project.parent / "canary.luau"
        target.write_text("SYNTHETIC_PRIVATE_CANARY")
        if kind == "symlink":
            script.symlink_to(target)
        elif kind == "hardlink":
            os.link(target, script)
        elif kind == "directory":
            script.mkdir()
            (script / "init.server.luau").write_text("SYNTHETIC_PRIVATE_CANARY")
        else:
            os.mkfifo(script)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "parent_symlink"])
def test_rejects_linked_project_inputs(inputs, mocked_rojo, kind):
    project, output, binary = inputs
    if kind == "parent_symlink":
        actual = project.parent.with_name("actual")
        project.parent.rename(actual)
        project.parent.symlink_to(actual, target_is_directory=True)
    else:
        actual = project.with_name("actual.project.json")
        project.rename(actual)
        if kind == "symlink":
            project.symlink_to(actual)
        else:
            os.link(actual, project)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


@pytest.mark.parametrize("mutation", [
    lambda doc: doc.update({"servePort": 9999}),
    lambda doc: doc.update({"globIgnorePaths": []}),
    lambda doc: doc.update({"name": "bad\nname"}),
    lambda doc: doc["tree"].update({"$className": "Folder"}),
    lambda doc: doc["tree"].update({"$unknown": True}),
    lambda doc: doc["tree"].update({"$properties": {"Source": {"$path": "private.txt"}}}),
    lambda doc: doc["tree"].update({"$properties": {"Position": [1, 2, float("nan")]}}),
    lambda doc: doc["tree"].update({"$properties": {"Source": None}}),
    lambda doc: doc["tree"].update({"child": []}),
])
def test_rejects_unsupported_manifest_schema(inputs, mocked_rojo, mutation):
    project, output, binary = inputs
    edit_project(project, mutation)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


@pytest.mark.parametrize("contents", [
    b'{"name":"a","name":"b","tree":{}}', b'{invalid', b'\xff', b'[]',
])
def test_rejects_invalid_json_and_encoding(inputs, mocked_rojo, contents):
    project, output, binary = inputs
    project.write_bytes(contents)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


def test_rejects_oversized_source(inputs, mocked_rojo, monkeypatch):
    project, output, binary = inputs
    monkeypatch.setattr(pb, "MAX_FILE_BYTES", 512)
    (project.parent / "src" / "Demo.server.luau").write_bytes(b"x" * 513)
    with pytest.raises(pb.BuildError, match="size limit"):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


def test_rejects_excessive_tree_depth(inputs, mocked_rojo):
    project, output, binary = inputs
    manifest = {"name": "Depth", "tree": {"$className": "DataModel"}}
    node = manifest["tree"]
    for _ in range(34):
        node["child"] = {}
        node = node["child"]
    project.write_text(json.dumps(manifest))
    with pytest.raises(pb.BuildError, match="complexity"):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


@pytest.mark.parametrize("kind", ["existing", "dangling_symlink", "directory"])
def test_output_is_never_overwritten(inputs, mocked_rojo, kind):
    project, output, binary = inputs
    if kind == "existing":
        output.write_text("KEEP")
    elif kind == "dangling_symlink":
        output.symlink_to(output.parent / "missing")
    else:
        output.mkdir()
    with pytest.raises(pb.BuildError, match="overwrite"):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []
    if kind == "existing":
        assert output.read_text() == "KEEP"


def test_exclusive_create_refuses_output_created_during_build(inputs, mocked_rojo, monkeypatch):
    project, output, binary = inputs
    run = pb.subprocess.run

    def race(args, **kwargs):
        result = run(args, **kwargs)
        if args[1] == "build":
            output.write_text("KEEP CONCURRENT OUTPUT")
        return result

    monkeypatch.setattr(pb.subprocess, "run", race)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert output.read_text() == "KEEP CONCURRENT OUTPUT"
    assert list(output.parent.iterdir()) == [output]


@pytest.mark.parametrize("kind", ["public_parent", "linked_parent", "bad_suffix", "relative_binary", "linked_binary"])
def test_rejects_unsafe_destination_or_executable(inputs, mocked_rojo, kind):
    project, output, binary = inputs
    if kind == "public_parent":
        output.parent.chmod(0o755)
    elif kind == "linked_parent":
        actual = output.parent.with_name("actual")
        output.parent.rename(actual)
        output.parent.symlink_to(actual, target_is_directory=True)
    elif kind == "bad_suffix":
        output = output.with_suffix(".rbxl")
    elif kind == "relative_binary":
        binary = Path("rojo")
    else:
        actual = binary.with_name("actual-rojo")
        binary.rename(actual)
        binary.symlink_to(actual)
    with pytest.raises(pb.BuildError):
        pb.build_place(project, output, rojo=binary)
    assert mocked_rojo == []


@pytest.mark.parametrize("timeout", [0, -1, 121, float("inf"), float("nan"), True, "30"])
def test_rejects_unbounded_timeout(inputs, mocked_rojo, timeout):
    project, output, binary = inputs
    with pytest.raises(pb.BuildError, match="timeout"):
        pb.build_place(project, output, rojo=binary, timeout=timeout)
    assert mocked_rojo == []


@pytest.mark.parametrize("failure", ["version", "exit", "timeout", "missing", "xml", "empty_xml", "link"])
def test_child_failure_does_not_publish_or_leak_diagnostics(inputs, monkeypatch, failure):
    project, output, binary = inputs

    def run(args, **kwargs):
        if args[1] == "--version":
            version = "0.0.0" if failure == "version" else pb.ROJO_VERSION
            kwargs["stdout"].write(f"Rojo {version}\n".encode())
        elif failure == "exit":
            return subprocess.CompletedProcess(args, 1, stderr="SYNTHETIC_PRIVATE_CANARY")
        elif failure == "timeout":
            raise subprocess.TimeoutExpired(args, kwargs["timeout"], output="SYNTHETIC_PRIVATE_CANARY")
        elif failure == "missing":
            pass
        elif failure == "link":
            Path(args[-1]).symlink_to(project)
        else:
            Path(args[-1]).write_bytes(b"not xml" if failure == "xml" else b'<roblox version="4"/>')
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(pb.subprocess, "run", run)
    with pytest.raises(pb.BuildError) as exc:
        pb.build_place(project, output, rojo=binary)
    assert "SYNTHETIC_PRIVATE_CANARY" not in str(exc.value)
    assert list(output.parent.iterdir()) == []


def test_version_and_build_share_timeout(inputs, mocked_rojo, monkeypatch):
    project, output, binary = inputs
    times = iter([100.0, 104.0])
    monkeypatch.setattr(pb.time, "monotonic", lambda: next(times))
    pb.build_place(project, output, rojo=binary, timeout=10)
    assert mocked_rojo[0][1]["timeout"] == 10
    assert mocked_rojo[1][1]["timeout"] == 6


def test_cli_mocked_success_and_error(inputs, mocked_rojo, capsys):
    project, output, binary = inputs
    args = [str(project), "--output", str(output), "--rojo", str(binary)]
    assert pb.main(args) == 0
    assert capsys.readouterr().out.strip() == str(output)
    with pytest.raises(SystemExit) as exc:
        pb.main(args)
    assert exc.value.code == 2
    assert "overwrite" in capsys.readouterr().err


def test_real_rojo_build_contains_gameplay_spawn_baseplate_and_no_neighbors(tmp_path, monkeypatch):
    """Actual pinned Rojo process + XML inspection, not a simulated Roblox runtime."""
    explicit = os.environ.get("ROJO_EXECUTABLE")
    local = DEMO / ".tools" / "rojo"
    candidate = explicit or (str(local) if local.is_file() else shutil.which("rojo"))
    if not candidate:
        pytest.skip("Real Rojo not installed; mocked unit tests do not establish a genuine build")
    assert candidate is not None
    project_dir = tmp_path / "source"
    project_dir.mkdir()
    shutil.copyfile(DEMO / "default.project.json", project_dir / "default.project.json")
    shutil.copytree(DEMO / "src", project_dir / "src")
    canary = "SYNTHETIC_NEIGHBOR_PRIVATE_CANARY"
    (project_dir / "src" / "private.server.luau").write_text(canary)
    (project_dir / "src" / "SparkTrail.meta.json").write_text(
        json.dumps({"properties": {"Name": canary}})
    )
    (project_dir / ".env").write_text(canary)
    monkeypatch.setenv("OWNER_MEMORY", canary)
    private = tmp_path / "artifacts"
    private.mkdir(mode=0o700)
    output = pb.build_place(
        project_dir / "default.project.json", private / "real-demo.rbxlx",
        rojo=Path(candidate).absolute(), timeout=30,
    )
    xml = output.read_text()
    assert canary not in xml
    document = ET.fromstring(xml)
    assert document.tag == "roblox"
    items = document.findall(".//Item")
    names = {
        item.findtext("Properties/string[@name='Name']"): item.get("class")
        for item in items
    }
    assert names["Baseplate"] == "Part"
    assert names["Spawn"] == "SpawnLocation"
    assert names["SparkTrail"] == "Script"
    assert names["DemoLabel"] == "ScreenGui"
    assert "SYNTHETIC DEMO: Spark Trail" in xml
    source = next(
        item.findtext("Properties/*[@name='Source']")
        for item in items if item.get("class") == "Script"
    )
    assert isinstance(source, str)
    assert source == (DEMO / "src" / "SparkTrail.server.luau").read_text()
    assert "orb.Touched:Connect" in source
    assert "stats.Laps.Value += 1" in source
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert list(private.iterdir()) == [output]
