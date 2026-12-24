import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from elsewhere.api import create_app
from elsewhere.config import Settings
from elsewhere.engine import Engine
from elsewhere.models import Decision, PublicIdentity, ResidentRegistration, Submission
from elsewhere.store import Denied

TOKEN = "external-fixture-token-" + "x" * 32
OTHER_TOKEN = "external-fixture-token-" + "y" * 32
ADMIN_TOKEN = "a" * 40
VIEW_TOKEN = "v" * 40
PRIVATE_SUMMARY = "PRIVATE NOT FOR BROADCAST"
PRIVATE_MEMORY = "visitor private notebook"


@pytest.fixture
def setup(tmp_path):
    config = Settings(
        _env_file=None,
        db_path=tmp_path / "world.sqlite3",
        mode="demo",
        enable_paid=False,
        admin_token=ADMIN_TOKEN,
        view_token=VIEW_TOKEN,
        external_turns_per_day=100,
    )
    app = create_app(config)
    store = app.state.store
    store.register_external(ResidentRegistration(id="visitor", mission="Make gardens"), TOKEN)
    with TestClient(app) as client:
        yield config, store, client


def headers(token=TOKEN):
    return {"Authorization": "Bearer " + token}


def envelope(revision=0, request_id="request-1", actions=None, *, world_id="elsewhere", version=0):
    return {
        "request_id": request_id,
        "expected_world_id": world_id,
        "expected_revision": revision,
        "expected_agent_version": version,
        "decision": {
            "summary": PRIVATE_SUMMARY,
            "memory": PRIVATE_MEMORY,
            "actions": actions or [],
        },
    }


def put(part_id):
    return {
        "type": "put",
        "id": part_id,
        "position": [0, 1, 0],
        "size": [2, 2, 2],
        "color": [10, 20, 30],
    }


def stage(client, body, token=TOKEN):
    response = client.post("/v1/agent/decisions", headers=headers(token), json=body)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt == {
        "proposal_id": receipt["proposal_id"],
        "status": "pending",
        "publication": "operator_review_required",
        "compute_accounting": "external_unmetered",
    }
    return receipt


def review(store, receipt, body):
    reviewed = store.review_proposal(receipt["proposal_id"])
    assert reviewed["proposal_id"] == receipt["proposal_id"]
    assert reviewed["kind"] == "decision"
    assert reviewed["agent_id"] == "visitor"
    assert reviewed["candidate"] == Submission.model_validate(body).model_dump(mode="json")
    return reviewed


def approve(store, receipt, body):
    reviewed = review(store, receipt, body)
    result = store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    assert result["status"] == "approved"
    assert result["agent_id"] == "visitor"
    assert result["actions_applied"] == len(body["decision"]["actions"])
    return result


