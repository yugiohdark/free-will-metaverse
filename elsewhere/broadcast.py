"""Read-only dashboard capture and explicitly gated YouTube RTMPS output.

This module never renders Roblox or invokes model/admin endpoints. Optional deps:
playwright (capture), imageio-ffmpeg (portable encoder fallback).
"""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Iterable, Iterator
from urllib.parse import urlsplit
import warnings

YOUTUBE_INGEST = "rtmps://a.rtmps.youtube.com:443/live2/"
MAX_DURATION = 3600
MAX_FRAME_BYTES = 16 * 1024 * 1024


class BroadcastError(RuntimeError):
    """An intentionally public, sanitized capture/encoder error."""


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
        # The bounded stderr tail can start part-way through a secret. Remove
        # matching boundary fragments before emitting any portion of that tail.
        for length in range(len(secret) - 1, 0, -1):
            if text.startswith(secret[-length:]):
                text = "[REDACTED]" + text[length:]
                break
        for length in range(len(secret) - 1, 0, -1):
            if text.endswith(secret[:length]):
                text = text[:-length] + "[REDACTED]"
                break
    text = re.sub(r"rtmps?://[^\s\"']+", "[REDACTED_STREAM_URL]", text, flags=re.I)
    text = re.sub(r"(?i)(Bearer\s+)\S+", r"\1[REDACTED]", text)
    return text


def validate_origin(origin: str) -> str:
    """Only an HTTP(S) loopback origin, without credentials/path/query/fragment.

    'localhost' is normalized to literal loopback, avoiding DNS ambiguity.
    There is deliberately no remote-URL escape hatch.
    """
    try:
        parsed = urlsplit(origin)
        port = parsed.port
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise BroadcastError(
            "Harness origin must be an HTTP(S) localhost origin, without a path or credentials."
        ) from None
    host = "[::1]" if parsed.hostname == "::1" else "127.0.0.1"
    if port is not None and not 1 <= port <= 65535:
        raise BroadcastError("Invalid localhost port.")
    if port == {"http": 80, "https": 443}[parsed.scheme]:
        port = None
    return f"{parsed.scheme}://{host}" + (f":{port}" if port is not None else "")


def ffmpeg_executable() -> str:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        raise BroadcastError("Install FFmpeg or the optional imageio-ffmpeg package.") from None


def read_secret(env_name: str, file: str | Path | None = None) -> str:
    """Read a bounded secret from an operator-owned file or environment, never argv."""
    try:
        if file is not None:
            with Path(file).open("r", encoding="utf-8") as handle:
                value = handle.read(4097).strip()
        else:
            value = os.environ.get(env_name, "").strip()
    except (OSError, UnicodeError):
        raise BroadcastError("Unable to read the configured secret file.") from None
    if len(value) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise BroadcastError("Secret is too long or contains control characters.")
    return value


def youtube_destination(*, enable_live: bool, key_file: str | Path | None = None) -> tuple[str, str]:
    if enable_live is not True:
        raise BroadcastError("Live output is disabled. Explicit --enable-live is required.")
    key = read_secret("YOUTUBE_STREAM_KEY", key_file)
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,256}", key):
        raise BroadcastError(
            "Set a valid YOUTUBE_STREAM_KEY or --stream-key-file; never pass the key itself on the CLI."
        )
    return YOUTUBE_INGEST + key, key


def _settings(duration: float, fps: int, width: int, height: int) -> int:
    if (
        not isinstance(duration, (float, int))
        or not math.isfinite(duration)
        or not 0 < duration <= MAX_DURATION
    ):
        raise BroadcastError(f"Duration must be positive and at most {MAX_DURATION} seconds.")
    if not isinstance(fps, int) or not 1 <= fps <= 30:
        raise BroadcastError("FPS must be an integer from 1 to 30.")
    if any(not isinstance(v, int) or v < 64 or v > 1920 or v % 2 for v in (width, height)):
        raise BroadcastError("Frame dimensions must be even integers between 64 and 1920.")
    return max(1, math.ceil(duration * fps))


@dataclass(frozen=True)
class RecordingResult:
    frames: int
    duration_seconds: float
    width: int
    height: int
    output: str  # local filename or the fixed label 'YouTube RTMPS', NEVER destination/key


