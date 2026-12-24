"""Synthetic offline tests only: no Roblox uploads, credentials or personal content."""

from dataclasses import replace
from email import policy
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from elsewhere import place_publish as pub


CANARY = "SYNTHETIC-KEY-DO-NOT-USE"
PLACE = b'<roblox version="4"><!-- synthetic offline fixture --></roblox>'


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A test attempted a real network connection")
    monkeypatch.setattr(pub.http.client, "HTTPSConnection", forbidden)


@pytest.fixture
def options(tmp_path):
    place = tmp_path / "fixture.rbxlx"
    place.write_bytes(PLACE)
    key = tmp_path / "private-key"
    key.write_text(CANARY + "\n", encoding="ascii")
    key.chmod(0o600)
    return pub.Options(place, "123456", True, live=True,
                       confirm_place_id="123456", key_file=key)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, value):
        self.sleeps.append(value)
        self.now += value


class Transport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, path, headers, body, timeout):
        self.calls.append((method, path, dict(headers), body, timeout))
        assert self.responses, "unexpected extra request/retry"
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, tuple):
            return response
        return 200, json.dumps(response).encode()


def complete(published=True, **overrides):
    result = {"path": "assets/123456", "revisionId": "7", "isPublished": published}
    result.update(overrides)
    return {"path": "operations/offline-123", "done": True, "response": result}


def invoke(options, transport):
    clock = FakeClock()
    return pub.run(options, transport=transport, clock=clock, sleep=clock.sleep)


def test_default_dry_run_never_reads_key_or_uses_transport(options, monkeypatch):
    def forbidden(*args):
        pytest.fail("dry-run read a key or called transport")
    monkeypatch.setattr(pub, "_read_key", forbidden)
    result = pub.run(replace(options, live=False, confirm_place_id=None, key_file=None), transport=forbidden)
    assert result == {
        "place_id": "123456", "action": "publish", "bytes": len(PLACE),
        "sha256": hashlib.sha256(PLACE).hexdigest(), "status": "local-dry-run",
        "network_used": False, "roblox_verified": False,
        "notice": "Local file checks only; no Roblox validation, upload or publication occurred.",
    }


@pytest.mark.parametrize("published", [True, False])
@pytest.mark.parametrize("suffix,media", [(".rbxlx", "application/xml"), (".rbxl", "application/octet-stream")])
def test_exact_patch_multipart_and_get_completion(options, published, suffix, media):
    file = options.file.with_name('local-private-name"\r\n' + suffix) if os.name == "posix" else options.file.with_suffix(suffix)
    file.write_bytes(PLACE)
    options = replace(options, file=file, published=published)
    transport = Transport({"path": "operations/offline-123"}, {"done": False}, complete(published))
    result = invoke(options, transport)
    assert result["published"] is published
    assert result["action"] == ("publish" if published else "save-unpublished")
    assert result["revision_id"] == "7"
    assert result["roblox_verified"] is True
    assert [c[0] for c in transport.calls] == ["PATCH", "GET", "GET"]
    method, path, headers, body, timeout = transport.calls[0]
    assert path == "/assets/v1/assets/123456"
    assert headers["x-api-key"] == CANARY
    assert timeout == 15
    message = BytesParser(policy=policy.default).parsebytes(
        f'Content-Type: {headers["Content-Type"]}\r\nMIME-Version: 1.0\r\n\r\n'.encode() + body
    )
    parts = list(message.iter_parts())
    assert len(parts) == 2
    assert parts[0].get_param("name", header="content-disposition") == "request"
    request_payload = parts[0].get_payload(decode=True)
    assert isinstance(request_payload, bytes)
    assert json.loads(request_payload) == {
        "assetId": 123456, "assetType": "Place", "published": published,
    }
    assert parts[1].get_param("name", header="content-disposition") == "fileContent"
    assert parts[1].get_filename() == "place" + suffix
    assert parts[1].get_content_type() == media
    assert parts[1].get_payload(decode=True) == PLACE
    assert b"local-private-name" not in body
    for call in transport.calls[1:]:
        assert call[1] == "/assets/v1/operations/offline-123"
        assert call[3] is None
        assert call[2] == {"x-api-key": CANARY, "Accept": "application/json"}


