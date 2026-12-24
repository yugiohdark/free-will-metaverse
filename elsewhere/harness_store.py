"""Private persistent lifecycle v3 authority (not a host sandbox).

Evidence gates, applied equally to worker completion and operator reconciliation:
* build: backend='rojo' and artifact exactly matches stored place.rbxlx metadata;
* inspect: artifact_sha256 matches that build, structural_verified is True and
  gameplay_verified is False; report is a JSON object;
* playtest: same artifact, engine_verified is True, a bounded backend, unique
  {name,passed:True} checks, and preview metadata matching stored preview.png;
* private_publish/release: same artifact, published/operation_verified are True,
  positive decimal place_id and concrete nonempty revision_id;
* stream: same artifact, backend/stream_id, delivery_verified/preview_reviewed
  are True, positive finite duration_seconds, playtest-bound preview/recording.
Release/stream additionally require successful same-artifact playtest. Explicit
synthetic/simulated/dry_run attestations cannot authorize remote success. Trusted
workers attest facts; these checks are NOT cryptographic proof of remote work.
Only allowlisted status fields enter observation; raw worker evidence does not.

Artifacts are immutable SQLite BLOBs, not caller-controlled filesystem paths.
All authority checks and mutations use BEGIN IMMEDIATE. UTC daily charges are
attributed to the reservation day, including later uncertain settlement. Leases
expire to uncertain, never ready. Rotation/revocation invalidates old principals
and fences commits, but cannot recall or drain already-dispatched remote work.
Revoked unclaimed jobs are cancelled. Operator reconciliation may record the
outcome of a revoked in-flight job, but terminates it as cancelled without ever
dispatching a subsequent stage or making its source current again.
Operator methods are intentionally local-only; expose none through agent tools.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from pydantic import ValidationError
from .harness_types import (HarnessError, ProjectPolicy,
                            StageResult, SubmitRequest, Settlement, STAGES)

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_RUN_BYTES = 64 * 1024 * 1024
LEASE_SECONDS = 300


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        raise HarnessError("invalid_json") from None


def _model(cls, value):
    # Revalidate instances too: model_construct and mutation are not bypasses.
    try:
        if not isinstance(value, cls):
            raise HarnessError("invalid_schema")
        return cls.model_validate(value.model_dump())
    except (ValidationError, ValueError, TypeError, RecursionError):
        raise HarnessError("invalid_schema") from None


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _token_digest(token):
    try:
        return _hash(token.encode("utf-8"))
    except UnicodeError:
        raise HarnessError("invalid_credential") from None


def _day():
    return datetime.fromtimestamp(time.time(), timezone.utc).date().isoformat()


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum or value > 10**15:
        raise HarnessError("invalid_integer")
    return value


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", value):
        raise HarnessError("invalid_identifier")
    return value


_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
 id TEXT PRIMARY KEY, policy TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
 paused INTEGER NOT NULL DEFAULT 0, balance INTEGER NOT NULL DEFAULT 0,
 debt INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS credentials (
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 role TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, capabilities TEXT NOT NULL,
 version INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX IF NOT EXISTS current_credential ON credentials(project,role) WHERE active=1;
CREATE TABLE IF NOT EXISTS runs (
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 request_id TEXT NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL,
 version INTEGER NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL,
 approved INTEGER NOT NULL DEFAULT 0, day TEXT NOT NULL, created REAL NOT NULL,
 lease TEXT, lease_until REAL, credential TEXT,
 UNIQUE(project,request_id));
CREATE INDEX IF NOT EXISTS queue ON runs(project,status,created);
CREATE TABLE IF NOT EXISTS results (
 id INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), stage TEXT NOT NULL,
 lease TEXT, credential TEXT, result TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS artifacts (
 run TEXT NOT NULL REFERENCES runs(id), name TEXT NOT NULL,
 sha256 TEXT NOT NULL, bytes INTEGER NOT NULL, data BLOB NOT NULL,
 PRIMARY KEY(run,name));
CREATE TABLE IF NOT EXISTS reservations (
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 request_id TEXT NOT NULL, day TEXT NOT NULL, tokens INTEGER NOT NULL,
 micro_usd INTEGER NOT NULL, actual_tokens INTEGER, actual_micro_usd INTEGER,
 uncertain INTEGER NOT NULL DEFAULT 0, UNIQUE(project,request_id));
CREATE TABLE IF NOT EXISTS receipts (
 source TEXT NOT NULL, receipt_id TEXT NOT NULL, project TEXT NOT NULL REFERENCES projects(id),
 amount INTEGER NOT NULL, status TEXT NOT NULL, evidence TEXT NOT NULL,
 allocated INTEGER, PRIMARY KEY(source,receipt_id));
CREATE TABLE IF NOT EXISTS receipt_history (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, receipt_id TEXT NOT NULL,
 status TEXT NOT NULL, evidence TEXT NOT NULL, created REAL NOT NULL);
"""


