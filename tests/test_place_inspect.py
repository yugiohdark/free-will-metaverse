import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from elsewhere import place_inspect as inspector


def make(tmp_path, text):
    path = tmp_path / "demo.rbxlx"
    path.write_text(text)
    return path


def test_structural_only_no_embedded_content_in_report(tmp_path):
    path = make(tmp_path, '''<roblox version="4"><Item class="Workspace">
    <Item class="Part"/><Item class="Script"><Properties>
    <string name="Name">synthetic-name-not-for-report</string>
    <ProtectedString name="Source">print('synthetic-source-not-for-report')</ProtectedString>
    </Properties></Item></Item><Item class="HttpService"><Properties>
    <bool name="HttpEnabled">true</bool></Properties></Item></roblox>''')
    report = inspector.inspect_place(path)
    assert report["instances"] == 4
    assert report["embedded_source_properties"] == 1
    assert report["http_service_enabled"] is True
    assert report["checks"]["gameplay_tested"] is False
    assert report["checks"]["privacy_approved"] is False
    assert "not-for-report" not in json.dumps(report)


@pytest.mark.parametrize("text", [
    '<wrong/>', '<roblox version="5"/>', '<roblox>',
    '<!DOCTYPE roblox [<!ENTITY x "fixture">]><roblox version="4">&x;</roblox>',
    '<roblox version="4">\x00</roblox>',
])
def test_reject_invalid_xml(tmp_path, text):
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(make(tmp_path, text))


def test_unknown_class_not_echoed(tmp_path):
    path = make(tmp_path, '<roblox version="4"><Item class="synthetic-private-marker"/></roblox>')
    report = inspector.inspect_place(path)
    assert report["other_class_instances"] == 1
    assert "synthetic-private-marker" not in json.dumps(report)


def test_limits(tmp_path, monkeypatch):
    path = make(tmp_path, '<roblox version="4"><Item class="Part"/></roblox>')
    monkeypatch.setattr(inspector, "MAX_INSTANCES", 0)
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(path)
    monkeypatch.setattr(inspector, "MAX_BYTES", 10)
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(path)


def test_symlinks_and_binary_extension(tmp_path):
    path = make(tmp_path, '<roblox version="4"/>')
    link = tmp_path / "link.rbxlx"
    link.symlink_to(path)
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(link)
    binary = tmp_path / "demo.rbxl"
    binary.write_bytes(b"fixture")
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(binary)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Unix named pipes")
def test_nonregular_file_rejected_without_blocking(tmp_path):
    path = tmp_path / "pipe.rbxlx"
    os.mkfifo(path)
    with pytest.raises(inspector.InspectionError):
        inspector.inspect_place(path)


def test_cli_actual_process(tmp_path):
    path = make(tmp_path, '<roblox version="4"><Item class="Workspace"/></roblox>')
    result = subprocess.run([sys.executable, "-m", "elsewhere.place_inspect", str(path)],
                            capture_output=True, text=True, timeout=10,
                            cwd=Path(__file__).resolve().parents[1])
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["checks"]["xml_parsed"]


@pytest.mark.parametrize("module,args", [
    ("elsewhere.place_build", ["example.project.json", "--output", "result.rbxlx",
                               "--rojo", "/unused", "--timeout", "SYNTHETIC_PRIVATE_ARG_CANARY"]),
    ("elsewhere.place_inspect", ["demo.rbxlx", "--SYNTHETIC_PRIVATE_ARG_CANARY"]),
])
def test_cli_parser_does_not_echo_arguments(module, args):
    result = subprocess.run([sys.executable, "-m", module, *args], capture_output=True,
                            text=True, timeout=10)
    assert result.returncode == 2
    assert "SYNTHETIC_PRIVATE_ARG_CANARY" not in result.stdout + result.stderr
    assert "suppressed" in result.stderr


def test_pipeline_artifact_limits_agree():
    from elsewhere.place_build import MAX_ARTIFACT_BYTES
    from elsewhere.place_publish import MAX_PLACE_BYTES
    assert MAX_ARTIFACT_BYTES == inspector.MAX_BYTES == MAX_PLACE_BYTES
