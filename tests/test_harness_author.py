import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from elsewhere.harness_author import (AuthorContext, AuthorResult, AuthorSettings, BedrockAuthor,
                                      DemoAuthor, author_once)
from elsewhere.harness_types import HarnessError, ProjectPolicy, SourceBundle


class FakeStore:
    def __init__(self, root):
        self.root = root
        self.project = ProjectPolicy(project_id="demo", charter="Create an original small world",
                                     source_mode="managed", allow_unattended_managed=True)
        self.records = []
        self.ledger = []
        self.revoked = False

    def policy(self, project):
        return self.project

    def authenticate(self, token):
        if self.revoked:
            raise HarnessError("Revoked")
        return {"project_id": "demo", "role": "agent"}

    def observe(self, principal):
        return {"version": 1, "notebook": "", "owner_private": "SYNTHETIC_OWNER_CANARY"}

    def runs(self, project):
        return self.records

    def reserve(self, *args):
        self.ledger.append(("reserve", *args))
        return "reservation"

    def settle(self, *args):
        self.ledger.append(("settle", *args))

    def submit(self, principal, request, *, managed=False):
        assert managed
        assert "SYNTHETIC_OWNER_CANARY" not in request.model_dump_json()
        self.last = request
        row = {"run_id": "synthetic-run", "status": "ready"}
        self.records.append(row)
        return row


def test_demo_submits_real_bounded_source(tmp_path):
    store = FakeStore(tmp_path)
    result = author_once(store, "demo", "fixture", request_id="one")
    assert result == {"status": "ready", "run_id": "synthetic-run", "synthetic": True,
                      "code": "source_submitted"}
    assert not store.ledger
    assert "src/Demo.server.luau" in store.last.bundle.files
    assert author_once(store, "demo", "fixture")["code"] == "unresolved_work"


def test_failed_author_attempt_never_retried(tmp_path):
    class Failing(DemoAuthor):
        calls = 0

        def generate(self, context):
            self.calls += 1
            raise RuntimeError("SYNTHETIC_PRIVATE_EXCEPTION")

    store, provider = FakeStore(tmp_path), Failing()
    first = author_once(store, "demo", "fixture", provider, request_id="same")
    second = author_once(store, "demo", "fixture", provider, request_id="same")
    assert first == second and provider.calls == 1
    assert "SYNTHETIC_PRIVATE_EXCEPTION" not in json.dumps(first)


def test_real_provider_reservation_and_invalid_output_cost(tmp_path):
    class Malformed(DemoAuthor):
        synthetic = False
        settings = SimpleNamespace(max_output_tokens=50)

        def count(self, context):
            return 20

        def cost(self, inp, out):
            return inp + out

        def generate(self, context):
            return AuthorResult("not-json", 20, 10)

    store = FakeStore(tmp_path)
    result = author_once(store, "demo", "fixture", Malformed(), request_id="one")
    assert result["status"] == "failed"
    assert store.ledger[0][-2:] == (70, 70)
    assert store.ledger[1] == ("settle", "reservation", 30, 30)


def test_uncertain_provider_charges_reserved_max(tmp_path):
    class Uncertain(DemoAuthor):
        synthetic = False
        settings = SimpleNamespace(max_output_tokens=50)

        def count(self, request):
            return 20

        def cost(self, inp, out):
            return 10

        def generate(self, request):
            raise TimeoutError

    store = FakeStore(tmp_path)
    result = author_once(store, "demo", "fixture", Uncertain(), request_id="one")
    assert result["status"] == "failed"
    assert store.ledger[-1] == ("settle", "reservation")


def test_external_project_cannot_use_native_author(tmp_path):
    store = FakeStore(tmp_path)
    store.project.source_mode = "external"
    with pytest.raises(HarnessError):
        author_once(store, "demo", "fixture")


def test_no_paid_adapter_without_explicit_configuration():
    with pytest.raises(HarnessError):
        BedrockAuthor(AuthorSettings(mode="bedrock", model_id="fixture"), client=object())


def test_strict_context_rejects_owner_memory():
    with pytest.raises(ValidationError):
        AuthorContext(project_id="demo", version=1, charter="Public charter", owner_memory="fixture")


def test_request_schema_no_shell_or_tool_config():
    author = BedrockAuthor(AuthorSettings(mode="bedrock", enable_paid=True, model_id="fixture",
                           input_usd_per_million=1.0, output_usd_per_million=2.0), client=object())
    request = author.request(AuthorContext(project_id="demo", version=1, charter="Public charter"))
    assert set(request) == {"system", "messages"}
    assert "toolConfig" not in request
    assert author.cost(10, 20) == 50
    with pytest.raises(HarnessError):
        author.request({"owner_memory": "fixture"})


def test_provider_count_and_generate_exact_usage():
    class Client:
        def count_tokens(self, **kwargs):
            assert kwargs["modelId"] == "backing-fixture"
            return {"inputTokens": 12}

        def converse(self, **kwargs):
            assert kwargs["inferenceConfig"]["maxTokens"] == 4096
            return {"usage": {"inputTokens": 12, "outputTokens": 6},
                    "output": {"message": {"content": [
                        {"text": "fixture"}, {"reasoningContent": {"text": "NOT_FOR_OUTPUT"}}]}}}

    settings = AuthorSettings(mode="bedrock", enable_paid=True, model_id="fixture", count_model_id="backing-fixture",
                              input_usd_per_million=1.0, output_usd_per_million=1.0)
    provider = BedrockAuthor(settings, Client())
    context = AuthorContext(project_id="demo", version=1, charter="Create")
    request = provider.request(context)
    assert provider.count(request) == 12
    response = provider.generate(request)
    assert response.text == "fixture"
    assert (response.input_tokens, response.output_tokens) == (12, 6)


@pytest.mark.parametrize("filename", ["../private.lua", "/private.lua", "src/../../a.lua", "a.py", "a\\b.lua"])
def test_bundle_rejects_unsafe_paths(filename):
    with pytest.raises(ValidationError):
        SourceBundle(project={}, files={filename: "fixture"}, summary="Fixture")


def test_policy_requires_test_before_release():
    with pytest.raises(ValidationError):
        ProjectPolicy(project_id="demo", charter="Create", allow_remote=True,
                      stages=["build", "inspect", "release"])