class HarnessStore:
    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(root))
        self.db_path = self.root / "harness.sqlite3"
        try:
            # Refuse symlink ancestors, not just the final root component.
            for path in (self.root, *self.root.parents):
                if path.is_symlink():
                    raise HarnessError("unsafe_store_path")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.root.is_dir():
                raise HarnessError("unsafe_store_path")
            self.root.chmod(0o700)
            try:
                fd = os.open(self.db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            except FileExistsError:
                pass
            self._check_paths()
            self.db_path.chmod(0o600)
            with self._connection() as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(_SCHEMA)
        except (OSError, sqlite3.Error):
            raise HarnessError("store_unavailable") from None

    def _check_paths(self):
        for path in (self.db_path, Path(str(self.db_path) + "-wal"), Path(str(self.db_path) + "-shm")):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HarnessError("unsafe_store_path")

    @contextmanager
    def _connection(self):
        self._check_paths()
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=30000")
            yield db
        finally:
            db.close()

    @contextmanager
    def _tx(self):
        try:
            with self._connection() as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    yield db
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
        except (sqlite3.Error, OSError):
            raise HarnessError("store_unavailable") from None

    @staticmethod
    def _project(db, project_id):
        if not isinstance(project_id, str):
            raise HarnessError("unknown_project")
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise HarnessError("unknown_project")
        return row

    @staticmethod
    def _policy(row):
        return ProjectPolicy.model_validate_json(row["policy"])

    @staticmethod
    def _principal(row):
        return {"credential_id": row["id"], "project_id": row["project"],
                "role": row["role"], "version": row["version"],
                "capabilities": json.loads(row["capabilities"])}

    def _auth(self, db, principal, role=None, active=False):
        if not isinstance(principal, dict) or not isinstance(principal.get("credential_id"), str):
            raise HarnessError("unauthorized")
        row = db.execute("SELECT * FROM credentials WHERE id=? AND active=1",
                         (principal["credential_id"],)).fetchone()
        if row is None or principal != self._principal(row):
            raise HarnessError("unauthorized")
        project = self._project(db, row["project"])
        if row["version"] != project["version"] or (role and row["role"] != role):
            raise HarnessError("unauthorized")
        if active and project["paused"]:
            raise HarnessError("project_paused")
        return project

    @staticmethod
    def _run(db, run_id):
        if not isinstance(run_id, str):
            raise HarnessError("unknown_run")
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise HarnessError("unknown_run")
        return row

    @staticmethod
    def _status(row):
        return {"run_id": row["id"], "project_id": row["project"], "version": row["version"],
                "digest": row["digest"], "status": row["status"], "stage": row["stage"]}

    @staticmethod
    def _recover(db, project):
        db.execute("UPDATE runs SET status='uncertain' WHERE project=? AND status='claimed' AND lease_until<=?",
                   (project, time.time()))

    def provision(self, policy: ProjectPolicy) -> dict:
        policy = _model(ProjectPolicy, policy)
        with self._tx() as db:
            if db.execute("SELECT 1 FROM projects WHERE id=?", (policy.project_id,)).fetchone():
                raise HarnessError("project_exists")
            db.execute("INSERT INTO projects(id,policy) VALUES(?,?)", (policy.project_id, policy.model_dump_json()))
        return {"project_id": policy.project_id, "version": 1, "paused": False}

    def issue(self, project_id, role, token, capabilities=None) -> dict:
        if (role not in ("agent", "worker") or not isinstance(token, str)
                or not 32 <= len(token) <= 4096 or any(c.isspace() for c in token)):
            raise HarnessError("invalid_credential")
        if capabilities is None:
            capabilities = list(STAGES) if role == "worker" else []
        if (not isinstance(capabilities, list) or any(s not in STAGES for s in capabilities)
                or len(set(capabilities)) != len(capabilities)
                or (role == "agent" and capabilities) or (role == "worker" and not capabilities)):
            raise HarnessError("invalid_capabilities")
        with self._tx() as db:
            project = self._project(db, project_id)
            digest = _token_digest(token)
            if db.execute("SELECT 1 FROM credentials WHERE digest=?", (digest,)).fetchone():
                raise HarnessError("credential_reuse")
            db.execute("UPDATE runs SET status='uncertain' WHERE status='claimed' AND credential IN "
                       "(SELECT id FROM credentials WHERE project=? AND role=? AND active=1)", (project_id, role))
            db.execute("UPDATE credentials SET active=0 WHERE project=? AND role=?", (project_id, role))
            identity = secrets.token_hex(24)
            db.execute("INSERT INTO credentials(id,project,role,digest,capabilities,version) VALUES(?,?,?,?,?,?)",
                       (identity, project_id, role, digest, _json(capabilities), project["version"]))
            return self._principal(db.execute("SELECT * FROM credentials WHERE id=?", (identity,)).fetchone())

    def authenticate(self, token) -> dict:
        if not isinstance(token, str) or not 32 <= len(token) <= 4096:
            raise HarnessError("unauthorized")
        with self._tx() as db:
            row = db.execute("SELECT * FROM credentials WHERE digest=? AND active=1", (_token_digest(token),)).fetchone()
            if row is None:
                raise HarnessError("unauthorized")
            principal = self._principal(row)
            self._auth(db, principal)
            return principal

    def policy(self, project_id) -> ProjectPolicy:
        with self._tx() as db:
            return self._policy(self._project(db, project_id))

    def observe(self, principal) -> dict:
        with self._tx() as db:
            project = self._auth(db, principal, "agent")
            self._recover(db, project["id"])
            policy = self._policy(project)
            latest = db.execute("SELECT payload FROM runs WHERE project=? AND version=? AND approved=1 "
                                "ORDER BY created DESC,id DESC LIMIT 1", (project["id"], project["version"])).fetchone()
            bundle = json.loads(latest["payload"])["bundle"] if latest else None
            rows = db.execute("SELECT * FROM runs WHERE project=? AND version=? ORDER BY created DESC,id DESC LIMIT 50",
                              (project["id"], project["version"])).fetchall()
            return {"protocol": "free-will-harness-v3", "project_id": project["id"],
                    "version": project["version"], "charter": policy.charter,
                    "paused": bool(project["paused"]), "source": bundle,
                    "notebook": bundle["notebook"] if bundle else "",
                    "runs": [self._status(r) for r in rows], "budget": self._budget(db, project)}

    def submit(self, principal, request: SubmitRequest, *, managed=False) -> dict:
        request = _model(SubmitRequest, request)
        if type(managed) is not bool:
            raise HarnessError("invalid_managed_flag")
        payload = _json(request.model_dump())
        with self._tx() as db:
            project = self._auth(db, principal, "agent", active=True)
            if project["version"] != request.expected_version:
                raise HarnessError("stale_version")
            prior = db.execute("SELECT * FROM runs WHERE project=? AND request_id=?",
                               (project["id"], request.request_id)).fetchone()
            if prior:
                if prior["payload"] != payload:
                    raise HarnessError("request_conflict")
                return self._status(prior)
            policy = self._policy(project)
            pending = db.execute("SELECT count(*) FROM runs WHERE project=? AND status IN ('pending_review','ready','claimed')",
                                 (project["id"],)).fetchone()[0]
            cycles = db.execute("SELECT count(*) FROM runs WHERE project=? AND day=?", (project["id"], _day())).fetchone()[0]
            if pending >= policy.max_pending or cycles >= policy.max_cycles_per_day:
                raise HarnessError("cycle_cap")
            approved = managed and policy.source_mode == "managed" and policy.allow_unattended_managed
            run_id = secrets.token_hex(16)
            # Approval digest binds the full envelope to its owning project.
            digest = _hash(_json({"project_id": project["id"], "request": request.model_dump()}).encode())
            db.execute("INSERT INTO runs(id,project,request_id,payload,digest,version,status,stage,approved,day,created) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (run_id, project["id"], request.request_id, payload, digest, project["version"],
                        "ready" if approved else "pending_review", "build", int(approved), _day(), time.time()))
            return self._status(self._run(db, run_id))

    def review(self, run_id) -> dict:
        with self._tx() as db:
            run = self._run(db, run_id)
            return {**self._status(run), "bundle": json.loads(run["payload"])["bundle"],
                    "request_id": run["request_id"], "approved": bool(run["approved"])}

    def approve(self, run_id, digest) -> dict:
        with self._tx() as db:
            run = self._run(db, run_id)
            project = self._project(db, run["project"])
            if project["paused"] or project["version"] != run["version"]:
                raise HarnessError("inactive_run")
            if (not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                    or not secrets.compare_digest(digest, run["digest"])):
                raise HarnessError("digest_mismatch")
            if run["approved"]:
                return self._status(run)
            if run["status"] != "pending_review":
                raise HarnessError("invalid_state")
            db.execute("UPDATE runs SET status='ready',approved=1 WHERE id=?", (run_id,))
            return self._status(self._run(db, run_id))

    def claim(self, principal, stages: list) -> dict | None:
        if (not isinstance(stages, list) or not stages or len(stages) > len(STAGES)
                or any(s not in STAGES for s in stages) or len(set(stages)) != len(stages)):
            raise HarnessError("invalid_stages")
        with self._tx() as db:
            project = self._auth(db, principal, "worker", active=True)
            if not set(stages) <= set(principal["capabilities"]):
                raise HarnessError("capability_denied")
            self._recover(db, project["id"])
            placeholders = ",".join("?" for _ in stages)
            run = db.execute(f"SELECT * FROM runs WHERE project=? AND version=? AND approved=1 AND status='ready' "
                             f"AND stage IN ({placeholders}) ORDER BY created,id LIMIT 1",
                             (project["id"], project["version"], *stages)).fetchone()
            if run is None:
                return None
            lease = secrets.token_urlsafe(32)
            deadline = time.time() + LEASE_SECONDS
            db.execute("UPDATE runs SET status='claimed',lease=?,lease_until=?,credential=? WHERE id=?",
                       (lease, deadline, principal["credential_id"], run["id"]))
            evidence = self._prior(db, run["id"])
            return {**self._status(self._run(db, run["id"])), "lease": lease, "lease_until": deadline,
                    "bundle": json.loads(run["payload"])["bundle"], "prior_evidence": evidence}

    @staticmethod
    def _prior(db, run_id):
        rows = db.execute("SELECT stage,result FROM results WHERE run=? ORDER BY id", (run_id,)).fetchall()
        result = {}
        for row in rows:
            item = json.loads(row["result"])
            if item["status"] == "succeeded":
                result[row["stage"]] = item["evidence"]
        return result

    def _lease(self, db, principal, run_id, lease):
        project = self._auth(db, principal, "worker")
        run = self._run(db, run_id)
        if run["project"] != project["id"]:
            raise HarnessError("unauthorized")
        if (project["version"] != run["version"] or run["status"] != "claimed"
                or run["credential"] != principal["credential_id"] or not isinstance(lease, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{20,200}", lease)
                or not secrets.compare_digest(run["lease"] or "", lease)
                or run["lease_until"] <= time.time() or run["stage"] not in principal["capabilities"]):
            raise HarnessError("stale_lease")
        # Pausing prevents new work, but permits recording already-issued outcomes.
        return run

    @staticmethod
    def _artifact(db, run_id, name):
        row = db.execute("SELECT name,sha256,bytes FROM artifacts WHERE run=? AND name=?", (run_id, name)).fetchone()
        return dict(row) if row else None

    def put_artifact(self, principal, run_id, lease, name, data: bytes) -> dict:
        if type(data) is not bytes or not 0 < len(data) <= MAX_ARTIFACT_BYTES:
            raise HarnessError("artifact_size")
        if not isinstance(name, str) or name not in ("place.rbxlx", "preview.png", "recording.mp4", "playtest.json"):
            raise HarnessError("artifact_name")
        with self._tx() as db:
            run = self._lease(db, principal, run_id, lease)
            allowed = {"build": {"place.rbxlx"}, "playtest": {"preview.png", "recording.mp4", "playtest.json"},
                       "stream": {"preview.png", "recording.mp4", "playtest.json"}}
            if name not in allowed.get(run["stage"], set()):
                raise HarnessError("artifact_stage")
            metadata = {"name": name, "sha256": _hash(data), "bytes": len(data)}
            prior = self._artifact(db, run_id, name)
            if prior:
                if prior != metadata:
                    raise HarnessError("artifact_immutable")
                return prior
            total = db.execute("SELECT coalesce(sum(bytes),0) FROM artifacts WHERE run=?", (run_id,)).fetchone()[0]
            if total + len(data) > MAX_RUN_BYTES:
                raise HarnessError("artifact_total_size")
            db.execute("INSERT INTO artifacts(run,name,sha256,bytes,data) VALUES(?,?,?,?,?)",
                       (run_id, name, metadata["sha256"], len(data), data))
            return metadata

    def get_artifact(self, principal, run_id, name) -> bytes:
        if not isinstance(name, str) or name not in ("place.rbxlx", "preview.png", "recording.mp4", "playtest.json"):
            raise HarnessError("artifact_name")
        with self._tx() as db:
            project = self._auth(db, principal, "worker")
            run = self._run(db, run_id)
            if run["project"] != project["id"] or not run["approved"] or run["version"] != project["version"]:
                raise HarnessError("unauthorized")
            row = db.execute("SELECT data,sha256,bytes FROM artifacts WHERE run=? AND name=?", (run_id, name)).fetchone()
            if row is None:
                raise HarnessError("artifact_missing")
            data = bytes(row["data"])
            if len(data) != row["bytes"] or _hash(data) != row["sha256"]:
                raise HarnessError("artifact_integrity")
            return data

    def _validate_evidence(self, db, run, result):
        if result.status != "succeeded":
            return
        e = result.evidence
        stage = run["stage"]
        if stage in ("playtest", "private_publish", "release", "stream"):
            if (any(e.get(k) not in (None, False) for k in ("synthetic", "simulated", "dry_run"))
                    or any(word in str(e.get("backend", "")).lower()
                           for word in ("synthetic", "mock", "fake", "fixture", "simulat"))):
                raise HarnessError("remote_evidence_required")
        artifact = self._artifact(db, run["id"], "place.rbxlx")
        if artifact is None:
            raise HarnessError("build_artifact_required")
        if stage == "build":
            if _json(e.get("artifact")) != _json(artifact) or e.get("backend") != "rojo":
                raise HarnessError("build_evidence_required")
            return
        prior = self._prior(db, run["id"])
        if ("build" not in prior or prior["build"].get("artifact") != artifact
                or e.get("artifact_sha256") != artifact["sha256"]):
            raise HarnessError("artifact_evidence_mismatch")
        if stage == "inspect":
            if (e.get("structural_verified") is not True or e.get("gameplay_verified") is not False
                    or not isinstance(e.get("report"), dict)):
                raise HarnessError("inspect_evidence_required")
            return
        if "inspect" not in prior:
            raise HarnessError("inspection_required")
        if stage == "playtest":
            preview = self._artifact(db, run["id"], "preview.png")
            checks = e.get("checks")
            if (e.get("engine_verified") is not True or not self._concrete(e.get("backend"))
                    or not isinstance(checks, list) or not 1 <= len(checks) <= 64 or preview is None
                    or _json(e.get("preview")) != _json(preview)):
                raise HarnessError("playtest_evidence_required")
            names = set()
            for check in checks:
                if (not isinstance(check, dict) or set(check) != {"name", "passed"}
                        or not isinstance(check["name"], str)
                        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", check["name"])
                        or check["name"] in names or check["passed"] is not True):
                    raise HarnessError("playtest_evidence_required")
                names.add(check["name"])
            if "recording" in e:
                recording = self._artifact(db, run["id"], "recording.mp4")
                if recording is None or _json(e["recording"]) != _json(recording):
                    raise HarnessError("playtest_evidence_required")
            return
        if stage in ("release", "stream"):
            play = prior.get("playtest", {})
            if play.get("engine_verified") is not True or play.get("artifact_sha256") != artifact["sha256"]:
                raise HarnessError("playtest_required")

        if stage in ("private_publish", "release"):
            place = e.get("place_id")
            if (type(place) not in (str, int) or not re.fullmatch(r"[1-9][0-9]{0,29}", str(place))
                    or not self._concrete(e.get("revision_id")) or e.get("published") is not True
                    or e.get("operation_verified") is not True):
                raise HarnessError("publish_evidence_required")
        elif stage == "stream":
            duration = e.get("duration_seconds")
            recording = self._artifact(db, run["id"], "recording.mp4")
            if (not self._concrete(e.get("backend")) or not self._concrete(e.get("stream_id"))
                    or e.get("delivery_verified") is not True or e.get("preview_reviewed") is not True
                    or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0
                    or self._artifact(db, run["id"], "preview.png") is None
                    or recording is None or _json(prior["playtest"].get("recording")) != _json(recording)):
                raise HarnessError("stream_evidence_required")

    @staticmethod
    def _concrete(value):
        return ((type(value) is int and value > 0) or
                (isinstance(value, str) and 0 < len(value) <= 300 and bool(value.strip())
                 and not any(ord(c) < 32 for c in value)))

    def _finish(self, db, run, result, *, lease=None, credential=None):
        self._validate_evidence(db, run, result)
        db.execute("INSERT INTO results(run,stage,lease,credential,result,created) VALUES(?,?,?,?,?,?)",
                   (run["id"], run["stage"], lease, credential, _json(result.model_dump()), time.time()))
        status, stage = result.status, run["stage"]
        project = self._project(db, run["project"])
        if run["version"] != project["version"] and status != "uncertain":
            status = "cancelled"
        elif status == "succeeded":
            policy = self._policy(project)
            index = policy.stages.index(stage) + 1
            status = "completed" if index == len(policy.stages) else "ready"
            if status == "ready":
                stage = policy.stages[index]
        db.execute("UPDATE runs SET status=?,stage=?,lease=NULL,lease_until=NULL,credential=NULL WHERE id=?",
                   (status, stage, run["id"]))
        return self._status(self._run(db, run["id"]))

    def complete(self, principal, run_id, lease, result: StageResult) -> dict:
        result = _model(StageResult, result)
        with self._tx() as db:
            project = self._auth(db, principal, "worker")
            run = self._run(db, run_id)
            if run["project"] != project["id"] or run["version"] != project["version"]:
                raise HarnessError("unauthorized")
            if not isinstance(lease, str):
                raise HarnessError("stale_lease")
            prior = db.execute("SELECT result FROM results WHERE run=? AND lease=? AND credential=?",
                               (run_id, lease, principal["credential_id"])).fetchone()
            if prior:
                if prior["result"] != _json(result.model_dump()):
                    raise HarnessError("completion_conflict")
                return self._status(run)
            run = self._lease(db, principal, run_id, lease)
            return self._finish(db, run, result, lease=lease, credential=principal["credential_id"])

    def runs(self, project_id) -> list[dict]:
        with self._tx() as db:
            self._project(db, project_id)
            self._recover(db, project_id)
            return [self._status(r) for r in db.execute("SELECT * FROM runs WHERE project=? ORDER BY created,id", (project_id,))]

    def retry(self, run_id) -> dict:
        with self._tx() as db:
            run = self._run(db, run_id)
            project = self._project(db, run["project"])
            if project["paused"] or project["version"] != run["version"]:
                raise HarnessError("inactive_run")
            if run["status"] not in ("blocked", "failed"):
                raise HarnessError("retry_requires_blocked_or_failed")
            # Incomplete capture/build uploads are provisional until their stage
            # succeeds. Explicit operator retry may discard ONLY those outputs;
            # never alter artifacts referenced by an accepted successful stage.
            prior = self._prior(db, run_id)
            if run["stage"] == "build" and "build" not in prior:
                db.execute("DELETE FROM artifacts WHERE run=? AND name='place.rbxlx'", (run_id,))
            elif run["stage"] == "playtest" and "playtest" not in prior:
                db.execute("DELETE FROM artifacts WHERE run=? AND name IN ('preview.png','recording.mp4','playtest.json')",
                           (run_id,))
            db.execute("UPDATE runs SET status='ready' WHERE id=?", (run_id,))
            return self._status(self._run(db, run_id))

    def reconcile(self, run_id, result: StageResult) -> dict:
        result = _model(StageResult, result)
        with self._tx() as db:
            run = self._run(db, run_id)
            self._recover(db, run["project"])
            run = self._run(db, run_id)
            if run["status"] != "uncertain":
                raise HarnessError("reconcile_requires_uncertain")
            return self._finish(db, run, result)

    def pause(self, project_id, paused=True):
        if type(paused) is not bool:
            raise HarnessError("invalid_pause")
        with self._tx() as db:
            self._project(db, project_id)
            db.execute("UPDATE projects SET paused=? WHERE id=?", (int(paused), project_id))
        return {"project_id": project_id, "paused": paused}

    def revoke(self, project_id):
        with self._tx() as db:
            self._project(db, project_id)
            db.execute("UPDATE projects SET version=version+1,paused=1 WHERE id=?", (project_id,))
            db.execute("UPDATE credentials SET active=0 WHERE project=?", (project_id,))
            db.execute("UPDATE runs SET status=CASE WHEN status='claimed' THEN 'uncertain' ELSE 'cancelled' END "
                       "WHERE project=? AND status IN ('pending_review','ready','claimed','blocked','failed')", (project_id,))
            return {"project_id": project_id, "version": self._project(db, project_id)["version"], "paused": True}

    def _budget(self, db, project):
        policy = self._policy(project)
        today = db.execute("SELECT coalesce(sum(actual_tokens),0),coalesce(sum(actual_micro_usd),0),"
                           "coalesce(sum(CASE WHEN actual_tokens IS NULL THEN tokens ELSE 0 END),0),"
                           "coalesce(sum(CASE WHEN actual_micro_usd IS NULL THEN micro_usd ELSE 0 END),0) "
                           "FROM reservations WHERE project=? AND day=?", (project["id"], _day())).fetchone()
        outstanding = db.execute("SELECT coalesce(sum(micro_usd),0) FROM reservations WHERE project=? AND actual_micro_usd IS NULL",
                                 (project["id"],)).fetchone()[0]
        available = max(0, project["balance"] - outstanding) if not project["debt"] else 0
        cycles_today = db.execute("SELECT count(*) FROM runs WHERE project=? AND day=?", (project["id"], _day())).fetchone()[0]
        return {"day": _day(), "daily_tokens": policy.daily_tokens, "daily_micro_usd": policy.daily_micro_usd,
                "cycles_today": cycles_today, "remaining_cycles": max(0, policy.max_cycles_per_day - cycles_today),
                "used_tokens": today[0], "used_micro_usd": today[1], "reserved_tokens": today[2],
                "reserved_micro_usd": today[3], "outstanding_micro_usd": outstanding,
                "balance_micro_usd": project["balance"], "debt_micro_usd": project["debt"],
                "available_micro_usd": min(available, max(0, policy.daily_micro_usd - today[1] - today[3])),
                "available_tokens": max(0, policy.daily_tokens - today[0] - today[2]),
                "external_compute": "external/unmetered", "paused": bool(project["paused"])}

    def budget(self, project_id) -> dict:
        with self._tx() as db:
            return self._budget(db, self._project(db, project_id))

    def reserve(self, project_id, request_id, tokens, micro_usd) -> str:
        _identifier(request_id)
        _integer(tokens)
        _integer(micro_usd)
        with self._tx() as db:
            project = self._project(db, project_id)
            prior = db.execute("SELECT * FROM reservations WHERE project=? AND request_id=?", (project_id, request_id)).fetchone()
            if prior:
                if prior["tokens"] != tokens or prior["micro_usd"] != micro_usd:
                    raise HarnessError("reservation_conflict")
                return prior["id"]
            if project["paused"] or project["debt"]:
                raise HarnessError("project_paused")
            budget = self._budget(db, project)
            if tokens > budget["available_tokens"] or micro_usd > budget["available_micro_usd"]:
                raise HarnessError("budget_exceeded")
            identity = secrets.token_hex(16)
            db.execute("INSERT INTO reservations(id,project,request_id,day,tokens,micro_usd) VALUES(?,?,?,?,?,?)",
                       (identity, project_id, request_id, _day(), tokens, micro_usd))
            return identity

    @staticmethod
    def _debit(db, project_id, amount):
        row = db.execute("SELECT balance,debt FROM projects WHERE id=?", (project_id,)).fetchone()
        balance = max(0, row["balance"] - amount)
        debt = row["debt"] + max(0, amount - row["balance"])
        db.execute("UPDATE projects SET balance=?,debt=? WHERE id=?", (balance, debt, project_id))

    def settle(self, reservation_id, tokens=None, micro_usd=None) -> dict:
        if tokens is not None:
            _integer(tokens)
        if micro_usd is not None:
            _integer(micro_usd)
        _identifier(reservation_id)
        with self._tx() as db:
            row = db.execute("SELECT * FROM reservations WHERE id=?", (reservation_id,)).fetchone()
            if row is None:
                raise HarnessError("unknown_reservation")
            actual_tokens = row["tokens"] if tokens is None else tokens
            actual_money = row["micro_usd"] if micro_usd is None else micro_usd
            uncertain = tokens is None or micro_usd is None
            if row["actual_tokens"] is not None:
                # No arguments means replay existing settlement, never rewrite it.
                if ((tokens is not None and tokens != row["actual_tokens"]) or
                        (micro_usd is not None and micro_usd != row["actual_micro_usd"])):
                    raise HarnessError("settlement_conflict")
                actual_tokens, actual_money, uncertain = row["actual_tokens"], row["actual_micro_usd"], bool(row["uncertain"])
            else:
                db.execute("UPDATE reservations SET actual_tokens=?,actual_micro_usd=?,uncertain=? WHERE id=?",
                           (actual_tokens, actual_money, int(uncertain), reservation_id))
                self._debit(db, row["project"], actual_money)
                if actual_tokens > row["tokens"] or actual_money > row["micro_usd"]:
                    db.execute("UPDATE projects SET paused=1 WHERE id=?", (row["project"],))
            return {"reservation_id": reservation_id, "tokens": actual_tokens, "micro_usd": actual_money,
                    "uncertain": bool(uncertain), "over_reservation": actual_tokens > row["tokens"] or actual_money > row["micro_usd"]}

    def record_settlement(self, project_id, settlement: Settlement) -> dict:
        settlement = _model(Settlement, settlement)
        with self._tx() as db:
            self._project(db, project_id)
            row = db.execute("SELECT * FROM receipts WHERE source=? AND receipt_id=?",
                             (settlement.source, settlement.receipt_id)).fetchone()
            if row:
                if row["project"] != project_id or row["amount"] != settlement.amount_micro_usd:
                    raise HarnessError("receipt_conflict")
                if row["status"] == settlement.status:
                    if row["evidence"] != settlement.evidence_reference:
                        raise HarnessError("receipt_conflict")
                    return {"source": settlement.source, "receipt_id": settlement.receipt_id, "status": row["status"],
                            "amount_micro_usd": row["amount"]}
                if (row["status"], settlement.status) not in {("pending", "settled"), ("pending", "reversed"), ("settled", "reversed")}:
                    raise HarnessError("receipt_transition")
                if settlement.status == "reversed" and row["allocated"] is not None:
                    self._debit(db, project_id, row["allocated"])
                    db.execute("UPDATE projects SET paused=1 WHERE id=?", (project_id,))
                db.execute("UPDATE receipts SET status=?,evidence=? WHERE source=? AND receipt_id=?",
                           (settlement.status, settlement.evidence_reference, settlement.source, settlement.receipt_id))
            else:
                db.execute("INSERT INTO receipts(source,receipt_id,project,amount,status,evidence) VALUES(?,?,?,?,?,?)",
                           (settlement.source, settlement.receipt_id, project_id, settlement.amount_micro_usd,
                            settlement.status, settlement.evidence_reference))
            db.execute("INSERT INTO receipt_history(source,receipt_id,status,evidence,created) VALUES(?,?,?,?,?)",
                       (settlement.source, settlement.receipt_id, settlement.status, settlement.evidence_reference, time.time()))
            return {"source": settlement.source, "receipt_id": settlement.receipt_id, "status": settlement.status,
                    "amount_micro_usd": settlement.amount_micro_usd}

    def allocate(self, project_id, source, receipt_id, amount_micro_usd) -> dict:
        _identifier(source)
        _identifier(receipt_id)
        _integer(amount_micro_usd, 1)
        with self._tx() as db:
            project = self._project(db, project_id)
            row = db.execute("SELECT * FROM receipts WHERE source=? AND receipt_id=?", (source, receipt_id)).fetchone()
            if row is None or row["project"] != project_id or row["status"] != "settled":
                raise HarnessError("settled_receipt_required")
            if row["allocated"] is not None:
                if row["allocated"] != amount_micro_usd:
                    raise HarnessError("allocation_conflict")
            else:
                if amount_micro_usd > row["amount"]:
                    raise HarnessError("allocation_exceeds_receipt")
                debt_payment = min(project["debt"], amount_micro_usd)
                db.execute("UPDATE projects SET debt=debt-?,balance=balance+? WHERE id=?",
                           (debt_payment, amount_micro_usd - debt_payment, project_id))
                db.execute("UPDATE receipts SET allocated=? WHERE source=? AND receipt_id=?", (amount_micro_usd, source, receipt_id))
            return {"project_id": project_id, "source": source, "receipt_id": receipt_id,
                    "allocated_micro_usd": amount_micro_usd}
