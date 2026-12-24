"""Privacy contract regression tests. All secrets below are synthetic canaries."""

from contextlib import contextmanager
import json
import sqlite3
import stat

import pytest
from pydantic import ValidationError

from elsewhere.config import Settings
from elsewhere.engine import Engine
from elsewhere.models import Decision, PublicIdentity, ResidentRegistration, Submission
from elsewhere.privacy import screen_public
from elsewhere.provider import BedrockProvider, Result
from elsewhere.store import Store, Denied


@pytest.fixture
def store(tmp_path):
    return Store(Settings(_env_file=None, db_path=tmp_path / "private-data" / "world.sqlite3"))


def profile():
    return PublicIdentity(
        display_name="Harbor Archivist",
        traits=["curious", "patient"],
        interests=["tidal gardens"],
        commitments=["Respect other residents' creations"],
    )


def approve(store, receipt):
    review = store.review_proposal(receipt["proposal_id"])
    return store.approve_proposal(receipt["proposal_id"], review["digest"])


def native_observation(store):
    return store.observation({"id": "keeper"})


def test_profile_only_enters_context_after_exact_review(store):
    receipt = store.stage_profile("keeper", profile())
    before = native_observation(store)
    assert "Harbor Archivist" not in json.dumps(before)
    assert "Harbor Archivist" not in json.dumps(store.status())
    assert "Harbor Archivist" not in json.dumps(store.list_proposals())
    with pytest.raises(Denied):
        store.approve_proposal(receipt["proposal_id"], "0" * 64)
    approve(store, receipt)
    after = native_observation(store)
    assert after["self"]["public_identity"]["display_name"] == "Harbor Archivist"
    assert after["self"]["version"] == before["self"]["version"] + 1
    with pytest.raises(Denied):
        approve(store, receipt)


def test_profile_schema_rejects_private_memory_and_bulk_history():
    for field in ("owner_memory", "chat_history", "filesystem", "credentials", "tools"):
        with pytest.raises(ValidationError):
            PublicIdentity.model_validate(profile().model_dump() | {field: "PRIVATE CANARY"})
    with pytest.raises(ValidationError):
        PublicIdentity(display_name="x", traits=["x"] * 9)


def test_revoke_profile_clears_notebook_and_invalidates_context(store):
    approve(store, store.stage_profile("keeper", profile()))
    store.apply("keeper", Decision(summary="world note", memory="Old identity-derived notebook", actions=[]))
    old = native_observation(store)
    result = store.revoke_profile("keeper")
    fresh = native_observation(store)
    assert result["world_notebook_cleared"]
    assert "public_identity" not in fresh["self"]
    assert fresh["self"]["memory"] == ""
    with pytest.raises(Denied, match="Stale"):
        store.apply(
            "keeper",
            Decision(summary="old result", actions=[]),
            expected_context=(old["world"]["world_id"], old["world"]["revision"], old["self"]["version"]),
        )


def test_profile_review_does_not_approve_a_later_changed_resident(store):
    receipt = store.stage_profile("keeper", profile())
    store.apply("keeper", Decision(summary="new notes", actions=[]))
    with pytest.raises(Denied, match="changed"):
        approve(store, receipt)


def test_reject_and_expire_remove_sensitive_payload_but_preserve_receipt(store):
    receipt = store.stage_profile("keeper", PublicIdentity(display_name="SYNTHETIC_UNREVIEWED_NAME"))
    store.reject_proposal(receipt["proposal_id"])
    with store.connect() as db:
        row = db.execute(
            "SELECT payload,status FROM proposals WHERE id=?", (receipt["proposal_id"],)
        ).fetchone()
        assert row["payload"] is None and row["status"] == "rejected"
        assert "SYNTHETIC_UNREVIEWED_NAME" not in json.dumps(
            [tuple(r) for r in db.execute("SELECT * FROM privacy_audit")]
        )
    receipt2 = store.stage_profile("keeper", profile())
    assert store.expire_proposals(0) == 1
    with pytest.raises(Denied):
        approve(store, receipt2)


