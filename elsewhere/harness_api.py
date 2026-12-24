"""Independent, framework-neutral ASGI v3 transport; no operator routes.

Behind a remote TLS proxy, explicitly configure the bind and preserve Authorization.
Never enable request-header/body logging at the proxy. Bearer identities are derived
here, but the store MUST recheck role, credential and lease inside each transaction.
This app deliberately does not mount or change the older resident geometry API.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from pydantic import ValidationError

from .harness_types import ClaimRequest, CompleteRequest, HarnessError, SubmitRequest

JSON_LIMIT = 2 * 1024 * 1024
ARTIFACT_LIMIT = 16 * 1024 * 1024
ARTIFACT_NAMES = frozenset({"place.rbxlx", "preview.png", "recording.mp4", "playtest.json"})
RUN_PATH = re.compile(r"^/v3/runs/([A-Za-z0-9_-]{1,128})/(complete|artifacts/([A-Za-z0-9.]+))$")


class _HTTPError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON field")
        value[key] = item
    return value


def _json(body):
    def invalid(_):
        raise ValueError("nonfinite JSON")
    value = json.loads(body, object_pairs_hook=_object, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("object required")
    return value


class HarnessApp:
    def __init__(self, store):
        self.store = store

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif event["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        try:
            # Header ambiguity is rejected instead of selecting one credential.
            headers = {}
            for key, value in scope.get("headers", []):
                key = key.lower()
                if key in headers and key in {b"authorization", b"content-length", b"content-type", b"x-harness-lease"}:
                    raise _HTTPError(400, "invalid_headers")
                headers[key] = value
            status, payload, binary = await self.dispatch(scope, headers, receive)
        except _HTTPError as exc:
            status, payload, binary = exc.status, {"error": exc.code}, False
        except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
            # Includes HarnessError: store messages and validation inputs are private.
            status, payload, binary = 400, {"error": "request_rejected"}, False
        except Exception:
            status, payload, binary = 500, {"error": "internal_error"}, False
        try:
            body = payload if binary else json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
        except Exception:
            status, binary, body = 500, False, b'{"error":"internal_error"}'
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/octet-stream" if binary else b"application/json"),
            (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ]})
        await send({"type": "http.response.body", "body": body})

    async def dispatch(self, scope, headers, receive):
        method, path = scope["method"], scope["path"]
        if scope.get("query_string"):
            raise _HTTPError(400, "query_not_allowed")
        if method == "GET" and path == "/healthz":
            return 200, {"status": "ok", "protocol": "free-will-harness-v3"}, False
        match = RUN_PATH.fullmatch(path)
        role = None
        if (method, path) in {("GET", "/v3/observe"), ("POST", "/v3/submit")}:
            role = "agent"
        elif (method, path) == ("POST", "/v3/claim"):
            role = "worker"
        elif match and ((match[2] == "complete" and method == "POST") or
                        (match[3] in ARTIFACT_NAMES and method in {"PUT", "GET"})):
            role = "worker"
        if role is None:
            raise _HTTPError(404, "not_found")
        auth = headers.get(b"authorization", b"")
        if not auth.startswith(b"Bearer ") or not 20 <= len(auth[7:]) <= 4096:
            raise _HTTPError(401, "unauthorized")
        try:
            token = auth[7:].decode("ascii")
            if any(ord(c) <= 32 or ord(c) >= 127 for c in token):
                raise ValueError()
            principal = await asyncio.to_thread(self.store.authenticate, token)
        except (HarnessError, ValueError, UnicodeError):
            raise _HTTPError(401, "unauthorized") from None
        if principal.get("role") != role:
            raise _HTTPError(403, "forbidden")
        if method == "GET":
            if path == "/v3/observe":
                return 200, await asyncio.to_thread(self.store.observe, principal), False
            data = await asyncio.to_thread(self.store.get_artifact, principal, match[1], match[3])
            return 200, data, True
        binary = method == "PUT"
        limit = ARTIFACT_LIMIT if binary else JSON_LIMIT
        content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        if content_type != (b"application/octet-stream" if binary else b"application/json"):
            raise _HTTPError(415, "unsupported_media_type")
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            if not raw_length.isdigit():
                raise _HTTPError(400, "invalid_length")
            if int(raw_length) > limit:
                raise _HTTPError(413, "body_too_large")
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                raise _HTTPError(400, "incomplete_body")
            chunk = message.get("body", b"")
            if len(data) + len(chunk) > limit:
                raise _HTTPError(413, "body_too_large")
            data.extend(chunk)
            if not message.get("more_body", False):
                break
        if raw_length is not None and len(data) != int(raw_length):
            raise _HTTPError(400, "invalid_length")
        if binary:
            lease = headers.get(b"x-harness-lease", b"").decode("ascii")
            if not 20 <= len(lease) <= 200 or any(ord(c) <= 32 or ord(c) >= 127 for c in lease):
                raise _HTTPError(400, "invalid_lease")
            result = await asyncio.to_thread(self.store.put_artifact, principal, match[1], lease, match[3], bytes(data))
        else:
            value = _json(data)
            if path == "/v3/submit":
                request = SubmitRequest.model_validate(value)
                result = await asyncio.to_thread(self.store.submit, principal, request, managed=False)
            elif path == "/v3/claim":
                request = ClaimRequest.model_validate(value)
                result = await asyncio.to_thread(self.store.claim, principal, request.stages)
            else:
                request = CompleteRequest.model_validate(value)
                result = await asyncio.to_thread(self.store.complete, principal, match[1], request.lease, request.result)
        return 200, result, False


def create_app(root: Path | str):
    """Create the independent ASGI app using an owner-private store root."""
    from .harness_store import HarnessStore
    return HarnessApp(HarnessStore(Path(root)))
