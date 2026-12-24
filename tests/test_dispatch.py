"""Reproductions for the independent review's dispatch/counter findings."""

import json
import subprocess
import sys
import threading
import time

import pytest

from elsewhere.config import Settings
from elsewhere.dispatch import dispatch_guard
from elsewhere.engine import Engine
from elsewhere.models import Decision, PublicIdentity, ResidentRegistration, Submission
from elsewhere.provider import Result
from elsewhere.store import Denied, Store


def paid_store(tmp_path):
    store = Store(
        Settings(
            _env_file=None,
            db_path=tmp_path / "world.sqlite3",
            mode="bedrock",
            enable_paid=True,
            model_id="offline-fixture",
            input_usd_per_million=1,
            output_usd_per_million=1,
        )
    )
    receipt = store.stage_profile("keeper", PublicIdentity(display_name="REVOKED_PROFILE_CANARY"))
    reviewed = store.review_proposal(receipt["proposal_id"])
    store.approve_proposal(receipt["proposal_id"], reviewed["digest"])
    store.credit("fixture-budget", 1)
    return store


class FixtureProvider:
    def request(self, observation):
        return observation

    def cost(self, inputs, outputs):
        return inputs + outputs

    def count(self, request):
        return 10

    def generate(self, request):
        return Result(Decision(summary="fixture", actions=[]).model_dump_json(), 10, 10)


def test_review_reproduction_revocation_during_count_stops_generate(tmp_path):
    store = paid_store(tmp_path)
    generated = []

    class RevokingProvider(FixtureProvider):
        def count(self, request):
            # Trusted adapter is deliberately adversarial in this fixture. Reentrant
            # operator actions fail closed instead of deadlocking the dispatch lock.
            store.revoke_profile("keeper")
            return 10

        def generate(self, request):
            generated.append(request)
            return super().generate(request)

    with pytest.raises(Denied):
        Engine(store, RevokingProvider()).tick()
    assert generated == []
    assert "public_identity" not in store.observation({"id": "keeper"})["self"]


@pytest.mark.parametrize("phase", ["count", "generate"])
def test_revoke_drains_inflight_and_blocks_next_dispatch(tmp_path, phase):
    store = paid_store(tmp_path)
    entered = threading.Event()
    release = threading.Event()
    revoked = threading.Event()
    generated = []
    failures = []

    class BlockingProvider(FixtureProvider):
        def count(self, request):
            if phase == "count":
                entered.set()
                assert release.wait(5)
            return 10

        def generate(self, request):
            generated.append(request)
            if phase == "generate":
                entered.set()
                assert release.wait(5)
            return super().generate(request)

    def tick():
        try:
            Engine(store, BlockingProvider()).tick()
        except Denied:
            pass  # expected: revoked context cannot publish
        except Exception as exc:
            failures.append(type(exc).__name__)

    def revoke():
        try:
            store.revoke_profile("keeper")
            revoked.set()
        except Exception as exc:
            failures.append(type(exc).__name__)

    worker = threading.Thread(target=tick)
    revoker = threading.Thread(target=revoke)
    worker.start()
    try:
        assert entered.wait(5)
        revoker.start()
        deadline = time.monotonic() + 5
        while "public_identity" in store.observation({"id": "keeper"})["self"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not revoked.is_set()  # State is revoked, but the in-flight call still must drain.
    finally:
        release.set()
        worker.join(timeout=6)
        if revoker.ident:
            revoker.join(timeout=6)
    assert not failures and revoked.is_set()
    assert not worker.is_alive() and not revoker.is_alive()
    assert len(generated) == (1 if phase == "generate" else 0)
    assert store.snapshot("elsewhere")["revision"] == 0
    assert store.status()["budget"]["tokens_used"] == (20 if phase == "generate" else 0)


def test_dispatch_gate_is_cross_process(tmp_path):
    path = tmp_path / "world.sqlite3"
    script = """from pathlib import Path
from elsewhere.dispatch import dispatch_guard
from elsewhere.errors import Denied
import sys
try:
    with dispatch_guard(Path(sys.argv[1]), 'keeper', timeout=.05):
        print('UNEXPECTED_ACCESS')
except Denied:
    print('LOCKED')
"""
    with dispatch_guard(path, "keeper"):
        result = subprocess.run(
            [sys.executable, "-c", script, str(path)], capture_output=True, text=True, timeout=5
        )
    assert result.returncode == 0 and result.stdout.strip() == "LOCKED"


def test_other_resident_cannot_observe_unapproved_activity_counter(tmp_path):
    store = Store(Settings(_env_file=None, db_path=tmp_path / "world.sqlite3"))
    for agent, token in (("alice", "a" * 40), ("bob", "b" * 40)):
        store.register_external(ResidentRegistration(id=agent, mission="Build"), token)
    alice = store.authenticate_external("a" * 40)
    bob = store.authenticate_external("b" * 40)
    before = store.external_observation(bob)
    body = Submission(
        request_id="fixture-1",
        expected_world_id="elsewhere",
        expected_revision=0,
        expected_agent_version=0,
        decision=Decision(summary="unapproved", actions=[]),
    )
    receipt = store.stage_submission(alice, body)
    assert store.external_observation(bob) == before
    assert store.external_observation(alice)["external_turns_used"] == 1
    store.reject_proposal(receipt["proposal_id"])
    assert store.external_observation(bob) == before
    assert "unapproved" not in json.dumps(store.status())
