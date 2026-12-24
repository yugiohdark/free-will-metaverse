"""Broadcast tests: actual FFmpeg encodes labeled synthetic fixtures; no live calls."""

import io
import json
import os
from pathlib import Path
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from elsewhere.broadcast import (
    BroadcastError,
    YOUTUBE_INGEST,
    dashboard_page,
    ffmpeg_executable,
    live_dashboard,
    main,
    read_secret,
    record_dashboard,
    record_frames,
    redact,
    validate_origin,
    youtube_destination,
)


def fixture_frames(count=6):
    """Synthetic verification footage, intentionally labeled NOT world capture."""
    Image = pytest.importorskip("PIL.Image")
    ImageDraw = pytest.importorskip("PIL.ImageDraw")
    for index in range(count):
        image = Image.new("RGB", (320, 180), (20, 35 + index * 4, 48))
        draw = ImageDraw.Draw(image)
        draw.text((14, 14), "SYNTHETIC TEST FIXTURE", fill="white")
        draw.text((14, 35), "NOT ROBLOX / NOT DASHBOARD", fill="#ebc489")
        draw.rectangle((20 + index * 9, 70, 90 + index * 9, 145), fill="#b7e6c2")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        yield stream.getvalue()


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "file:///etc/passwd",
        "http://127.0.0.1@evil.example",
        "http://localhost/path",
        "http://localhost?key=secret",
        "http://localhost#x",
        "http://localhost:0",
        "http://localhost:99999",
        "http://127.0.0.2",
        "ftp://localhost",
        "http://user:secret@localhost",
        "http://localhost.evil.example",
        "http://2130706433",
    ],
)
def test_reject_nonlocal_or_nonorigin_urls(origin):
    with pytest.raises(BroadcastError):
        validate_origin(origin)


def test_local_origins():
    assert validate_origin("http://localhost:8765/") == "http://127.0.0.1:8765"
    assert validate_origin("http://[::1]:8765") == "http://[::1]:8765"
    assert validate_origin("http://localhost:80") == "http://127.0.0.1"
    assert validate_origin("https://localhost:443") == "https://127.0.0.1"


def test_live_is_explicitly_opt_in(monkeypatch):
    monkeypatch.setenv("YOUTUBE_STREAM_KEY", "fixture-not-a-real-stream-key")
    with pytest.raises(BroadcastError, match="disabled"):
        live_dashboard()
    destination, key = youtube_destination(enable_live=True)
    assert destination == YOUTUBE_INGEST + key
    monkeypatch.setenv("YOUTUBE_STREAM_KEY", "rtmps://attacker.invalid/key")
    with pytest.raises(BroadcastError, match="valid"):
        youtube_destination(enable_live=True)


def test_secret_file_and_redaction(tmp_path, monkeypatch):
    file = tmp_path / "fixture-secret"
    file.write_text("fixture-only-key-123\n")
    monkeypatch.setenv("YOUTUBE_STREAM_KEY", "ignored-env-value")
    _, key = youtube_destination(enable_live=True, key_file=file)
    assert key == "fixture-only-key-123"
    result = redact(f"failure {YOUTUBE_INGEST}{key} key={key} Bearer read-secret", (key, "read-secret"))
    assert key not in result and "read-secret" not in result and "rtmps://" not in result
    file.write_text("invalid\nembedded")
    with pytest.raises(BroadcastError):
        read_secret("YOUTUBE_STREAM_KEY", file)


@pytest.mark.parametrize(
    "options",
    [
        {"duration": 0},
        {"duration": float("inf")},
        {"duration": 3601},
        {"fps": 0},
        {"fps": 31},
        {"width": 321},
        {"height": 0},
    ],
)
def test_bounded_settings(tmp_path, options):
    with pytest.raises(BroadcastError):
        record_frames([], tmp_path / "invalid.mp4", **options)


