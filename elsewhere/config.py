"""Explicit opt-in configuration. Secrets never enter model context."""

from pathlib import Path
from typing import Literal
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ELSEWHERE_", env_file=".env", extra="ignore")
    db_path: Path = Path("data/elsewhere-v2.sqlite3")
    mode: Literal["demo", "bedrock"] = "demo"
    enable_paid: bool = False
    aws_region: str = "us-west-2"
    model_id: str = ""
    # For profile invocation, set the exact underlying foundation-model ID.
    count_model_id: str = ""
    daily_tokens: int = Field(default=10000, ge=1, le=100_000_000)
    daily_usd: float = Field(default=1.0, gt=0, le=10000, allow_inf_nan=False)
    input_usd_per_million: float = Field(default=0, ge=0, le=10000, allow_inf_nan=False)
    output_usd_per_million: float = Field(default=0, ge=0, le=10000, allow_inf_nan=False)
    max_output_tokens: int = Field(default=1600, ge=128, le=8192)
    max_agents: int = Field(default=8, ge=1, le=64)
    max_worlds: int = Field(default=16, ge=1, le=64)
    max_parts_per_world: int = Field(default=256, ge=1, le=1000)
    proposal_ttl_hours: int = Field(default=24, ge=1, le=168)
    max_pending_proposals: int = Field(default=64, ge=1, le=256)
    external_turns_per_day: int = Field(default=100, ge=1, le=100000)
    tick_seconds: int = Field(default=60, ge=5, le=86400)
    admin_token: SecretStr = SecretStr("")
    view_token: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def paid_configuration(self):
        if self.mode == "bedrock":
            if not self.enable_paid:
                raise ValueError("Bedrock requires ELSEWHERE_ENABLE_PAID=true")
            if not self.model_id or min(self.input_usd_per_million, self.output_usd_per_million) <= 0:
                raise ValueError("Bedrock requires model_id and explicit positive current input/output rates")
        for token in (self.admin_token, self.view_token):
            if token.get_secret_value() and len(token.get_secret_value()) < 32:
                raise ValueError("Configured API tokens must have at least 32 characters")
        if self.admin_token.get_secret_value() and self.admin_token == self.view_token:
            raise ValueError("Admin and view tokens must be different")
        return self