def private_observation(client, token=TOKEN):
    response = client.get("/v1/agent/observation", headers=headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def test_auth_separation_and_private_observation(setup):
    _, store, client = setup
    baseline = store.status()
    for token in ("", ADMIN_TOKEN, VIEW_TOKEN, OTHER_TOKEN):
        assert client.get("/v1/agent/observation", headers=headers(token)).status_code == 401
        assert client.post("/v1/agent/decisions", headers=headers(token), json=envelope()).status_code == 401
    payload = private_observation(client)
    assert payload["protocol"] == "elsewhere-agent-v2"
    assert payload["publication"] == "operator_review_required"
    assert payload["observation"]["privacy_contract"] == "isolated-world-v2"
    assert payload["observation"]["self"]["id"] == "visitor"
    assert payload["observation"]["self"]["version"] == 0
    assert payload["observation"]["world"] == store.snapshot("elsewhere")
    assert payload["compute_accounting"] == "external_unmetered"
    assert payload["external_turns_used"] == 0
    assert set(payload["submission_schema"]["required"]) == {
        "request_id",
        "expected_world_id",
        "expected_revision",
        "expected_agent_version",
        "decision",
    }
    assert "token_digest" not in json.dumps(payload) and TOKEN not in json.dumps(payload)
    for token in (TOKEN, VIEW_TOKEN):
        assert (
            client.post(
                "/v1/admin/credit", headers=headers(token), json={"receipt_id": "attack", "amount_usd": 100}
            ).status_code
            == 401
        )
        for path in ("tick", "pause", "resume"):
            assert client.post(f"/v1/admin/{path}", headers=headers(token)).status_code == 401
    for path in ("/v1/status", "/v1/worlds/elsewhere/snapshot"):
        for token in (TOKEN, ADMIN_TOKEN, ""):
            assert client.get(path, headers=headers(token)).status_code == 401
        assert client.get(path, headers=headers(VIEW_TOKEN)).status_code == 200
    assert store.status() == baseline


@pytest.mark.parametrize(
    "field", ["expected_world_id", "expected_agent_version", "expected_revision", "request_id"]
)
def test_submission_requires_v2_context(setup, field):
    _, store, client = setup
    body = envelope()
    del body[field]
    response = client.post("/v1/agent/decisions", headers=headers(), json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request"}
    assert store.list_proposals() == []
    assert store.snapshot("elsewhere")["revision"] == 0
    assert store.status()["external"]["turns_used"] == 0


def test_idempotency_quota_and_stale_world(setup):
    config, store, client = setup
    config.external_turns_per_day = 1
    baseline = store.status()
    body = envelope()
    first = stage(client, body)
    assert client.post("/v1/agent/decisions", headers=headers(), json=body).json() == first
    assert store.snapshot("elsewhere")["revision"] == 0
    assert store.status() == baseline
    assert private_observation(client)["external_turns_used"] == 1
    second = client.post("/v1/agent/decisions", headers=headers(), json=envelope(0, "request-2"))
    assert second.status_code == 409
    assert "proposal cap" in second.json()["detail"]
    modified = envelope()
    modified["decision"]["memory"] = "different"
    changed = client.post("/v1/agent/decisions", headers=headers(), json=modified)
    assert changed.status_code == 409
    assert "different contents" in changed.json()["detail"]
    assert len(store.list_proposals()) == 1

    approve(store, first, body)
    assert store.snapshot("elsewhere")["revision"] == 1
    status = store.status()
    assert status["external"]["turns_used"] == 1
    assert status["budget"]["tokens_used"] == 0  # External inference is explicitly unmetered.
    assert PRIVATE_MEMORY not in json.dumps(status)
    assert PRIVATE_SUMMARY not in json.dumps(status)
    replay = client.post("/v1/agent/decisions", headers=headers(), json=body)
    assert replay.status_code == 200
    assert replay.json() == first | {"status": "approved"}
    assert store.status() == status
    assert private_observation(client)["external_turns_used"] == 1
    second = client.post("/v1/agent/decisions", headers=headers(), json=envelope(1, "request-2", version=1))
    assert second.status_code == 409
    assert "proposal cap" in second.json()["detail"]
    assert client.post("/v1/agent/decisions", headers=headers(), json=modified).status_code == 409
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 1
        assert db.execute("SELECT payload FROM proposals").fetchone()[0] is None


def test_rejected_proposals_still_consume_quota_and_protect_replay(setup):
    config, store, client = setup
    config.external_turns_per_day = 1
    baseline = store.status()
    body = envelope()
    receipt = stage(client, body)
    store.reject_proposal(receipt["proposal_id"])
    replay = client.post("/v1/agent/decisions", headers=headers(), json=body)
    assert replay.status_code == 200
    assert replay.json() == receipt | {"status": "rejected"}
    response = client.post("/v1/agent/decisions", headers=headers(), json=envelope(request_id="new"))
    assert response.status_code == 409
    assert "proposal cap" in response.json()["detail"]
    assert private_observation(client)["external_turns_used"] == 1
    assert store.status() == baseline
    assert store.status()["external"]["turns_used"] == 0
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1
        assert db.execute("SELECT payload FROM proposals").fetchone()[0] is None
        assert db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 0


def test_stale_revision_refused(setup):
    _, store, client = setup
    Engine(store).tick()
    baseline = store.snapshot("elsewhere")
    assert baseline["revision"] == 1
    response = client.post("/v1/agent/decisions", headers=headers(), json=envelope())
    assert response.status_code == 409
    assert "Stale context" in response.json()["detail"]
    assert store.snapshot("elsewhere") == baseline
    assert store.status()["external"]["turns_used"] == 0
    assert private_observation(client)["external_turns_used"] == 0
    assert store.list_proposals() == []


def test_stale_revision_rechecked_at_approval(setup):
    _, store, client = setup
    body = envelope(actions=[put("unapproved-part")])
    receipt = stage(client, body)
    reviewed = review(store, receipt, body)
    Engine(store).tick()
    baseline = store.status()
    snapshot = store.snapshot("elsewhere")
    with pytest.raises(Denied, match="Stale context"):
        store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    assert store.status() == baseline
    assert store.snapshot("elsewhere") == snapshot
    assert len(snapshot["parts"]) == 3
    assert store.status()["external"]["turns_used"] == 0
    assert private_observation(client)["external_turns_used"] == 1


def test_stale_agent_version_refused_at_staging_and_approval(setup):
    _, store, client = setup
    body = envelope()
    receipt = stage(client, body)
    reviewed = review(store, receipt, body)
    profile = store.stage_profile("visitor", PublicIdentity(display_name="Public gardener"))
    profile_review = store.review_proposal(profile["proposal_id"])
    store.approve_proposal(profile["proposal_id"], profile_review["digest"])
    observation = private_observation(client)["observation"]
    assert observation["world"]["revision"] == 0
    assert observation["self"]["version"] == 1
    baseline = store.status()
    with pytest.raises(Denied, match="Stale context"):
        store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    response = client.post(
        "/v1/agent/decisions", headers=headers(), json=envelope(request_id="stale-version")
    )
    assert response.status_code == 409
    assert "Stale context" in response.json()["detail"]
    assert store.status() == baseline
    fresh = envelope(request_id="fresh-version", version=1)
    approve(store, stage(client, fresh), fresh)
    assert store.status()["external"]["turns_used"] == 1


@pytest.mark.parametrize(
    "action", [{"type": "remove", "id": "lighthouse"}, put("lighthouse")], ids=["remove", "overwrite"]
)
def test_external_cannot_change_others_objects(setup, action):
    _, store, client = setup
    Engine(store).tick()
    snapshot = store.snapshot("elsewhere")
    assert len(snapshot["parts"]) == 3
    lighthouse = next(part for part in snapshot["parts"] if part["id"] == "lighthouse")
    assert lighthouse["owner"] == "keeper"
    baseline = store.status()
    # The first action also verifies transactional rollback when the second violates ownership.
    body = envelope(1, actions=[put("visitor-garden"), action])
    receipt = stage(client, body)
    assert store.snapshot("elsewhere") == snapshot
    assert store.status() == baseline
    reviewed = review(store, receipt, body)
    with pytest.raises(Denied, match="Cannot modify another resident's objects"):
        store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    assert store.snapshot("elsewhere") == snapshot
    assert len(store.snapshot("elsewhere")["parts"]) == 3
    assert store.status() == baseline
    assert store.status()["external"]["turns_used"] == 0
    assert private_observation(client)["external_turns_used"] == 1
    assert private_observation(client)["observation"]["self"]["memory"] == ""


def test_external_spawn_does_not_activate_paid_native_agent(setup):
    _, store, client = setup
    body = envelope(actions=[{"type": "spawn_agent", "id": "child", "mission": "Explore"}])
    baseline = store.status()
    receipt = stage(client, body)
    assert store.status() == baseline
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM agents WHERE id='child'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM external_agents WHERE agent_id='child'").fetchone()[0] == 0
    approve(store, receipt, body)
    assert store.next_agent()["id"] == "keeper"
    assert len(store.status()["agents"]) == 3
    assert store.status()["external"]["residents"] == 2
    assert store.status()["external"]["turns_used"] == 1
    with store.connect() as db:
        assert (
            db.execute("SELECT token_digest FROM external_agents WHERE agent_id='child'").fetchone()[0]
            is None
        )
    assert client.get("/v1/agent/observation", headers=headers(OTHER_TOKEN)).status_code == 401
    store.issue_external("child", OTHER_TOKEN)
    result = private_observation(client, OTHER_TOKEN)
    assert result["observation"]["self"]["id"] == "child"
    assert result["observation"]["self"]["memory"] == ""
    assert PRIVATE_MEMORY not in json.dumps(result)
    assert PRIVATE_SUMMARY not in json.dumps(result)
    assert store.next_agent()["id"] == "keeper"


def test_found_world_and_replay_after_rehoming(setup):
    _, store, client = setup
    body = envelope(actions=[{"type": "found_world", "id": "orchard", "name": "Orchard"}])
    baseline = store.status()
    first = stage(client, body)
    assert store.status() == baseline
    assert private_observation(client)["observation"]["self"]["world_id"] == "elsewhere"
    assert client.post("/v1/agent/decisions", headers=headers(), json=body).json() == first
    result = approve(store, first, body)
    assert result["world_id"] == "orchard"
    assert store.snapshot("orchard")["revision"] == 1
    assert store.snapshot("elsewhere")["revision"] == 0
    observation = private_observation(client)["observation"]
    assert observation["self"]["world_id"] == observation["world"]["world_id"] == "orchard"
    assert observation["self"]["version"] == 1
    approved_status = store.status()
    replay = client.post("/v1/agent/decisions", headers=headers(), json=body)
    assert replay.status_code == 200
    assert replay.json() == first | {"status": "approved"}
    assert store.status() == approved_status
    assert store.status()["external"]["turns_used"] == 1
    assert len(store.status()["worlds"]) == 2
    assert len(store.list_proposals()) == 1


def test_rehome_equal_revisions_rejected_by_world_id(setup):
    _, store, client = setup
    Engine(store).tick()
    old_body = envelope(1, request_id="old-world", actions=[put("old-world-part")])
    old_receipt = stage(client, old_body)
    old_review = review(store, old_receipt, old_body)
    founding = envelope(1, "found-orchard", [{"type": "found_world", "id": "orchard", "name": "Orchard"}])
    approve(store, stage(client, founding), founding)
    assert store.snapshot("elsewhere")["revision"] == store.snapshot("orchard")["revision"] == 1
    baseline = store.status()
    # Use the CURRENT version and equal revisions: only world identity is stale.
    wrong_world = envelope(1, "wrong-world", [put("wrong-world-part")], version=1)
    response = client.post("/v1/agent/decisions", headers=headers(), json=wrong_world)
    assert response.status_code == 409
    assert "Stale world identity" in response.json()["detail"]
    with pytest.raises(Denied, match="Stale world identity"):
        store.approve_proposal(old_receipt["proposal_id"], old_review["digest"])
    assert store.status() == baseline
    assert len(store.snapshot("elsewhere")["parts"]) == 3
    assert store.snapshot("orchard")["parts"] == []
    assert store.status()["external"]["turns_used"] == 1
    assert private_observation(client)["external_turns_used"] == 2
    fresh = envelope(1, "right-world", [put("orchard-part")], world_id="orchard", version=1)
    approve(store, stage(client, fresh), fresh)
    assert store.snapshot("orchard")["revision"] == 2
    assert len(store.snapshot("orchard")["parts"]) == 1
    assert store.snapshot("orchard")["parts"][0]["owner"] == "visitor"
    assert len(store.snapshot("elsewhere")["parts"]) == 3
    assert store.status()["external"]["turns_used"] == 2


@pytest.mark.parametrize(
    "actions, markers",
    [
        (
            [
                put("private-candidate-part"),
                {"type": "spawn_agent", "id": "private-child", "mission": "Unpublished child mission"},
            ],
            ["private-candidate-part", "private-child", "Unpublished child mission"],
        ),
        (
            [{"type": "found_world", "id": "private-world", "name": "Unpublished world name"}],
            ["private-world", "Unpublished world name"],
        ),
    ],
    ids=["geometry-and-child", "world"],
)
def test_private_candidates_absent_from_public_and_native_views_until_approval(setup, actions, markers):
    _, store, client = setup
    baseline = store.status()
    snapshot = store.snapshot("elsewhere")
    native = store.observation({"id": "keeper"})
    body = envelope(actions=actions)
    receipt = stage(client, body)
    reviewed = review(store, receipt, body)
    wrong_digest = ("0" if reviewed["digest"][0] != "0" else "1") + reviewed["digest"][1:]
    with pytest.raises(Denied, match="exact digest"):
        store.approve_proposal(receipt["proposal_id"], wrong_digest)
    status_response = client.get("/v1/status", headers=headers(VIEW_TOKEN))
    snapshot_response = client.get("/v1/worlds/elsewhere/snapshot", headers=headers(VIEW_TOKEN))
    assert status_response.status_code == snapshot_response.status_code == 200
    assert status_response.json() == store.status() == baseline
    assert snapshot_response.json() == store.snapshot("elsewhere") == snapshot
    assert store.observation({"id": "keeper"}) == native
    for surface in (
        status_response.json(),
        snapshot_response.json(),
        store.observation({"id": "keeper"}),
        private_observation(client),
        receipt,
        store.list_proposals(),
    ):
        for marker in [PRIVATE_SUMMARY, PRIVATE_MEMORY, *markers]:
            assert marker not in json.dumps(surface)
    assert store.status()["external"]["turns_used"] == 0
    assert private_observation(client)["external_turns_used"] == 1
    # The exact private review is the only place the candidate is available before release.
    for marker in [PRIVATE_SUMMARY, PRIVATE_MEMORY, *markers]:
        assert marker in json.dumps(reviewed["candidate"])
    result = store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    assert result["status"] == "approved"
    assert result["actions_applied"] == len(actions)
    assert store.status()["external"]["turns_used"] == 1
    assert private_observation(client)["observation"]["self"]["memory"] == PRIVATE_MEMORY
    for marker in markers:
        assert marker in json.dumps(store.observation({"id": "keeper"}))
    assert PRIVATE_MEMORY not in json.dumps(store.observation({"id": "keeper"}))
    assert PRIVATE_SUMMARY not in json.dumps(store.status())


def test_revoke_rotate_and_pause(setup):
    _, store, client = setup
    body = envelope()
    receipt = stage(client, body)
    reviewed = review(store, receipt, body)
    store.pause()
    assert private_observation(client)["paused"]
    assert (
        client.post("/v1/agent/decisions", headers=headers(), json=envelope(request_id="paused")).status_code
        == 409
    )
    with pytest.raises(Denied, match="paused"):
        store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    assert store.snapshot("elsewhere")["revision"] == 0
    assert store.status()["external"]["turns_used"] == 0
    store.pause(False)
    approve(store, receipt, body)
    assert store.snapshot("elsewhere")["revision"] == 1
    pending = envelope(1, "before-rotation", version=1)
    pending_receipt = stage(client, pending)
    pending_review = review(store, pending_receipt, pending)
    store.issue_external("visitor", OTHER_TOKEN)
    assert client.get("/v1/agent/observation", headers=headers()).status_code == 401
    assert client.post("/v1/agent/decisions", headers=headers(), json=pending).status_code == 401
    assert private_observation(client, OTHER_TOKEN)["observation"]["self"]["id"] == "visitor"
    with pytest.raises(Denied, match="pending reviewed proposal"):
        store.approve_proposal(pending_receipt["proposal_id"], pending_review["digest"])
    new_body = envelope(1, "after-rotation", version=1)
    approve(store, stage(client, new_body, OTHER_TOKEN), new_body)
    assert store.snapshot("elsewhere")["revision"] == 2
    revoked_body = envelope(2, "before-revocation", version=2)
    revoked_receipt = stage(client, revoked_body, OTHER_TOKEN)
    revoked_review = review(store, revoked_receipt, revoked_body)
    store.issue_external("visitor", None)
    assert client.get("/v1/agent/observation", headers=headers(OTHER_TOKEN)).status_code == 401
    assert (
        client.post("/v1/agent/decisions", headers=headers(OTHER_TOKEN), json=revoked_body).status_code == 401
    )
    with pytest.raises(Denied, match="pending reviewed proposal"):
        store.approve_proposal(revoked_receipt["proposal_id"], revoked_review["digest"])
    assert store.snapshot("elsewhere")["revision"] == 2
    assert store.status()["external"]["turns_used"] == 2
    with store.connect() as db:
        revoked = db.execute("SELECT status,payload FROM proposals WHERE status='revoked'").fetchall()
        assert len(revoked) == 2
        assert all(row["payload"] is None for row in revoked)


@pytest.mark.parametrize("replacement", [None, OTHER_TOKEN], ids=["revoke", "rotate"])
def test_revocation_rechecked_inside_submission_transaction(setup, replacement):
    _, store, _ = setup
    agent = store.authenticate_external(TOKEN)
    store.issue_external("visitor", replacement)
    submission = Submission.model_validate(envelope())
    baseline = store.status()
    with pytest.raises(Denied, match="revoked"):
        store.stage_submission(agent, submission)
    with pytest.raises(Denied, match="revoked"):
        store.external_observation(agent)
    with pytest.raises(Denied, match="revoked"):
        store.apply(
            "visitor", submission.decision, submission=submission, credential_digest=agent["token_digest"]
        )
    assert store.status() == baseline
    assert store.list_proposals() == []
    assert store.snapshot("elsewhere")["revision"] == 0


def test_tokens_not_stored_plaintext_and_no_native_apply_bypass(setup):
    _, store, client = setup
    with store.connect() as db:
        row = db.execute("SELECT token_digest FROM external_agents WHERE agent_id='visitor'").fetchone()
    assert row[0] == hashlib.sha256(TOKEN.encode()).hexdigest()
    assert row[0] != TOKEN
    with pytest.raises(Denied, match="authenticated submission"):
        store.apply("visitor", Decision(summary="Try direct", actions=[]))
    body = envelope(actions=[put("review-required")])
    submission = Submission.model_validate(body)
    baseline = store.status()

    # Neither valid credentials, a staged candidate, nor a review grants direct apply authority.
    def assert_direct_apply_denied():
        with pytest.raises(Denied, match="operator review"):
            store.apply("visitor", submission.decision, submission=submission, credential_digest=row[0])
        assert store.status() == baseline
        assert store.snapshot("elsewhere") == {"world_id": "elsewhere", "revision": 0, "parts": []}

    assert_direct_apply_denied()
    receipt = stage(client, body)
    assert_direct_apply_denied()
    review(store, receipt, body)
    assert_direct_apply_denied()
    approve(store, receipt, body)
    assert store.snapshot("elsewhere")["revision"] == 1
    assert len(store.snapshot("elsewhere")["parts"]) == 1
    assert store.snapshot("elsewhere")["parts"][0]["owner"] == "visitor"
    assert store.status()["external"]["turns_used"] == 1


def test_native_tick_fencing(setup):
    _, store, _ = setup
    baseline = store.status()
    snapshot = store.snapshot("elsewhere")
    native = store.observation({"id": "keeper"})
    lease = store.lease()
    with store.transaction() as db:
        db.execute("UPDATE leases SET expires=0")
    decision = Decision.model_validate({"summary": "stale", "actions": [put("stale-native-part")]})
    with pytest.raises(Denied, match="expired"):
        store.apply("keeper", decision, lease_owner=lease)
    replacement = store.lease()
    assert replacement != lease
    with pytest.raises(Denied, match="expired"):
        store.apply("keeper", decision, lease_owner=lease)
    store.release(lease)
    with store.connect() as db:
        assert db.execute("SELECT owner FROM leases WHERE name='tick'").fetchone()[0] == replacement
    assert store.status() == baseline
    assert store.snapshot("elsewhere") == snapshot
    assert store.observation({"id": "keeper"}) == native
    store.apply("keeper", decision, lease_owner=replacement, expected_context=("elsewhere", 0, 0))
    assert store.snapshot("elsewhere")["revision"] == 1
    assert len(store.snapshot("elsewhere")["parts"]) == 1
    assert store.snapshot("elsewhere")["parts"][0]["owner"] == "keeper"
    store.release(replacement)


def test_admin_and_view_must_differ():
    with pytest.raises(ValueError, match="Admin and view tokens must be different"):
        Settings(_env_file=None, mode="demo", admin_token="x" * 40, view_token="x" * 40)
