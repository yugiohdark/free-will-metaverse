"""SQLite authority: atomic budgets, durable worlds, idempotent revenue receipts."""

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
import hashlib
import secrets
import sqlite3
import time
import uuid

from .config import Settings
from .models import (
    Decision,
    FoundWorld,
    Put,
    Remove,
    ResidentRegistration,
    SpawnAgent,
    Submission,
    Visit,
    WorldObservation,
)
from .privacy import PrivacyMixin, screen_public
from .errors import Denied


def now():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(timezone.utc).date().isoformat()


def micros(usd):
    return int((Decimal(str(usd)) * 1_000_000).to_integral_value(rounding=ROUND_CEILING))


class Store(PrivacyMixin):
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if settings.db_path.parent.stat().st_mode & 0o077:
            raise Denied("Database requires a dedicated private directory with mode 0700")
        if settings.db_path.is_symlink():
            raise Denied("Database path must not be a symlink")
        try:
            settings.db_path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            settings.db_path.chmod(0o600)
        with self.connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agents'").fetchone():
                marker = db.execute("SELECT value FROM meta WHERE key='privacy_schema'").fetchone()
                if not marker or marker[0] != "2":
                    raise Denied(
                        "Legacy database requires a separately reviewed migration; use a fresh v2 database. Existing data was not deleted."
                    )
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS worlds(id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY, world_id TEXT NOT NULL, mission TEXT NOT NULL,
                    memory TEXT NOT NULL DEFAULT '', last_visit TEXT, ticks INTEGER NOT NULL DEFAULT 0, last_run TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS parts(world_id TEXT NOT NULL, id TEXT NOT NULL, owner TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(world_id,id));
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT '', world_id TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY, day TEXT NOT NULL, tokens INTEGER NOT NULL,
                    cost INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS credits(receipt_id TEXT PRIMARY KEY, amount INTEGER NOT NULL, note TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS leases(name TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS external_agents(agent_id TEXT PRIMARY KEY, token_digest TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS submissions(agent_id TEXT NOT NULL, request_id TEXT NOT NULL,
                    day TEXT NOT NULL, payload_hash TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(agent_id,request_id));
                CREATE TABLE IF NOT EXISTS agent_privacy(agent_id TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0, profile TEXT);
                CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, kind TEXT NOT NULL, agent_id TEXT NOT NULL,
                    request_id TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT, credential_digest TEXT,
                    status TEXT NOT NULL, day TEXT NOT NULL, created_at TEXT NOT NULL, reviewed_at TEXT,
                    UNIQUE(agent_id,request_id));
                CREATE TABLE IF NOT EXISTS privacy_audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL, agent_id TEXT NOT NULL, content_digest TEXT NOT NULL, created_at TEXT NOT NULL);
                INSERT OR IGNORE INTO meta VALUES ('privacy_schema','2');
                INSERT OR IGNORE INTO meta VALUES ('paused','0');
                INSERT OR IGNORE INTO worlds(id,name) VALUES ('elsewhere','Elsewhere');
                INSERT OR IGNORE INTO agents(id,world_id,mission) VALUES
                    ('keeper','elsewhere','Create a welcoming, strange coastal world. Make your own creative choices. Start small.');
                INSERT OR IGNORE INTO agent_privacy(agent_id) VALUES ('keeper');
            """)
        settings.db_path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(str(self.settings.db_path), timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def read_transaction(self):
        with self.connect() as db:
            db.execute("BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _event(self, db, kind, summary, agent_id="", world_id=""):
        db.execute(
            "INSERT INTO events(kind,agent_id,world_id,summary,created_at) VALUES (?,?,?,?,?)",
            (kind, agent_id, world_id, summary[:500], now()),
        )
        # Keep public history bounded. Financial records are never pruned.
        db.execute("DELETE FROM events WHERE seq < (SELECT COALESCE(MAX(seq),0)-2000 FROM events)")

    def event(self, kind, summary, agent_id="", world_id=""):
        with self.transaction() as db:
            self._event(db, kind, summary, agent_id, world_id)

    def pause(self, paused=True):
        with self.transaction() as db:
            db.execute("UPDATE meta SET value=? WHERE key='paused'", ("1" if paused else "0",))
            self._event(db, "control", "Operator paused activity" if paused else "Operator resumed activity")

    def paused(self, db):
        return db.execute("SELECT value FROM meta WHERE key='paused'").fetchone()[0] == "1"

    def lease(self):
        owner = uuid.uuid4().hex
        with self.transaction() as db:
            if self.paused(db):
                raise Denied("Activity is paused")
            current = db.execute("SELECT * FROM leases WHERE name='tick'").fetchone()
            if current and current["expires"] > time.time():
                raise Denied("Another tick is in progress")
            db.execute("INSERT OR REPLACE INTO leases VALUES ('tick',?,?)", (owner, time.time() + 600))
        return owner

    def release(self, owner):
        with self.transaction() as db:
            db.execute("DELETE FROM leases WHERE name='tick' AND owner=?", (owner,))

    def next_agent(self):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM agents WHERE id NOT IN (SELECT agent_id FROM external_agents) ORDER BY ticks,last_run,id LIMIT 1"
            ).fetchone()
            if not row:
                raise Denied("No native residents available")
            return dict(row)

    def attempted(self, agent_id):
        # Fairness also on rejected decisions: a bad resident cannot starve the others.
        with self.transaction() as db:
            db.execute("UPDATE agents SET ticks=ticks+1,last_run=? WHERE id=?", (now(), agent_id))

    def _snapshot(self, db, world_id):
        world = db.execute("SELECT * FROM worlds WHERE id=?", (world_id,)).fetchone()
        if not world:
            raise Denied("Unknown world")
        return {
            "world_id": world_id,
            "revision": world["revision"],
            "parts": [
                json.loads(r[0])
                for r in db.execute("SELECT payload FROM parts WHERE world_id=? ORDER BY id", (world_id,))
            ],
        }

    def snapshot(self, world_id):
        with self.read_transaction() as db:
            return self._snapshot(db, world_id)

    def _observation(self, db, agent_id):
        row = db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise Denied("Unknown resident")
        identity = db.execute(
            "SELECT version,profile FROM agent_privacy WHERE agent_id=?", (agent_id,)
        ).fetchone()
        if not identity:
            raise Denied("Missing privacy provenance")
        result = {
            "privacy_contract": "isolated-world-v2",
            "self": {k: row[k] for k in ("id", "world_id", "mission", "memory")},
            "world": self._snapshot(db, row["world_id"]),
            "world_directory": [dict(r) for r in db.execute("SELECT id,name FROM worlds ORDER BY id")],
            "residents": [dict(r) for r in db.execute("SELECT id,world_id,mission FROM agents ORDER BY id")],
        }
        result["self"]["version"] = identity["version"]
        result["self"]["public_identity"] = json.loads(identity["profile"]) if identity["profile"] else None
        if row["last_visit"]:
            result["visited_world"] = self._snapshot(db, row["last_visit"])
        return WorldObservation.model_validate(result).model_dump(mode="json", exclude_none=True)

    def observation(self, agent):
        # Never trust a previously fetched agent row for memory/world identity.
        with self.read_transaction() as db:
            return self._observation(db, agent["id"])

    def _budget(self, db):
        day = today()
        rows = db.execute(
            "SELECT status,COALESCE(SUM(tokens),0) AS tokens,COALESCE(SUM(cost),0) AS cost FROM reservations WHERE day=? GROUP BY status",
            (day,),
        ).fetchall()
        totals = {r["status"]: r for r in rows}
        used = totals.get("charged", {"tokens": 0, "cost": 0})
        held = totals.get("reserved", {"tokens": 0, "cost": 0})
        credits = db.execute("SELECT COALESCE(SUM(amount),0) FROM credits").fetchone()[0]
        committed = db.execute("SELECT COALESCE(SUM(cost),0) FROM reservations").fetchone()[0]
        return {
            "day": day,
            "tokens_used": used["tokens"],
            "tokens_reserved": held["tokens"],
            "usd_used": used["cost"] / 1_000_000,
            "usd_reserved": held["cost"] / 1_000_000,
            "daily_tokens": self.settings.daily_tokens,
            "daily_usd": self.settings.daily_usd,
            "prepaid_available_usd": (credits - committed) / 1_000_000,
        }

    def status(self):
        with self.read_transaction() as db:
            return {
                "privacy_contract": "isolated-world-v2",
                "external_publication": "operator_review_required",
                "mode": self.settings.mode,
                "paused": self.paused(db),
                "worlds": [dict(r) for r in db.execute("SELECT id,name FROM worlds ORDER BY id")],
                "agents": [dict(r) for r in db.execute("SELECT id,world_id,mission FROM agents ORDER BY id")],
                "budget": self._budget(db),
                "external": {
                    "residents": db.execute("SELECT COUNT(*) FROM external_agents").fetchone()[0],
                    "turns_used": db.execute(
                        "SELECT COUNT(*) FROM submissions WHERE day=?", (today(),)
                    ).fetchone()[0],
                    "turns_limit": self.settings.external_turns_per_day,
                    "compute_accounting": "external_unmetered",
                },
                "events": [dict(r) for r in db.execute("SELECT * FROM events ORDER BY seq DESC LIMIT 50")],
            }

    def credit(self, receipt_id, amount_usd, note=""):
        from .models import Credit

        credit = Credit(receipt_id=receipt_id, amount_usd=amount_usd, note=note)
        with self.transaction() as db:
            existing = db.execute(
                "SELECT amount,note FROM credits WHERE receipt_id=?", (credit.receipt_id,)
            ).fetchone()
            amount = micros(credit.amount_usd)
            if existing:
                if existing["amount"] != amount or existing["note"] != credit.note:
                    raise Denied("Receipt already exists with different details")
                return False
            db.execute(
                "INSERT INTO credits VALUES (?,?,?,?)", (credit.receipt_id, amount, credit.note, now())
            )
            self._event(db, "funding", "Operator recorded a settled funding credit")
            return True

    def reserve(self, tokens, cost, *, lease_owner=None):
        if type(tokens) is not int or type(cost) is not int or tokens < 0 or cost < 0:
            raise Denied("Invalid reservation")
        with self.transaction() as db:
            if self.paused(db):
                raise Denied("Activity is paused")
            if lease_owner is not None:
                lease = db.execute("SELECT owner,expires FROM leases WHERE name='tick'").fetchone()
                if not lease or lease["owner"] != lease_owner or lease["expires"] <= time.time():
                    raise Denied("Tick lease expired; inference not authorized")
            budget = self._budget(db)
            if budget["tokens_used"] + budget["tokens_reserved"] + tokens > self.settings.daily_tokens:
                raise Denied("Daily token cap reached")
            day_cost = db.execute(
                "SELECT COALESCE(SUM(cost),0) FROM reservations WHERE day=?", (today(),)
            ).fetchone()[0]
            if day_cost + cost > micros(self.settings.daily_usd):
                raise Denied("Daily dollar cap reached")
            credits = db.execute("SELECT COALESCE(SUM(amount),0) FROM credits").fetchone()[0]
            committed = db.execute("SELECT COALESCE(SUM(cost),0) FROM reservations").fetchone()[0]
            if committed + cost > credits:
                raise Denied("Prepaid funding exhausted; operator credit required")
            rid = uuid.uuid4().hex
            db.execute(
                "INSERT INTO reservations VALUES (?,?,?,?,?,?)",
                (rid, today(), tokens, cost, "reserved", now()),
            )
            return rid

    def settle(self, rid, tokens=None, cost=None):
        # Missing usage / uncertain network failure: conservatively charge full reservation, never refund.
        with self.transaction() as db:
            row = db.execute("SELECT * FROM reservations WHERE id=?", (rid,)).fetchone()
            if not row or row["status"] != "reserved":
                raise Denied("Reservation already settled or unknown")
            tokens = row["tokens"] if tokens is None else tokens
            cost = row["cost"] if cost is None else cost
            if type(tokens) is not int or type(cost) is not int or min(tokens, cost) < 0:
                raise Denied("Invalid usage settlement")
            if tokens > row["tokens"] or cost > row["cost"]:
                db.execute("UPDATE meta SET value='1' WHERE key='paused'")
                self._event(
                    db, "error", "Provider usage exceeded reservation; activity paused for operator review"
                )
            db.execute(
                "UPDATE reservations SET tokens=?,cost=?,status='charged' WHERE id=?", (tokens, cost, rid)
            )

    def register_external(self, registration: ResidentRegistration, token: str):
        screen_public(registration.model_dump())
        if len(token) < 32:
            raise Denied("Resident credentials must have at least 32 characters")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM agents WHERE id=?", (registration.id,)).fetchone():
                raise Denied(
                    "Agent already exists; use agent issue to rotate an external identity's credential"
                )
            if db.execute("SELECT COUNT(*) FROM agents").fetchone()[0] >= self.settings.max_agents:
                raise Denied("Agent limit reached")
            if not db.execute("SELECT 1 FROM worlds WHERE id=?", (registration.world_id,)).fetchone():
                raise Denied("Unknown world")
            db.execute(
                "INSERT INTO agents(id,world_id,mission) VALUES (?,?,?)",
                (registration.id, registration.world_id, registration.mission),
            )
            db.execute("INSERT INTO external_agents VALUES (?,?)", (registration.id, digest))
            db.execute("INSERT INTO agent_privacy(agent_id) VALUES (?)", (registration.id,))
            self._event(
                db,
                "resident",
                "Operator registered an external resident",
                registration.id,
                registration.world_id,
            )

    def issue_external(self, agent_id, token: str | None):
        if token is not None and len(token) < 32:
            raise Denied("Resident credentials must have at least 32 characters")
        digest = hashlib.sha256(token.encode()).hexdigest() if token else None
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM external_agents WHERE agent_id=?", (agent_id,)).fetchone():
                raise Denied("Not an external resident")
            db.execute("UPDATE external_agents SET token_digest=? WHERE agent_id=?", (digest, agent_id))
            db.execute(
                "UPDATE proposals SET status='revoked',payload=NULL WHERE agent_id=? AND status='pending'",
                (agent_id,),
            )
            self._event(db, "resident", "Operator changed external resident access", agent_id)

    def authenticate_external(self, token):
        if not token or not 32 <= len(token) <= 256:
            raise Denied("Unauthorized resident")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connect() as db:
            row = db.execute(
                "SELECT agents.*,external_agents.token_digest FROM agents JOIN external_agents ON agents.id=external_agents.agent_id WHERE token_digest=?",
                (digest,),
            ).fetchone()
            if not row:
                raise Denied("Unauthorized resident")
            return dict(row)

    def external_observation(self, agent):
        with self.read_transaction() as db:
            self._authenticate_digest(db, agent["id"], agent["token_digest"])
            return {
                "protocol": "elsewhere-agent-v2",
                "publication": "operator_review_required",
                "observation": self._observation(db, agent["id"]),
                "decision_schema": Decision.model_json_schema(),
                "submission_schema": Submission.model_json_schema(),
                "paused": self.paused(db),
                "external_turns_used": db.execute(
                    "SELECT COUNT(*) FROM proposals WHERE kind='decision' AND day=? AND agent_id=?",
                    (today(), agent["id"]),
                ).fetchone()[0],
                "external_turns_limit": self.settings.external_turns_per_day,
                "compute_accounting": "external_unmetered",
                "notice": "External inference is not metered by this harness. No proposal is published without operator review.",
            }

    def apply(
        self,
        agent_id,
        decision: Decision,
        *,
        submission=None,
        credential_digest=None,
        lease_owner=None,
        expected_context=None,
    ):
        with self.transaction() as db:
            return self._apply(
                db,
                agent_id,
                decision,
                submission=submission,
                credential_digest=credential_digest,
                lease_owner=lease_owner,
                expected_context=expected_context,
            )

    def _apply(
        self,
        db,
        agent_id,
        decision: Decision,
        *,
        submission=None,
        credential_digest=None,
        lease_owner=None,
        expected_context=None,
        approval_id=None,
    ):
        screen_public(decision.model_dump())
        if self.paused(db):
            raise Denied("Activity is paused; decision not applied")
        row = db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise Denied("Unknown agent")
        world_id = row["world_id"]
        external = db.execute(
            "SELECT token_digest FROM external_agents WHERE agent_id=?", (agent_id,)
        ).fetchone()
        if lease_owner is not None:
            lease = db.execute("SELECT owner,expires FROM leases WHERE name='tick'").fetchone()
            if not lease or lease["owner"] != lease_owner or lease["expires"] <= time.time():
                raise Denied("Tick lease expired; stale decision not applied")
        if expected_context is not None:
            self._check_context(db, agent_id, *expected_context)
        payload_hash = ""
        if submission is not None:
            if (
                not external
                or not external["token_digest"]
                or not secrets.compare_digest(external["token_digest"], credential_digest or "")
            ):
                raise Denied("Resident authorization was revoked")
            if not approval_id:
                raise Denied("External submissions require operator review before publication")
            approval = db.execute(
                "SELECT * FROM proposals WHERE id=? AND agent_id=? AND status='pending'",
                (approval_id, agent_id),
            ).fetchone()
            if (
                not approval
                or approval["kind"] != "decision"
                or json.loads(approval["payload"]) != submission.model_dump(mode="json")
            ):
                raise Denied("No matching reviewed candidate")
            if decision != submission.decision:
                raise Denied("Decision does not match the reviewed candidate")
            self._check_context(
                db,
                agent_id,
                submission.expected_world_id,
                submission.expected_revision,
                submission.expected_agent_version,
            )
            payload_hash = hashlib.sha256(submission.model_dump_json().encode()).hexdigest()
            previous = db.execute(
                "SELECT * FROM submissions WHERE agent_id=? AND request_id=?",
                (agent_id, submission.request_id),
            ).fetchone()
            if previous:
                if previous["payload_hash"] != payload_hash:
                    raise Denied("Request ID reused with different contents")
                return json.loads(previous["result"])
            if (
                db.execute("SELECT COUNT(*) FROM submissions WHERE day=?", (today(),)).fetchone()[0]
                >= self.settings.external_turns_per_day
            ):
                raise Denied("Daily external turn cap reached")
            revision = db.execute("SELECT revision FROM worlds WHERE id=?", (world_id,)).fetchone()[0]
            if revision != submission.expected_revision:
                raise Denied("Stale world revision; observe again before deciding")
        elif external:
            raise Denied("External residents require the authenticated submission protocol")
        if any(isinstance(a, FoundWorld) for a in decision.actions) and len(decision.actions) != 1:
            raise Denied("Founding a world must be the only action in a tick")
        for action in decision.actions:
            if isinstance(action, (Put, Remove)):
                current = db.execute(
                    "SELECT owner FROM parts WHERE world_id=? AND id=?", (world_id, action.id)
                ).fetchone()
                if current and current["owner"] != agent_id:
                    raise Denied("Cannot modify another resident's objects")
                if isinstance(action, Put):
                    count = db.execute("SELECT COUNT(*) FROM parts WHERE world_id=?", (world_id,)).fetchone()[
                        0
                    ]
                    if not current and count >= self.settings.max_parts_per_world:
                        raise Denied("World object limit reached")
                    payload = action.model_dump(exclude={"type"}) | {"owner": agent_id}
                    db.execute(
                        "INSERT OR REPLACE INTO parts VALUES (?,?,?,?)",
                        (world_id, action.id, agent_id, json.dumps(payload)),
                    )
                else:
                    db.execute("DELETE FROM parts WHERE world_id=? AND id=?", (world_id, action.id))
            elif isinstance(action, SpawnAgent):
                if db.execute("SELECT COUNT(*) FROM agents").fetchone()[0] >= self.settings.max_agents:
                    raise Denied("Agent limit reached")
                if db.execute("SELECT 1 FROM agents WHERE id=?", (action.id,)).fetchone():
                    raise Denied("Agent name already exists")
                db.execute(
                    "INSERT INTO agents(id,world_id,mission) VALUES (?,?,?)",
                    (action.id, world_id, action.mission),
                )
                db.execute("INSERT INTO agent_privacy(agent_id) VALUES (?)", (action.id,))
                if external:
                    # An external resident cannot activate paid native workers or issue credentials.
                    db.execute(
                        "INSERT INTO external_agents(agent_id,token_digest) VALUES (?,NULL)", (action.id,)
                    )
            elif isinstance(action, Visit):
                if not db.execute("SELECT 1 FROM worlds WHERE id=?", (action.world_id,)).fetchone():
                    raise Denied("Unknown destination")
                db.execute("UPDATE agents SET last_visit=? WHERE id=?", (action.world_id, agent_id))
            elif isinstance(action, FoundWorld):
                if db.execute("SELECT COUNT(*) FROM worlds").fetchone()[0] >= self.settings.max_worlds:
                    raise Denied("World limit reached")
                if db.execute("SELECT 1 FROM worlds WHERE id=?", (action.id,)).fetchone():
                    raise Denied("World name already exists")
                db.execute("INSERT INTO worlds(id,name) VALUES (?,?)", (action.id, action.name))
                db.execute("UPDATE agents SET world_id=?,last_visit=NULL WHERE id=?", (action.id, agent_id))
                world_id = action.id
        db.execute("UPDATE agents SET memory=? WHERE id=?", (decision.memory, agent_id))
        db.execute("UPDATE agent_privacy SET version=version+1 WHERE agent_id=?", (agent_id,))
        db.execute("UPDATE worlds SET revision=revision+1 WHERE id=?", (world_id,))
        # Broadcast only canonical action labels, not arbitrary model prose (which may contain private text).
        labels = [f"{a.type}:{getattr(a, 'id', getattr(a, 'world_id', ''))}" for a in decision.actions]
        caption = "; ".join(labels) if labels else "Observed the world; no changes"
        self._event(db, "tick", caption, agent_id, world_id)
        result = {
            "agent_id": agent_id,
            "world_id": world_id,
            "actions_applied": len(decision.actions),
            "summary": caption,
        }
        if submission is not None:
            result["compute_accounting"] = "external_unmetered"
            db.execute(
                "INSERT INTO submissions VALUES (?,?,?,?,?)",
                (agent_id, submission.request_id, today(), payload_hash, json.dumps(result)),
            )
            db.execute("UPDATE agents SET ticks=ticks+1,last_run=? WHERE id=?", (now(), agent_id))
        return result