@pytest.mark.parametrize("value", ["", "0", "001", "-1", "+1", "1.0", "1e4", "１２３", "123\n", "1/2", "https://evil/1", "1" * 21, 123, True])
def test_place_ids_are_exact_canonical_strings(options, value):
    with pytest.raises(pub.PublishError):
        invoke(replace(options, place_id=value, confirm_place_id=value), Transport())


@pytest.mark.parametrize("changes", [
    {"confirm_place_id": None}, {"confirm_place_id": "999"}, {"confirm_place_id": "0123456"},
    {"key_file": None}, {"live": False}, {"published": None}, {"live": 1},
    {"live": False, "confirm_place_id": None},
])
def test_live_opt_in_and_key_requirements(options, changes):
    with pytest.raises(pub.PublishError):
        invoke(replace(options, **changes), Transport())


@pytest.mark.parametrize("field,value", [
    ("timeout", 0), ("timeout", -1), ("timeout", 31), ("timeout", float("nan")),
    ("timeout", float("inf")), ("timeout", True), ("poll_seconds", 301),
    ("poll_seconds", 0), ("poll_interval", 0), ("poll_interval", 31),
    ("max_polls", 0), ("max_polls", 61), ("max_polls", 1.5), ("max_polls", True),
])
def test_bounded_limits(options, field, value):
    with pytest.raises(pub.PublishError):
        invoke(replace(options, **{field: value}), Transport())


@pytest.mark.parametrize("suffix", [".txt", ".rbxm", "", ".rbxlx.exe"])
def test_wrong_extension(options, suffix):
    with pytest.raises(pub.PublishError, match="extension"):
        invoke(replace(options, file=options.file.with_suffix(suffix)), Transport())


@pytest.mark.parametrize("kind", ["empty", "large", "directory", "missing"])
def test_place_file_bounds_and_type(options, monkeypatch, kind):
    monkeypatch.setattr(pub, "MAX_PLACE_BYTES", 64)
    if kind == "empty":
        options.file.write_bytes(b"")
    elif kind == "large":
        options.file.write_bytes(b"x" * 65)
    elif kind == "directory":
        options.file.unlink()
        options.file.mkdir()
    else:
        options.file.unlink()
    with pytest.raises(pub.PublishError):
        invoke(options, Transport())


def test_exact_size_limit_accepted(options, monkeypatch):
    monkeypatch.setattr(pub, "MAX_PLACE_BYTES", len(PLACE))
    result = invoke(replace(options, live=False, key_file=None, confirm_place_id=None), Transport())
    assert result["bytes"] == len(PLACE)


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink and nonblocking FIFO tests")
@pytest.mark.parametrize("kind", ["leaf", "parent", "key", "fifo"])
def test_symlinks_and_fifo_rejected(options, tmp_path, kind):
    if kind == "leaf":
        link = tmp_path / "link.rbxlx"
        link.symlink_to(options.file)
        options = replace(options, file=link)
    elif kind == "parent":
        link = tmp_path / "parent"
        link.symlink_to(tmp_path, target_is_directory=True)
        options = replace(options, file=link / options.file.name)
    elif kind == "key":
        link = tmp_path / "linked-key"
        link.symlink_to(options.key_file)
        options = replace(options, key_file=link)
    else:
        options.file.unlink()
        os.mkfifo(options.file)
    with pytest.raises(pub.PublishError):
        invoke(options, Transport())


