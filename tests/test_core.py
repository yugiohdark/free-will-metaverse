import json
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.stub import Stubber, ANY
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from elsewhere.api import create_app
from elsewhere.config import Settings
from elsewhere.engine import Engine
from elsewhere.models import Decision
from elsewhere.provider import BedrockProvider
from elsewhere.store import Denied, Store


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, db_path=tmp_path / "world.sqlite3")


def decision(*actions, memory="project notes"):
    return Decision(summary="Public caption", memory=memory, actions=list(actions))


def put(id="stone"):
    return {"type": "put", "id": id, "position": [0, 2, 0], "size": [2, 4, 2], "color": [45, 80, 160]}


def test_demo_is_persistent_and_zero_cost(settings):
    store = Store(settings)
    result = Engine(store).tick()
    assert result["mode"] == "demo" and result["actions_applied"] == 3
    restored = Store(settings)
    assert len(restored.snapshot("elsewhere")["parts"]) == 3
    assert restored.next_agent()["memory"] == "Offline demonstration only"
    assert restored.status()["budget"]["tokens_used"] == 0


def test_fail_closed_bedrock_config(settings):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, mode="bedrock", enable_paid=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, mode="bedrock", enable_paid=True, model_id="test")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, admin_token="too-short")


@pytest.mark.parametrize(
    "action",
    [
        {"type": "exec", "code": "print('bad')"},
        put() | {"position": [float("nan"), 0, 0]},
        put() | {"position": [513, 0, 0]},
        put() | {"size": [0, 2, 3]},
        put() | {"color": [256, 0, 0]},
        put() | {"id": "../../secret"},
        put() | {"url": "https://example.com"},
    ],
)
def test_reject_untrusted_actions(action):
    with pytest.raises(ValidationError):
        decision(action)


def test_ownership_and_atomic_rollback(settings):
    store = Store(settings)
    store.apply(
        "keeper", decision(put("owned"), {"type": "spawn_agent", "id": "visitor", "mission": "Garden"})
    )
    with pytest.raises(Denied, match="another resident"):
        store.apply("visitor", decision(put("new"), {"type": "remove", "id": "owned"}))
    assert [p["id"] for p in store.snapshot("elsewhere")["parts"]] == ["owned"]


def test_population_and_part_caps(settings):
    settings.max_agents = 1
    settings.max_parts_per_world = 1
    store = Store(settings)
    with pytest.raises(Denied, match="Agent limit"):
        store.apply("keeper", decision({"type": "spawn_agent", "id": "extra", "mission": "hello"}))
    with pytest.raises(Denied, match="object limit"):
        store.apply("keeper", decision(put("a"), put("b")))
    assert store.snapshot("elsewhere")["parts"] == []


def test_world_creation_visits_and_separate_memory(settings):
    store = Store(settings)
    store.apply("keeper", decision({"type": "spawn_agent", "id": "gardener", "mission": "Build gardens"}))
    store.apply(
        "gardener",
        decision({"type": "found_world", "id": "garden", "name": "Garden"}, memory="private notebook"),
    )
    store.apply("gardener", decision(put("tree"), memory="private notebook"))
    store.apply("keeper", decision({"type": "visit", "world_id": "garden"}))
    with store.connect() as db:
        agent = dict(db.execute("SELECT * FROM agents WHERE id='keeper'").fetchone())
    observation = store.observation(agent)
    assert observation["visited_world"]["parts"][0]["id"] == "tree"
    assert "private notebook" not in json.dumps(observation)
    assert "private notebook" not in json.dumps(store.status())
    assert store.snapshot("elsewhere")["parts"] == []


def test_found_world_must_be_alone(settings):
    store = Store(settings)
    with pytest.raises(Denied, match="only action"):
        store.apply("keeper", decision({"type": "found_world", "id": "garden", "name": "Garden"}, put()))
    assert len(store.status()["worlds"]) == 1


def test_credit_idempotency_and_validation(settings):
    store = Store(settings)
    assert store.credit("receipt-1", 1.25, "settled")
    assert not store.credit("receipt-1", 1.25, "settled")
    with pytest.raises(Denied):
        store.credit("receipt-1", 1.3, "settled")
    with pytest.raises(ValidationError):
        store.credit("receipt-2", float("inf"))
    assert store.status()["budget"]["prepaid_available_usd"] == 1.25


def test_reservations_enforce_all_caps(settings):
    store = Store(settings)
    with pytest.raises(Denied, match="funding"):
        store.reserve(100, 100)
    store.credit("funds", 5)
    rid = store.reserve(8000, 800000)
    with pytest.raises(Denied, match="token cap"):
        store.reserve(2001, 0)
    with pytest.raises(Denied, match="dollar cap"):
        store.reserve(1, 200001)
    store.settle(rid, 1000, 100000)
    budget = store.status()["budget"]
    assert budget["tokens_used"] == 1000 and budget["tokens_reserved"] == 0
    assert budget["usd_used"] == 0.1
    assert budget["prepaid_available_usd"] == 4.9
    with pytest.raises(Denied):
        store.settle(rid)


def test_parallel_reservations_are_atomic(settings):
    settings.daily_tokens = 100
    store = Store(settings)
    store.credit("funds", 1)

    def reserve(_):
        try:
            return store.reserve(60, 1)
        except Denied:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reserve, range(8)))
    assert sum(result is not None for result in results) == 1