def test_actual_ffmpeg_recording_and_decode(tmp_path):
    imageio = pytest.importorskip("imageio_ffmpeg")
    output = tmp_path / "synthetic-fixture.mp4"
    result = record_frames(fixture_frames(), output, duration=2, fps=3, width=320, height=180)
    assert result.frames == 6
    assert result.duration_seconds == 2
    assert output.stat().st_size > 1000
    count, seconds = imageio.count_frames_and_secs(str(output))
    assert count == 6 and seconds == pytest.approx(2, abs=0.1)
    reader = imageio.read_frames(str(output), pix_fmt="rgb24")
    metadata = next(reader)
    assert metadata["size"] == (320, 180)
    decoded = list(reader)
    assert len(decoded) == 6 and len(decoded[0]) == 320 * 180 * 3
    assert decoded[0] != decoded[-1]
    # Also verify the whole file is accepted by the real decoder.
    check = subprocess.run(
        [ffmpeg_executable(), "-v", "error", "-i", str(output), "-f", "null", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
    )
    assert check.returncode == 0, check.stderr.decode()


def test_ffmpeg_bounded_frame_count(tmp_path):
    result = record_frames(
        fixture_frames(20), tmp_path / "bounded.mp4", duration=1, fps=2, width=320, height=180
    )
    assert result.frames == 2


def test_ffmpeg_invalid_frame_and_empty_input_cleanup(tmp_path):
    with pytest.raises(BroadcastError, match="PNG"):
        record_frames([b"not PNG"], tmp_path / "bad.mp4", duration=1)
    with pytest.raises(BroadcastError, match="No frames"):
        record_frames([], tmp_path / "empty.mp4", duration=1)
    assert not any(t.name == "elsewhere-ffmpeg-stderr" for t in threading.enumerate())


def test_no_key_cli_option(capsys):
    with pytest.raises(SystemExit):
        main(["live", "--stream-key", "never-use-cli-secrets"])
    # argparse allows long-option abbreviation by default; reject key-in-argv forms.
    assert "unrecognized arguments" in capsys.readouterr().err


@pytest.fixture
def fixture_dashboard_server():
    """HTTP protocol fixture, explicitly not the running harness database."""
    root = Path(__file__).resolve().parents[1] / "elsewhere" / "static"
    token = "fixture-read-token-not-a-real-credential"
    requests = []
    status = {
        "mode": "demo",
        "paused": False,
        "worlds": [{"id": "elsewhere", "name": "Elsewhere · fixture"}],
        "agents": [{"id": "keeper", "world_id": "elsewhere", "mission": "build"}],
        "budget": {
            "day": "2026-01-01",
            "tokens_used": 123,
            "tokens_reserved": 10,
            "usd_used": 0,
            "usd_reserved": 0,
            "daily_tokens": 10000,
            "daily_usd": 1,
        },
        "events": [
            {
                "seq": 1,
                "kind": "tick",
                "agent_id": "keeper",
                "world_id": "elsewhere",
                "summary": "Fixture: raised a quiet beacon.",
                "created_at": "2026-01-01T12:34:00Z",
            }
        ],
        "memory": "DO_NOT_RENDER_PRIVATE_FIXTURE",  # defense-in-depth allowlist test
    }
    snapshot = {
        "world_id": "elsewhere",
        "revision": 1,
        "parts": [
            {
                "id": "beacon",
                "owner": "keeper",
                "position": [0, 5, 0],
                "size": [4, 10, 4],
                "color": [255, 210, 120],
                "material": "Wood",
                "shape": "Block",
            },
            {
                "id": "orb",
                "owner": "keeper",
                "position": [5, 2, 2],
                "size": [3, 3, 3],
                "color": [160, 220, 190],
                "material": "Neon",
                "shape": "Ball",
            },
        ],
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            requests.append((self.command, self.path))
            if self.path == "/healthz":
                self.send_response(302)
                self.send_header("Location", "/must-not-follow-redirect")
                self.end_headers()
                return
            if self.path.startswith("/v1/"):
                if self.headers.get("Authorization") != "Bearer " + token:
                    self.send_response(401)
                    self.end_headers()
                    return
                payload = status if self.path == "/v1/status" else snapshot
                body, mime = json.dumps(payload).encode(), "application/json"
            else:
                name = "index.html" if self.path == "/" else self.path.removeprefix("/static/")
                if name not in {"index.html", "dashboard.js", "dashboard.css"}:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = (root / name).read_bytes()
                mime = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}[Path(name).suffix]
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", token, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(
    os.environ.get("ELSEWHERE_BROWSER_TESTS") != "1",
    reason="Opt-in Chromium smoke: ELSEWHERE_BROWSER_TESTS=1",
)
def test_dashboard_capture_auth_and_network_guards(fixture_dashboard_server, tmp_path):
    origin, token, requests = fixture_dashboard_server
    with dashboard_page(origin, read_token=token) as page:
        assert "Schematic preview" in page.inner_text("body")
        assert "Fixture: raised a quiet beacon." in page.inner_text("body")
        assert "DO_NOT_RENDER_PRIVATE_FIXTURE" not in page.inner_text("body")
        assert page.locator("#read-token").input_value() == ""
        assert page.evaluate("Object.keys(localStorage).length + Object.keys(sessionStorage).length") == 0
        assert not page.context.cookies()
        page.screenshot(path=str(tmp_path / "fixture-dashboard.png"))
        assert page.evaluate("fetch('/v1/admin/tick', {method:'POST'}).then(()=>false).catch(()=>true)")
        assert page.evaluate("fetch('https://example.com/').then(()=>false).catch(()=>true)")
        assert page.evaluate("fetch('/healthz').then(()=>false).catch(()=>true)")
        assert not any(path == "/must-not-follow-redirect" for _, path in requests)
        assert all(method == "GET" for method, _ in requests)
    result = record_dashboard(
        tmp_path / "fixture-dashboard.mp4", origin=origin, read_token=token, duration=1, fps=3
    )
    assert result.frames >= 1
    assert (tmp_path / "fixture-dashboard.mp4").stat().st_size > 1000