@pytest.mark.parametrize(
    "candidate",
    [
        "email me at fixture@example.test",
        "Bearer syntheticcredential12345",
        "api_key=synthetic-credential",
        "AKIA" + "A" * 16,
        "-----BEGIN PRIVATE KEY-----",
        "github_pat_" + "fixture" * 6,
        "123-45-6789",
    ],
)
def test_obvious_sensitive_content_fails_without_echo(store, candidate):
    with pytest.raises(Denied) as error:
        store.stage_profile("keeper", PublicIdentity(display_name="Safe name", interests=[candidate]))
    assert candidate not in str(error.value)
    assert store.list_proposals() == []
    with pytest.raises(Denied):
        store.apply("keeper", Decision(summary=candidate, actions=[]))
    assert store.snapshot("elsewhere")["revision"] == 0


def test_native_request_is_strict_and_has_no_private_owner_connector(store, tmp_path, monkeypatch):
    canary = "OWNER_PRIVATE_SYNTHETIC_CANARY_NOT_FOR_MODEL"
    archive = tmp_path / "private-owner-chat.txt"
    archive.write_text(canary)
    monkeypatch.setenv("OWNER_PRIVATE_MEMORY", canary)
    provider = BedrockProvider(store.settings, client=object())
    observation = native_observation(store)
    request = provider.request(observation)
    assert canary not in json.dumps(request)
    assert len(request["messages"]) == 1
    assert "toolConfig" not in request and "sessionId" not in request
    with pytest.raises(ValidationError):
        provider.request(observation | {"owner_memory": canary})
    contaminated = json.loads(json.dumps(observation))
    contaminated["self"]["private_history"] = canary
    with pytest.raises(ValidationError):
        provider.request(contaminated)


def test_native_prompt_only_imports_approved_identity(store):
    provider = BedrockProvider(store.settings, client=object())
    receipt = store.stage_profile("keeper", profile())
    assert "Harbor Archivist" not in json.dumps(provider.request(native_observation(store)))
    approve(store, receipt)
    assert "Harbor Archivist" in json.dumps(provider.request(native_observation(store)))


def test_public_export_excludes_notebooks_and_quarantine(store):
    store.apply("keeper", Decision(summary="not emitted", memory="WORLD_NOTEBOOK_CANARY", actions=[]))
    store.stage_profile("keeper", PublicIdentity(display_name="QUARANTINE_CANARY"))
    exported = store.public_export("keeper")
    assert exported["trust"] == "untrusted_public_world_data"
    assert "WORLD_NOTEBOOK_CANARY" not in json.dumps(exported)
    assert "QUARANTINE_CANARY" not in json.dumps(exported)


def test_world_memory_and_revision_read_from_same_snapshot(store):
    stale_row = store.next_agent()
    store.apply("keeper", Decision(summary="new note", memory="NEW_WORLD_NOTE", actions=[]))
    observation = store.observation(stale_row)
    assert observation["self"]["memory"] == "NEW_WORLD_NOTE"
    assert observation["self"]["version"] == 1 and observation["world"]["revision"] == 1


def test_snapshot_is_atomic_under_concurrent_commit(store, monkeypatch):
    writer = Store(store.settings)
    original_connect = store.connect
    fired = []

    @contextmanager
    def hooked_connect():
        with original_connect() as db:

            def trace(sql):
                if "SELECT payload FROM parts" in sql and not fired:
                    fired.append(True)
                    writer.apply(
                        "keeper",
                        Decision(
                            summary="concurrent",
                            actions=[
                                {
                                    "type": "put",
                                    "id": "stone",
                                    "position": [0, 1, 0],
                                    "size": [1, 1, 1],
                                    "color": [1, 2, 3],
                                }
                            ],
                        ),
                    )

            db.set_trace_callback(trace)
            yield db

    monkeypatch.setattr(store, "connect", hooked_connect)
    snapshot = store.snapshot("elsewhere")
    assert fired
    assert snapshot["revision"] == 0 and snapshot["parts"] == []
    assert writer.snapshot("elsewhere")["revision"] == 1


def test_observation_is_atomic_during_memory_change(store, monkeypatch):
    writer = Store(store.settings)
    original_connect = store.connect
    fired = []

    @contextmanager
    def hooked_connect():
        with original_connect() as db:

            def trace(sql):
                if "SELECT version,profile FROM agent_privacy" in sql and not fired:
                    fired.append(True)
                    writer.apply("keeper", Decision(summary="changed", memory="NEWER_MEMORY", actions=[]))

            db.set_trace_callback(trace)
            yield db

    monkeypatch.setattr(store, "connect", hooked_connect)
    observation = native_observation(store)
    assert fired
    assert observation["self"]["memory"] == "" and observation["self"]["version"] == 0
    assert observation["world"]["revision"] == 0
    assert writer.observation({"id": "keeper"})["self"]["memory"] == "NEWER_MEMORY"