def test_uncertain_usage_is_not_refunded(settings):
    store = Store(settings)
    store.credit("funds", 1)
    rid = store.reserve(500, 300)
    store.settle(rid)
    assert store.status()["budget"]["tokens_used"] == 500
    assert store.status()["budget"]["usd_used"] == 0.0003


def test_stale_reservations_stay_reserved_and_prepaid_capped(settings):
    store = Store(settings)
    store.credit("funds", 0.1)
    rid = store.reserve(100, 100000)
    with store.transaction() as db:
        db.execute("UPDATE reservations SET day='2000-01-01' WHERE id=?", (rid,))
    assert store.status()["budget"]["tokens_reserved"] == 0
    with pytest.raises(Denied, match="funding"):
        store.reserve(1, 1)


def test_overrun_pauses(settings):
    store = Store(settings)
    store.credit("funds", 1)
    rid = store.reserve(50, 50)
    store.settle(rid, 51, 51)
    assert store.status()["paused"]


def test_pause_and_tick_lease(settings):
    store = Store(settings)
    lease = store.lease()
    with pytest.raises(Denied, match="progress"):
        Engine(store).tick()
    store.release(lease)
    store.pause()
    with pytest.raises(Denied, match="paused"):
        Engine(store).tick()
    store.pause(False)
    assert Engine(store).tick()["actions_applied"] == 3


def test_public_no_memory_and_admin_disabled(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").json() == {"ok": True}
        assert client.post("/v1/admin/tick").status_code == 503
        assert "memory" not in client.get("/v1/status").text
        assert client.get("/v1/worlds/elsewhere/snapshot").status_code == 200


def test_api_permissions_and_body_limits(settings):
    settings.admin_token = __import__("pydantic").SecretStr("a" * 40)
    settings.view_token = __import__("pydantic").SecretStr("v" * 40)
    admin = {"Authorization": "Bearer " + "a" * 40}
    view = {"Authorization": "Bearer " + "v" * 40}
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/status").status_code == 401
        assert client.get("/v1/status", headers=view).status_code == 200
        assert client.post("/v1/admin/tick", headers=view).status_code == 401
        assert client.post("/v1/admin/tick", headers=admin).status_code == 200
        assert client.post(
            "/v1/admin/credit", headers=admin, json={"receipt_id": "test", "amount_usd": 1}
        ).json() == {"added": True}
        assert client.post("/v1/admin/credit", headers=admin, content="x" * 9000).status_code == 413
        assert client.post("/v1/admin/pause", headers=admin).status_code == 200
        assert client.post("/v1/admin/tick", headers=admin).status_code == 409
        assert client.post("/v1/admin/resume", headers=admin).status_code == 200


def paid_settings(settings):
    return Settings(
        _env_file=None,
        db_path=settings.db_path,
        mode="bedrock",
        enable_paid=True,
        model_id="anthropic.claude-3-haiku-20240307-v1:0",
        input_usd_per_million=1,
        output_usd_per_million=5,
        daily_tokens=10000,
    )


def stubbed_provider(config):
    client = boto3.client(
        "bedrock-runtime",
        region_name="us-west-2",
        aws_access_key_id="offline-fixture",
        aws_secret_access_key="offline-fixture",
    )
    return BedrockProvider(config, client), Stubber(client)


def test_real_sdk_request_shapes_offline(settings):
    config = paid_settings(settings)
    store = Store(config)
    store.credit("funds", 1)
    provider, stubber = stubbed_provider(config)
    response = {
        "output": {
            "message": {"role": "assistant", "content": [{"text": decision(put()).model_dump_json()}]}
        },
        "stopReason": "end_turn",
        "usage": {"inputTokens": 100, "outputTokens": 80, "totalTokens": 180},
        "metrics": {"latencyMs": 1},
    }
    stubber.add_response("count_tokens", {"inputTokens": 100}, {"modelId": config.model_id, "input": ANY})
    stubber.add_response(
        "converse",
        response,
        {"modelId": config.model_id, "system": ANY, "messages": ANY, "inferenceConfig": {"maxTokens": 1600}},
    )
    with stubber:
        result = Engine(store, provider).tick()
        stubber.assert_no_pending_responses()
    assert result["actions_applied"] == 1
    assert store.status()["budget"]["tokens_used"] == 180
    assert store.status()["budget"]["usd_used"] == 0.0005


def test_provider_failure_conservatively_charged_and_redacted(settings):
    config = paid_settings(settings)
    store = Store(config)
    store.credit("funds", 1)
    provider, stubber = stubbed_provider(config)
    stubber.add_response("count_tokens", {"inputTokens": 100})
    stubber.add_client_error("converse", "InternalServerException", "SECRET-DO-NOT-BROADCAST")
    with stubber, pytest.raises(Denied, match="Provider operation failed"):
        Engine(store, provider).tick()
    status = store.status()
    assert status["budget"]["tokens_used"] == 1700
    assert "SECRET" not in json.dumps(status)
    assert store.snapshot("elsewhere")["parts"] == []


def test_count_failure_has_no_charge(settings):
    config = paid_settings(settings)
    store = Store(config)
    provider, stubber = stubbed_provider(config)
    stubber.add_client_error("count_tokens", "ValidationException", "Unsupported model")
    with stubber, pytest.raises(Denied):
        Engine(store, provider).tick()
    assert store.status()["budget"]["tokens_used"] == 0


def test_private_summary_not_broadcast(settings):
    store = Store(settings)
    store.apply("keeper", Decision(summary="private thinking", memory="private memory", actions=[put()]))
    status = json.dumps(store.status())
    assert "private thinking" not in status and "private memory" not in status