def _encode(
    frames: Iterable[bytes],
    *,
    output: str,
    live: bool,
    secrets: tuple[str, ...],
    duration: float,
    fps: int,
    width: int,
    height: int,
) -> RecordingResult:
    limit = _settings(duration, fps, width, height)
    command = [
        ffmpeg_executable(),
        "-hide_banner",
        "-loglevel",
        "warning",
        "-nostdin",
        "-y",
        "-f",
        "image2pipe",
        "-framerate",
        str(fps),
        "-vcodec",
        "png",
        "-i",
        "pipe:0",
    ]
    if live:
        command += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    command += [
        "-map",
        "0:v:0",
        "-vf",
        f"scale={width}:{height}:flags=lanczos,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-tune",
        "zerolatency",
        "-threads",
        "2",
        "-r",
        str(fps),
        "-g",
        str(fps * 2),
        "-t",
        str(duration),
    ]
    if live:
        # Fixed YouTube destination; certificate checking is explicitly enabled.
        command += [
            "-map",
            "1:a:0",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-b:v",
            "2500k",
            "-maxrate",
            "2500k",
            "-bufsize",
            "5000k",
            "-tls_verify",
            "1",
            "-rw_timeout",
            "15000000",
            "-f",
            "flv",
            output,
        ]
    else:
        command += ["-an", "-crf", "23", "-movflags", "+faststart", "-f", "mp4", output]
    # Never allow subprocess exceptions containing command argv (a live secret).
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, shell=False
        )
    except OSError:
        raise BroadcastError("Could not start the FFmpeg encoder.") from None
    errors: deque[bytes] = deque(maxlen=16)
    timed_out = threading.Event()

    def drain() -> None:
        assert process.stderr is not None
        while chunk := process.stderr.read(2048):
            errors.append(chunk)

    def expire() -> None:
        timed_out.set()
        if process.poll() is None:
            process.kill()

    reader = threading.Thread(target=drain, name="elsewhere-ffmpeg-stderr", daemon=True)
    reader.start()
    watchdog = threading.Timer(duration + 45, expire)
    watchdog.daemon = True
    watchdog.start()
    count = 0
    started = time.monotonic()
    failure: str | None = None
    iterator = iter(frames)
    try:
        assert process.stdin is not None
        while count < limit:
            try:
                frame = next(iterator)
            except StopIteration:
                break
            if (
                not isinstance(frame, bytes)
                or not frame.startswith(b"\x89PNG\r\n\x1a\n")
                or len(frame) > MAX_FRAME_BYTES
            ):
                raise BroadcastError("Expected a bounded PNG screenshot frame.")
            if live:
                time.sleep(max(0, started + count / fps - time.monotonic()))
            process.stdin.write(frame)
            count += 1
        process.stdin.close()
        process.wait(timeout=30)
        if not count:
            failure = "No frames were provided."
        elif process.returncode:
            failure = "FFmpeg exited unsuccessfully."
    except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
        failure = "FFmpeg stopped or timed out."
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        watchdog.cancel()
        # Closing a broken buffered pipe may itself raise; cleanup must still run.
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except OSError:
            pass
        reader.join(timeout=3)
        if process.stderr:
            process.stderr.close()
        close = getattr(iterator, "close", None)
        if close:
            close()
    if timed_out.is_set():
        failure = "Encoder exceeded the bounded recording deadline."
    if failure:
        detail = redact(b"".join(errors).decode("utf-8", errors="replace"), secrets)
        raise BroadcastError(f"{failure} {detail[-4000:]}".strip()) from None
    return RecordingResult(
        count, min(duration, count / fps), width, height, "YouTube RTMPS" if live else output
    )


def record_frames(
    frames: Iterable[bytes],
    output: str | Path,
    *,
    duration: float = 10,
    fps: int = 5,
    width: int = 960,
    height: int = 540,
) -> RecordingResult:
    """Encode local PNG frames to MP4. Caller supplies screenshots or labeled fixtures."""
    path = Path(output).expanduser().resolve()
    if path.suffix.lower() != ".mp4":
        raise BroadcastError("Recording output must be a local .mp4 file.")
    _settings(duration, fps, width, height)
    path.parent.mkdir(parents=True, exist_ok=True)
    return _encode(
        frames,
        output=str(path),
        live=False,
        secrets=(),
        duration=duration,
        fps=fps,
        width=width,
        height=height,
    )


@contextmanager
def dashboard_page(
    origin: str = "http://127.0.0.1:8765", *, read_token: str = "", width: int = 960, height: int = 540
):
    """A temporary isolated Chromium context, read-only same-origin routes only."""
    origin = validate_origin(origin)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise BroadcastError("Install playwright, then run: playwright install chromium") from None
    _settings(1, 1, width, height)
    with sync_playwright() as playwright:
        browser = None
        try:
            browser = playwright.chromium.launch(headless=True, args=["--disable-background-networking"])
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
                service_workers="block",
                accept_downloads=False,
            )

            def filter_request(route):
                request = route.request
                parsed = urlsplit(request.url)
                same_origin = f"{parsed.scheme}://{parsed.netloc}" == origin
                allowed_path = (
                    parsed.path in {"/", "/v1/status", "/healthz", "/favicon.ico"}
                    or parsed.path.startswith("/static/")
                    or re.fullmatch(r"/v1/worlds/[A-Za-z0-9_-]+/snapshot", parsed.path)
                )
                if request.method != "GET" or not same_origin or not allowed_path or parsed.query:
                    route.abort()
                    return
                try:
                    # Do not follow even a same-origin route's redirect to a remote
                    # server. Authorization must never travel to redirect targets.
                    response = route.fetch(max_redirects=0, timeout=10000)
                    if 300 <= response.status < 400:
                        route.abort()
                    else:
                        route.fulfill(response=response)
                except Exception:
                    route.abort()

            context.route("**/*", filter_request)
            context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.new_page()
            page.set_default_timeout(10000)
            page.goto(origin + "/", wait_until="domcontentloaded", timeout=15000)
            page.evaluate("token => window.elsewhereDashboard.setReadToken(token)", read_token)
            # wait_for_function uses eval internally, blocked by the harness CSP.
            # CDP evaluate of a fixed expression works without weakening the page CSP.
            deadline = time.monotonic() + 15
            while not page.evaluate("Boolean(window.elsewhereDashboard && window.elsewhereDashboard.ready)"):
                if time.monotonic() >= deadline:
                    raise BroadcastError("Dashboard did not become ready; check the read token and API.")
                page.wait_for_timeout(100)
            yield page
        except BroadcastError:
            raise
        except Exception:
            # Playwright errors may include page content or URLs. Never relay them.
            raise BroadcastError(
                "Dashboard capture failed. Check Chromium installation, localhost server and read token."
            ) from None
        finally:
            if browser:
                browser.close()


