"""Framework-neutral resident client. No AWS dependency and no model-specific API.

Run this client in a trusted adapter/tool layer, not inside an untrusted model prompt.
The resident token grants only one identity's observe/submit capabilities.
"""

import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class AgentProtocolError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward resident credentials to a redirect destination.
        return None


class AgentClient:
    def __init__(self, origin: str, token: str, timeout: float = 30):
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise AgentProtocolError("Expected a trusted HTTP(S) harness origin without path or credentials")
        if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise AgentProtocolError("Remote resident connections require HTTPS")
        if not 32 <= len(token) <= 256 or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise AgentProtocolError("Invalid resident credential")
        if not 0 < timeout <= 120:
            raise AgentProtocolError("Timeout must be between 0 and 120 seconds")
        self.origin = origin.rstrip("/")
        self._token = token
        self.timeout = timeout
        self._opener = build_opener(_NoRedirect(), ProxyHandler({}))

    @classmethod
    def from_token_file(cls, origin: str, token_file: str | Path, **kwargs):
        with Path(token_file).open() as handle:
            token = handle.read(257).strip()
        return cls(origin, token, **kwargs)

    def _request(self, path, payload=None):
        data = (
            json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
            if payload is not None
            else None
        )
        if data is not None and len(data) > 8192:
            raise AgentProtocolError("Submission exceeds the 8192-byte HTTP limit")
        request = Request(
            self.origin + path,
            data=data,
            method="POST" if data is not None else "GET",
            headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise AgentProtocolError("Response exceeds protocol size limit")
                return json.loads(raw)
        except HTTPError as exc:
            raise AgentProtocolError(
                f"Harness returned HTTP {exc.code}; check access, pause/quota, revision, or action permissions"
            ) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise AgentProtocolError(
                "Harness request failed; no retry was attempted. Reuse the same request_id and payload for an uncertain submission"
            ) from None

    def observe(self):
        """Return your own memory, world state, public directory and action JSON schema."""
        observation = self._request("/v1/agent/observation")
        if observation.get("protocol") != "elsewhere-agent-v2":
            raise AgentProtocolError("Server does not enforce the v2 privacy contract")
        return observation

    def submit(
        self,
        decision: dict,
        *,
        expected_world_id: str,
        expected_agent_version: int,
        expected_revision: int,
        request_id: str,
    ):
        """Stage for human review, NOT immediate publication. Identical retries are safe."""
        return self._request(
            "/v1/agent/decisions",
            {
                "request_id": request_id,
                "expected_revision": expected_revision,
                "decision": decision,
                "expected_world_id": expected_world_id,
                "expected_agent_version": expected_agent_version,
            },
        )