def test_parent_traversal_rejected(options):
    with pytest.raises(pub.PublishError, match="traversal"):
        invoke(replace(options, file=options.file.parent / ".." / options.file.parent.name / options.file.name), Transport())


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership and modes")
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o666])
def test_private_key_permissions_required(options, mode):
    options.key_file.chmod(mode)
    with pytest.raises(pub.PublishError, match="owner-only"):
        invoke(options, Transport())


@pytest.mark.skipif(os.name != "posix", reason="POSIX owner test")
def test_key_owner_and_hardlinks(options, monkeypatch):
    uid = os.getuid()
    monkeypatch.setattr(pub.os, "getuid", lambda: uid + 1)
    with pytest.raises(pub.PublishError, match="owner-only"):
        pub._read_key(options.key_file)
    monkeypatch.setattr(pub.os, "getuid", lambda: uid)
    os.link(options.key_file, options.key_file.with_name("hardlink"))
    with pytest.raises(pub.PublishError, match="hard links"):
        pub._read_key(options.key_file)


@pytest.mark.parametrize("data", [b"", b"\n", b"a\nb", b"a\r\nb", b" a", b"a ", b"a\x00", b"\xff", b"a" * (pub.MAX_KEY_BYTES + 1)])
def test_malformed_keys_rejected(options, data):
    options.key_file.write_bytes(data)
    with pytest.raises(pub.PublishError):
        invoke(options, Transport())


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_key_newline_handling(options, ending):
    options.key_file.write_bytes(CANARY.encode() + ending)
    assert pub._read_key(options.key_file) == CANARY


def test_file_change_during_read_fails_closed(options, monkeypatch):
    original = os.read
    changed = False

    def mutate(fd, size):
        nonlocal changed
        result = original(fd, size)
        if not changed:
            changed = True
            options.file.write_bytes(PLACE + b"changed")
        return result

    monkeypatch.setattr(pub.os, "read", mutate)
    with pytest.raises(pub.PublishError, match="changed"):
        invoke(options, Transport())


@pytest.mark.parametrize("path", [
    "https://evil.example/operations/x", "https://apis.roblox.com/assets/v1/operations/x",
    "//evil.example/operations/x", "/operations/x", "operations/../assets/1",
    "operations/x?target=evil", "operations/x#frag", "operations/x/y", "operations/x\\y",
    "operations/%2e%2e", "operations/x\r\nHost: evil", "operations/", "operations/é",
    "operations/" + "a" * 129, "operations/x\n", None, {}, 7,
])
def test_operation_path_injection_rejected_without_get(options, path):
    transport = Transport({"path": path})
    with pytest.raises(pub.PublishError, match="unsafe operation path.*Outcome uncertain"):
        invoke(options, transport)
    assert len(transport.calls) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308, 400, 401, 403, 404, 409, 429, 500, 503])
def test_http_failures_no_upload_retry_and_no_body_leak(options, status):
    transport = Transport((status, CANARY.encode()))
    with pytest.raises(pub.PublishError) as error:
        invoke(options, transport)
    assert CANARY not in str(error.value)
    assert pub.UNCERTAIN in str(error.value)
    assert len(transport.calls) == 1


@pytest.mark.parametrize("failure", [TimeoutError(CANARY), OSError(CANARY), ValueError(CANARY), KeyboardInterrupt()])
def test_upload_transport_failure_uncertain_not_retried(options, failure):
    transport = Transport(failure)
    with pytest.raises(pub.PublishError) as error:
        invoke(options, transport)
    assert CANARY not in str(error.value)
    assert pub.UNCERTAIN in str(error.value)
    assert len(transport.calls) == 1


@pytest.mark.parametrize("raw", [
    CANARY.encode(), b"[]", b"null", b"{", b"\xff", b"{}",
    b'{"path":"operations/ok","path":"operations/other"}',
    b"[" * 1100 + b"]" * 1100, b"x" * (pub.MAX_RESPONSE_BYTES + 1),
])
def test_malformed_or_oversized_upload_response(options, raw):
    transport = Transport((200, raw))
    with pytest.raises(pub.PublishError) as error:
        invoke(options, transport)
    assert CANARY not in str(error.value)
    assert pub.UNCERTAIN in str(error.value)
    assert len(transport.calls) == 1