def _screenshots(page, *, duration: float, fps: int) -> Iterator[bytes]:
    start = time.monotonic()
    for index in range(math.ceil(duration * fps)):
        time.sleep(max(0, start + index / fps - time.monotonic()))
        # A slow browser should not extend capture indefinitely.
        if index and time.monotonic() - start >= duration:
            break
        yield page.screenshot(type="png", animations="disabled", timeout=10000)


def record_dashboard(
    output: str | Path,
    *,
    origin: str = "http://127.0.0.1:8765",
    duration: float = 10,
    fps: int = 5,
    width: int = 960,
    height: int = 540,
    read_token: str = "",
    screenshot: str | Path | None = None,
) -> RecordingResult:
    _settings(duration, fps, width, height)
    with dashboard_page(origin, read_token=read_token, width=width, height=height) as page:
        if screenshot:
            page.screenshot(path=str(screenshot), type="png", animations="disabled")
        return record_frames(
            _screenshots(page, duration=duration, fps=fps),
            output,
            duration=duration,
            fps=fps,
            width=width,
            height=height,
        )


def live_dashboard(
    *,
    enable_live: bool = False,
    key_file: str | Path | None = None,
    origin: str = "http://127.0.0.1:8765",
    duration: float = 60,
    fps: int = 15,
    width: int = 960,
    height: int = 540,
    read_token: str = "",
) -> RecordingResult:
    """Publish DASHBOARD video to fixed YouTube RTMPS; never enabled by default."""
    _settings(duration, fps, width, height)
    destination, key = youtube_destination(enable_live=enable_live, key_file=key_file)
    warnings.warn(
        "LIVE publishing enabled: dashboard video, NOT Roblox. The encoder's stream key "
        "is visible in its process arguments to local process inspection. Use a trusted machine.",
        RuntimeWarning,
        stacklevel=2,
    )
    with dashboard_page(origin, read_token=read_token, width=width, height=height) as page:
        return _encode(
            _screenshots(page, duration=duration, fps=fps),
            output=destination,
            live=True,
            secrets=(key, read_token),
            duration=duration,
            fps=fps,
            width=width,
            height=height,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Record the Elsewhere dashboard (NOT rendered Roblox).", allow_abbrev=False
    )
    parser.add_argument("mode", choices=("record", "live"))
    parser.add_argument("--origin", default="http://127.0.0.1:8765")
    parser.add_argument("--duration", type=float, default=10)
    parser.add_argument("--fps", type=int, default=5)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--output", default="dashboard.mp4")
    parser.add_argument("--screenshot", help="Optional local PNG still, recording mode only")
    parser.add_argument(
        "--read-token-file", help="Otherwise use ELSEWHERE_VIEW_TOKEN, kept only in browser memory"
    )
    parser.add_argument(
        "--stream-key-file", help="Otherwise use YOUTUBE_STREAM_KEY; do not put the key on argv"
    )
    parser.add_argument("--enable-live", action="store_true", help="Explicitly authorize YouTube publishing")
    args = parser.parse_args(argv)
    try:
        common = dict(
            origin=args.origin,
            duration=args.duration,
            fps=args.fps,
            width=args.width,
            height=args.height,
            read_token=read_secret("ELSEWHERE_VIEW_TOKEN", args.read_token_file),
        )
        if args.mode == "record":
            if args.enable_live or args.stream_key_file:
                raise BroadcastError("Live-only flags are not accepted in recording mode.")
            result = record_dashboard(args.output, screenshot=args.screenshot, **common)
        else:
            result = live_dashboard(enable_live=args.enable_live, key_file=args.stream_key_file, **common)
        print(f"Dashboard only: {result.frames} frames, {result.duration_seconds:.2f}s → {result.output}")
        return 0
    except BroadcastError as exc:
        print(f"Broadcast error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Capture stopped by operator.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
