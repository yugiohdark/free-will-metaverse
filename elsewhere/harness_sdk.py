"""Standard-library-only, fixed-origin v3 client for agents and trusted workers.

No redirects, ambient proxy configuration, automatic retries, or operator methods.
Keep the exact submit envelope/request_id after an uncertain request. A timeout
is not proof that a mutation did not occur. Runtime worker spending is unmetered.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import ssl
import stat
from urllib.parse import urlsplit

JSON_LIMIT = 2 * 1024 * 1024
ARTIFACT_LIMIT = 16 * 1024 * 1024
ARTIFACT_NAMES = frozenset({"place.rbxlx", "preview.png", "recording.mp4", "playtest.json"})


class HarnessClientError(RuntimeError):
    """Safe fixed error: never includes response text, headers or credentials."""
    def __init__(self, code: str, status: int | None = None):
        self.code, self.status = code, status
        super().__init__(code if status is None else f"{code} (HTTP {status})")


def read_token_file(path: str | Path) -> str:
    """Read an owner-only regular, singly linked file without following a symlink.

POSIX ownership/mode enforcement is tested on Linux. Windows ACL isolation must
be provisioned independently; POSIX mode bits are not a Windows ACL guarantee.
"""
    fd = None
    try:
        path = Path(path)
        if path.is_symlink():
            raise ValueError()
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077 or
                info.st_size > 4096 or (hasattr(os, "getuid") and info.st_uid != os.getuid())):
            raise ValueError()
        token = os.read(fd, 4097).decode("ascii").strip()
        if not 20 <= len(token) <= 4096 or any(ord(c) <= 32 or ord(c) >= 127 for c in token):
            raise ValueError()
        return token
    except Exception:
        raise HarnessClientError("invalid_token_file") from None
    finally:
        if fd is not None:
            os.close(fd)


def _origin(value):
    try:
        if not isinstance(value, str) or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
            raise ValueError()
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None or
                url.password is not None or url.path not in {"", "/"} or url.query or url.fragment or
                "\\" in value or "%" in url.hostname):
            raise ValueError()
        loopback = url.hostname.lower() == "localhost"
        if not loopback:
            try:
                loopback = ipaddress.ip_address(url.hostname).is_loopback
            except ValueError:
                pass
        if url.scheme == "http" and not loopback:
            raise ValueError()
        port = url.port if url.port is not None else (443 if url.scheme == "https" else 80)
        if not 1 <= port <= 65535:
            raise ValueError()
        return url.scheme, url.hostname, port
    except Exception:
        raise HarnessClientError("invalid_origin") from None


class HarnessClient:
    def __init__(self, origin: str, token_file: str | Path, *, timeout: float = 30):
        self._scheme, self._host, self._port = _origin(origin)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise HarnessClientError("invalid_timeout")
        self._timeout = timeout
        self._token_file = Path(token_file)
        # Validate immediately and re-read each request, so local rotation works.
        read_token_file(self._token_file)

    @classmethod
    def from_token_file(cls, origin, token_file, **kwargs):
        return cls(origin, token_file, **kwargs)

    def _request(self, method, path, payload=None, *, data=None, lease=None, binary=False):
        token = read_token_file(self._token_file)
        headers = {"Authorization": "Bearer " + token, "Accept": "application/octet-stream" if binary else "application/json"}
        body = None
        if payload is not None:
            try:
                body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
            except Exception:
                raise HarnessClientError("invalid_request") from None
            if len(body) > JSON_LIMIT:
                raise HarnessClientError("body_too_large")
            headers["Content-Type"] = "application/json"
        if data is not None:
            if not isinstance(data, bytes) or len(data) > ARTIFACT_LIMIT:
                raise HarnessClientError("invalid_artifact")
            if not isinstance(lease, str) or not 20 <= len(lease) <= 200 or any(ord(c) <= 32 or ord(c) >= 127 for c in lease):
                raise HarnessClientError("invalid_lease")
            body = data
            headers.update({"Content-Type": "application/octet-stream", "X-Harness-Lease": lease})
        connection = None
        try:
            if self._scheme == "https":
                connection = http.client.HTTPSConnection(self._host, self._port, timeout=self._timeout, context=ssl.create_default_context())
            else:
                connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            # Do not read, echo, or follow an error/redirect response.
            if not 200 <= response.status < 300:
                raise HarnessClientError("http_error", response.status)
            limit = ARTIFACT_LIMIT if binary else JSON_LIMIT + 65536
            length = response.getheader("Content-Length")
            if length is not None and (not length.isdigit() or int(length) > limit):
                raise HarnessClientError("invalid_response")
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise HarnessClientError("response_too_large")
            if binary:
                return raw
            if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
                raise HarnessClientError("invalid_response")
            result = json.loads(raw)
            if result is not None and not isinstance(result, (dict, list)):
                raise HarnessClientError("invalid_response")
            return result
        except HarnessClientError:
            raise
        except Exception:
            # Includes uncertain writes. Do not silently retry them.
            raise HarnessClientError("transport_or_response_error") from None
        finally:
            if connection is not None:
                connection.close()

    def observe(self):
        return self._request("GET", "/v3/observe")

    def submit(self, envelope: dict):
        """Send the caller's exact request_id/envelope; never inject managed authority."""
        return self._request("POST", "/v3/submit", envelope)

    def claim(self, stages: list[str]):
        return self._request("POST", "/v3/claim", {"stages": stages})

    @staticmethod
    def _run(run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run_id):
            raise HarnessClientError("invalid_run")
        return "/v3/runs/" + run_id

    def complete(self, run_id: str, lease: str, result: dict):
        return self._request("POST", self._run(run_id) + "/complete", {"lease": lease, "result": result})

    def put_artifact(self, run_id: str, lease: str, name: str, data: bytes):
        if name not in ARTIFACT_NAMES:
            raise HarnessClientError("invalid_artifact")
        return self._request("PUT", self._run(run_id) + "/artifacts/" + name, data=data, lease=lease)

    def get_artifact(self, run_id: str, name: str) -> bytes:
        if name not in ARTIFACT_NAMES:
            raise HarnessClientError("invalid_artifact")
        return self._request("GET", self._run(run_id) + "/artifacts/" + name, binary=True)