@pytest.mark.parametrize("response", [
    {"done": True, "error": {"code": 99, "message": CANARY}},
    {"done": True, "response": {}}, {"done": "true"}, {"done": 1}, {},
    {"path": "operations/wrong", "done": False},
    complete(path="assets/999"), complete(isPublished=False), complete(revisionId=7),
    complete(revisionId="7\n"), complete(revisionId=CANARY), complete(revisionId=None),
    {"done": True, "response": [], "error": None},
])
def test_operation_failures_and_exact_confirmation(options, response):
    transport = Transport({"path": "operations/offline-123"}, response)
    with pytest.raises(pub.PublishError) as error:
        invoke(options, transport)
    assert CANARY not in str(error.value)
    assert pub.UNCERTAIN in str(error.value)
    assert [call[0] for call in transport.calls] == ["PATCH", "GET"]


def test_poll_http_failure_no_retry(options):
    transport = Transport({"path": "operations/offline-123"}, (503, CANARY.encode()))
    with pytest.raises(pub.PublishError, match="Outcome uncertain"):
        invoke(options, transport)
    assert len(transport.calls) == 2


def test_poll_attempt_limit(options):
    transport = Transport({"path": "operations/offline-123"}, *[{"done": False}] * 3)
    clock = FakeClock()
    with pytest.raises(pub.PublishError, match="polling reached.*Outcome uncertain"):
        pub.run(replace(options, max_polls=3), transport=transport, clock=clock, sleep=clock.sleep)
    assert [c[0] for c in transport.calls] == ["PATCH", "GET", "GET", "GET"]
    assert clock.sleeps == [2.0, 2.0]


def test_poll_deadline_and_request_timeout_are_bounded(options):
    transport = Transport({"path": "operations/offline-123"}, {"done": False})
    clock = FakeClock()
    with pytest.raises(pub.PublishError, match="polling reached"):
        pub.run(replace(options, poll_seconds=0.5), transport=transport, clock=clock, sleep=clock.sleep)
    assert len(transport.calls) == 2
    assert transport.calls[1][4] == 0.5
    assert clock.sleeps == [0.5]


def test_completion_after_deadline_is_not_claimed_success(options):
    clock = FakeClock()
    base = Transport({"path": "operations/offline-123"}, complete())

    def delayed(*args):
        result = base(*args)
        if args[0] == "GET":
            clock.now += 2
        return result

    with pytest.raises(pub.PublishError, match="polling reached"):
        pub.run(replace(options, poll_seconds=1), transport=delayed, clock=clock, sleep=clock.sleep)


class FakeSocket:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)


class FakeResponse:
    def __init__(self, status=200, body=b"{}"):
        self.status = status
        self.body = body
        self.reads = 0

    def isclosed(self):
        return not self.body

    def close(self):
        pass

    def read1(self, size):
        self.reads += 1
        result, self.body = self.body[:size], self.body[size:]
        return result


class FakeConnection:
    def __init__(self, response):
        self.response = response
        self.sock = FakeSocket()
        self.requests = []
        self.closed = False

    def connect(self):
        pass

    def request(self, *args, **kwargs):
        self.requests.append((args, kwargs))

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


def fake_https(monkeypatch, response):
    connection = FakeConnection(response)
    creations = []

    def factory(host, *, timeout, context):
        creations.append((host, timeout, context))
        return connection

    monkeypatch.setattr(pub.http.client, "HTTPSConnection", factory)
    return connection, creations


