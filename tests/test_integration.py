"""Opt-in real local HTTP + Chromium + FFmpeg integration; no cloud/network destinations."""

import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from elsewhere.api import create_app
from elsewhere.config import Settings


@pytest.mark.skipif(
    os.environ.get("ELSEWHERE_BROWSER_TESTS") != "1",
    reason="Set ELSEWHERE_BROWSER_TESTS=1 for browser integration",
)
def test_real_api_dashboard_capture_under_strict_csp(tmp_path):
    from elsewhere.broadcast import dashboard_page, record_dashboard
    import imageio_ffmpeg

    config = Settings(
        _env_file=None, db_path=tmp_path / "world.sqlite3", admin_token="a" * 40, view_token="v" * 40
    )
    app = create_app(config)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "HTTP server did not start"
            time.sleep(0.02)
        with httpx.Client(base_url=origin) as client:
            assert client.get("/healthz").status_code == 200
            assert client.get("/v1/status").status_code == 401
            response = client.post("/v1/admin/tick", headers={"Authorization": "Bearer " + "a" * 40})
            assert response.status_code == 200
            assert "unsafe-eval" not in response.headers["content-security-policy"]
            assert (
                client.post("/v1/admin/credit", content=iter([b"x" * 5000, b"y" * 5000])).status_code == 413
            )
        with dashboard_page(origin, read_token="v" * 40) as page:
            text = page.inner_text("body")
            assert "3 parts" in text
            assert "DEMO / FIXTURE" in text
            assert "put:lighthouse" in text
            assert "v" * 40 not in text
            assert page.locator("#read-token").input_value() == ""
        result = record_dashboard(
            tmp_path / "actual-dashboard.mp4", origin=origin, read_token="v" * 40, duration=1, fps=3
        )
        frames, seconds = imageio_ffmpeg.count_frames_and_secs(result.output)
        assert frames == 3 and seconds == pytest.approx(1, abs=0.1)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        assert not thread.is_alive()