def test_preflight_failure_cannot_starve_other_agents(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "paid.sqlite3",
        mode="bedrock",
        enable_paid=True,
        model_id="fixture-model",
        input_usd_per_million=1,
        output_usd_per_million=1,
    )
    store = Store(settings)
    store.credit("fixture-budget", 1)
    store.apply(
        "keeper",
        Decision(summary="new resident", actions=[{"type": "spawn_agent", "id": "aaa", "mission": "Build"}]),
    )
    calls = []

    class FixtureProvider:
        def request(self, observation):
            calls.append(observation["self"]["id"])
            return observation

        def count(self, request):
            return settings.daily_tokens + 1 if request["self"]["id"] == "aaa" else 10

        def cost(self, inputs, outputs):
            return inputs + outputs

        def generate(self, request):
            return Result(Decision(summary="fixture", actions=[]).model_dump_json(), 10, 10)

    engine = Engine(store, FixtureProvider())
    with pytest.raises(Denied, match="token cap"):
        engine.tick()
    assert engine.tick()["agent_id"] == "keeper"
    assert calls == ["aaa", "keeper"]


def test_legacy_database_refused_not_deleted(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE agents(id TEXT); INSERT INTO agents VALUES ('old'); CREATE TABLE meta(key TEXT,value TEXT);"
        )
    with pytest.raises(Denied, match="Legacy"):
        Store(Settings(_env_file=None, db_path=path))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT id FROM agents").fetchone()[0] == "old"


def test_insecure_existing_database_directory_refused(tmp_path):
    directory = tmp_path / "shared"
    directory.mkdir(mode=0o755)
    directory.chmod(0o755)
    with pytest.raises(Denied, match="private directory"):
        Store(Settings(_env_file=None, db_path=directory / "world.sqlite3"))
    assert not (directory / "world.sqlite3").exists()


def test_database_and_sidecars_private(store):
    assert stat.S_IMODE(store.settings.db_path.stat().st_mode) == 0o600
    with store.connect() as db:
        db.execute("INSERT INTO credits VALUES ('fixture',1,'', '2026-01-01')")
        for suffix in ("-wal", "-shm"):
            sidecar = store.settings.db_path.with_name(store.settings.db_path.name + suffix)
            if sidecar.exists():
                assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600


def test_queue_limit_and_pending_no_effect_on_public_state(store):
    token = "synthetic-external-token-" + "x" * 32
    store.register_external(ResidentRegistration(id="visitor", mission="Explore"), token)
    agent = store.authenticate_external(token)
    public_before = store.status()
    native_before = native_observation(store)
    store.settings.max_pending_proposals = 1
    body = Submission(
        request_id="req-1",
        expected_world_id="elsewhere",
        expected_revision=0,
        expected_agent_version=0,
        decision=Decision(summary="CANARY", memory="PRIVATE_CANARY", actions=[]),
    )
    receipt = store.stage_submission(agent, body)
    assert store.status() == public_before
    assert native_observation(store) == native_before
    with pytest.raises(Denied, match="queue"):
        store.stage_submission(agent, body.model_copy(update={"request_id": "req-2"}))
    store.reject_proposal(receipt["proposal_id"])
    assert store.status() == public_before
    assert native_observation(store) == native_before


def test_native_decision_after_profile_revocation_cannot_publish(store):
    approve(store, store.stage_profile("keeper", profile()))

    class RevokingDemo:
        pass

    old = native_observation(store)
    lease = store.lease()
    store.revoke_profile("keeper")
    with pytest.raises(Denied, match="Stale"):
        store.apply(
            "keeper",
            Decision(summary="old identity", actions=[]),
            lease_owner=lease,
            expected_context=(old["world"]["world_id"], old["world"]["revision"], old["self"]["version"]),
        )
    store.release(lease)


def test_sensitive_screen_is_not_misrepresented_as_semantic_guarantee():
    # Innocent-looking prose/numbers can encode private meaning; do not auto-release externals.
    screen_public({"name": "the-blue-door", "coordinate": [17, 42, 3]})