def test_real_transport_fixed_host_tls_and_ignores_proxy_environment(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://evil.example")
    monkeypatch.setenv("HTTP_PROXY", "http://evil.example")
    monkeypatch.setenv("ROBLOX_API_URL", "https://evil.example")
    connection, creations = fake_https(monkeypatch, FakeResponse())
    assert pub._https_request("PATCH", "/assets/v1/assets/123456", {}, b"fixture", 2) == (200, b"{}")
    host, timeout, context = creations[0]
    assert host == "apis.roblox.com" and timeout == 2
    assert context.check_hostname and context.verify_mode == pub.ssl.CERT_REQUIRED
    assert len(connection.requests) == 1 and connection.closed
    assert all(0 < value <= 2 for value in connection.sock.timeouts)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308, 401, 500])
def test_transport_does_not_read_error_body_or_follow_redirect(monkeypatch, status):
    response = FakeResponse(status, CANARY.encode())
    connection, creations = fake_https(monkeypatch, response)
    assert pub._https_request("PATCH", "/assets/v1/assets/123456", {}, b"fixture", 2) == (status, b"")
    assert response.reads == 0
    assert len(creations) == len(connection.requests) == 1
    assert connection.closed


def test_real_transport_bounds_body_and_closes(monkeypatch):
    response = FakeResponse(body=b"x" * (pub.MAX_RESPONSE_BYTES + 2))
    connection, _ = fake_https(monkeypatch, response)
    with pytest.raises(pub.PublishError, match="size limit"):
        pub._https_request("GET", "/assets/v1/operations/test", {}, None, 2)
    assert len(response.body) == 1
    assert connection.closed


def test_transport_sanitizes_exception_and_closes(monkeypatch):
    connection, _ = fake_https(monkeypatch, FakeResponse())

    def fail(*args, **kwargs):
        raise OSError(CANARY)

    monkeypatch.setattr(connection, "request", fail)
    with pytest.raises(pub.PublishError) as error:
        pub._https_request("PATCH", "/assets/v1/assets/123456", {}, b"fixture", 2)
    assert CANARY not in str(error.value)
    assert connection.closed


@pytest.mark.parametrize("path", ["https://evil/", "//evil/", "/assets/v1/operations/../x", "/assets/v1/operations/%2f", "/assets/v1/operations/x?y"])
def test_transport_rejects_unsafe_paths_before_connection(path):
    with pytest.raises(pub.PublishError, match="Unsafe"):
        pub._https_request("GET", path, {}, None, 1)



