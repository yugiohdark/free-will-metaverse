"""Strict, provider-neutral lifecycle v3 payloads. Private owner context is not a field."""
from __future__ import annotations

from typing import Literal
import json
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

STAGES = ("build", "inspect", "private_publish", "playtest", "release", "stream")
REMOTE_STAGES = frozenset({"private_publish", "release", "stream"})
FAILURE_STATUSES = frozenset({"blocked", "failed", "uncertain"})


class HarnessError(ValueError):
    """Fixed operator-facing error; never embed credentials or supplied code."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProjectPolicy(Strict):
    project_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    charter: str = Field(min_length=1, max_length=2000)
    source_mode: Literal["external", "managed"] = "external"
    stages: list[Literal["build", "inspect", "private_publish", "playtest", "release", "stream"]] = Field(
        default_factory=lambda: ["build", "inspect"], min_length=2, max_length=6)
    daily_tokens: int = Field(default=10000, ge=1, le=100000000)
    daily_micro_usd: int = Field(default=1000000, ge=1, le=10000000000)
    max_pending: int = Field(default=4, ge=1, le=100)
    max_cycles_per_day: int = Field(default=10, ge=1, le=1000)
    # These are workflow grants, not changes to a Roblox experience's audience.
    allow_remote: bool = False
    allow_unattended_managed: bool = False

    @model_validator(mode="after")
    def ordered(self):
        if self.stages[:2] != ["build", "inspect"] or self.stages != [s for s in STAGES if s in self.stages]:
            raise ValueError("Stages must be unique and follow the required build/inspect order")
        if any(s in self.stages for s in ("release", "stream")) and "playtest" not in self.stages:
            raise ValueError("Release/stream requires a playtest stage")
        if any(s in REMOTE_STAGES for s in self.stages) and not self.allow_remote:
            raise ValueError("Remote stages require an explicit operator grant")
        return self


class SourceBundle(Strict):
    project: dict
    files: dict[str, str] = Field(default_factory=dict, max_length=64)
    summary: str = Field(min_length=1, max_length=500)
    notebook: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def bounded(self):
        for name, source in self.files.items():
            if (not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+(?:\.(?:server|client))?\.(?:lua|luau)", name)
                    or any(part in {".", ".."} for part in name.split("/"))
                    or len(source.encode()) > 1024 * 1024 or "\x00" in source):
                raise ValueError("Invalid bounded source filename/content")
        try:
            encoded = json.dumps(self.model_dump(), allow_nan=False).encode()
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Invalid source JSON") from None
        if len(encoded) > 2 * 1024 * 1024:
            raise ValueError("Source bundle exceeds limit")
        return self


class StageResult(Strict):
    status: Literal["succeeded", "blocked", "failed", "uncertain"]
    # Fixed machine-readable code, not raw exception/provider response text.
    code: str = Field(default="ok", pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    evidence: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def bounded(self):
        try:
            raw = json.dumps(self.evidence, allow_nan=False).encode()
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Invalid evidence") from None
        if len(raw) > 16384:
            raise ValueError("Evidence too large")
        return self


class SubmitRequest(Strict):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    expected_version: int = Field(ge=1)
    bundle: SourceBundle


class ClaimRequest(Strict):
    stages: list[Literal["build", "inspect", "private_publish", "playtest", "release", "stream"]] = Field(
        min_length=1, max_length=6)


class CompleteRequest(Strict):
    lease: str = Field(min_length=20, max_length=200)
    result: StageResult


class Settlement(Strict):
    receipt_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    source: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")
    amount_micro_usd: int = Field(gt=0, le=1000000000000)
    status: Literal["pending", "settled", "reversed"]
    evidence_reference: str = Field(min_length=1, max_length=300)