@pytest.mark.parametrize("wire_body,expected", [
    (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}", b"{}"),
    (b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{}", b"{}"),
    (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n", b"{}"),
])
def test_actual_http_response_parser_with_synthetic_socket(monkeypatch, wire_body, expected):
    class Wire(FakeSocket):
        def makefile(self, mode):
            return io.BytesIO(wire_body)

    wire = Wire()
    response = pub.http.client.HTTPResponse(wire)
    response.begin()
    connection, _ = fake_https(monkeypatch, response)
    connection.sock = wire

    def hand_off():
        connection.sock = None  # http.client does this for Connection: close.
        return response

    monkeypatch.setattr(connection, "getresponse", hand_off)
    assert pub._https_request("GET", "/assets/v1/operations/test", {}, None, 2) == (200, expected)
    assert connection.closed and response.isclosed()


def test_truncated_http_response_rejected(monkeypatch):
    response = FakeResponse(body=b"{}")
    response.length = 100
    connection, _ = fake_https(monkeypatch, response)
    with pytest.raises(pub.PublishError, match="incomplete"):
        pub._https_request("GET", "/assets/v1/operations/test", {}, None, 2)
    assert connection.closed


def test_request_deadline_watchdog_shutdown_and_cleanup(monkeypatch):
    connection, _ = fake_https(monkeypatch, FakeResponse())
    timers = []
    shutdowns = []
    monkeypatch.setattr(connection.sock, "shutdown", shutdowns.append, raising=False)

    class Timer:
        def __init__(self, duration, callback):
            self.duration, self.callback = duration, callback
            self.cancelled = self.joined = self.started = False
            timers.append(self)

        def start(self):
            self.started = True

        def cancel(self):
            self.cancelled = True

        def join(self):
            self.joined = True

    def timeout():
        timers[0].callback()
        raise TimeoutError(CANARY)

    monkeypatch.setattr(pub.threading, "Timer", Timer)
    monkeypatch.setattr(connection, "getresponse", timeout)
    with pytest.raises(pub.PublishError) as error:
        pub._https_request("GET", "/assets/v1/operations/test", {}, None, 2)
    assert CANARY not in str(error.value)
    assert shutdowns == [pub.socket.SHUT_RDWR]
    assert len(timers) == 1 and 0 < timers[0].duration <= 2
    assert timers[0].started and timers[0].cancelled and timers[0].joined
    assert connection.closed


def test_connect_consuming_deadline_does_not_send_upload(monkeypatch):
    connection, _ = fake_https(monkeypatch, FakeResponse())
    clock = FakeClock()
    monkeypatch.setattr(pub.time, "monotonic", clock)
    monkeypatch.setattr(connection, "connect", lambda: clock.sleep(3))
    with pytest.raises(pub.PublishError):
        pub._https_request("PATCH", "/assets/v1/assets/123456", {}, b"fixture", 2)
    assert not connection.requests and connection.closed


def test_cli_dry_run_output(options, capsys):
    assert pub.main([str(options.file), "--place-id", "123456", "--save-unpublished"]) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["action"] == "save-unpublished"
    assert result["status"] == "local-dry-run"
    assert result["roblox_verified"] is False
    assert not captured.err
    assert str(options.file) not in captured.out


@pytest.mark.parametrize("args", [
    ["--api-key", CANARY], ["--token", CANARY], ["--timeout", CANARY],
    ["--live", "--dry-run"], ["--publish", "--save-unpublished"], ["--li"],
])
def test_cli_parse_errors_do_not_echo_unknown_arguments(options, args, capsys):
    with pytest.raises(SystemExit) as error:
        pub.main([str(options.file), "--place-id", "123456", "--publish", *args])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert CANARY not in output.err + output.out
    assert "Argument values suppressed" in output.err


def test_cli_requires_explicit_publish_or_save_mode(options, capsys):
    with pytest.raises(SystemExit) as error:
        pub.main([str(options.file), "--place-id", "123456"])
    assert error.value.code == 2
    assert "Invalid publisher arguments" in capsys.readouterr().err


def test_cli_live_failure_sanitized_and_no_success_output(options, monkeypatch, capsys):
    transport = Transport(OSError(CANARY))
    monkeypatch.setattr(pub, "_https_request", transport)
    assert pub.main([str(options.file), "--place-id", "123456", "--publish", "--live",
                     "--confirm-place-id", "123456", "--key-file", str(options.key_file)]) == 1
    output = capsys.readouterr()
    assert not output.out
    assert CANARY not in output.err
    assert "Outcome uncertain" in output.err
    assert len(transport.calls) == 1


def test_cli_local_failure_sanitized(options, capsys):
    assert pub.main([str(options.file.with_name(CANARY + ".rbxl")), "--place-id", "123456", "--publish"]) == 1
    output = capsys.readouterr()
    assert not output.out and CANARY not in output.err
    assert "Traceback" not in output.err


def test_module_cli_in_real_subprocess_dry_run(options):
    result = subprocess.run(
        [sys.executable, "-m", "elsewhere.place_publish", str(options.file),
         "--place-id", "123456", "--publish", "--dry-run"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10,
        env={**os.environ, "ROBLOX_API_KEY": CANARY},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["network_used"] is False
    assert CANARY not in result.stdout + result.stderr


def test_publisher_not_imported_by_agent_protocol():
    root = Path(__file__).resolve().parents[1] / "elsewhere"
    for name in ("harness_api.py", "harness_sdk.py", "harness_author.py", "harness_types.py"):
        assert "place_publish" not in (root / name).read_text()
