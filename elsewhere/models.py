"""Untrusted model output is data, never executable code."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,47}$")]
Coordinate = Annotated[float, Field(ge=-512, le=512, allow_inf_nan=False)]
Dimension = Annotated[float, Field(ge=0.25, le=128, allow_inf_nan=False)]
Channel = Annotated[int, Field(ge=0, le=255, strict=True)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Put(StrictModel):
    type: Literal["put"]
    id: Slug
    position: tuple[Coordinate, Coordinate, Coordinate]
    size: tuple[Dimension, Dimension, Dimension]
    color: tuple[Channel, Channel, Channel]
    material: Literal["Wood", "Slate", "Glass", "Neon", "Grass", "Sand", "SmoothPlastic"] = "Slate"
    shape: Literal["Block", "Ball", "Cylinder"] = "Block"


class Remove(StrictModel):
    type: Literal["remove"]
    id: Slug


class SpawnAgent(StrictModel):
    type: Literal["spawn_agent"]
    id: Slug
    mission: str = Field(min_length=1, max_length=500)


class Visit(StrictModel):
    type: Literal["visit"]
    world_id: Slug


class FoundWorld(StrictModel):
    type: Literal["found_world"]
    id: Slug
    name: str = Field(min_length=1, max_length=80)


Action = Annotated[Put | Remove | SpawnAgent | Visit | FoundWorld, Field(discriminator="type")]


class Decision(StrictModel):
    summary: str = Field(min_length=1, max_length=500)
    memory: str = Field(default="", max_length=4000)
    actions: list[Action] = Field(default_factory=list, max_length=16)


class Submission(StrictModel):
    expected_world_id: Slug
    expected_agent_version: int = Field(ge=0, strict=True)
    request_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    expected_revision: int = Field(ge=0, strict=True)
    decision: Decision


class ResidentRegistration(StrictModel):
    id: Slug
    world_id: Slug = "elsewhere"
    mission: str = Field(min_length=1, max_length=500)


class PublicIdentity(StrictModel):
    display_name: str = Field(min_length=1, max_length=80)
    traits: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=8
    )
    interests: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=8
    )
    commitments: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=8
    )


class PublicResident(StrictModel):
    id: Slug
    world_id: Slug
    mission: str = Field(max_length=500)


class ResidentContext(PublicResident):
    memory: str = Field(max_length=4000)
    version: int = Field(ge=0)
    public_identity: PublicIdentity | None = None


class WorldPart(StrictModel):
    id: Slug
    owner: Slug
    position: tuple[Coordinate, Coordinate, Coordinate]
    size: tuple[Dimension, Dimension, Dimension]
    color: tuple[Channel, Channel, Channel]
    material: Literal["Wood", "Slate", "Glass", "Neon", "Grass", "Sand", "SmoothPlastic"]
    shape: Literal["Block", "Ball", "Cylinder"]


class Snapshot(StrictModel):
    world_id: Slug
    revision: int = Field(ge=0)
    parts: list[WorldPart] = Field(max_length=1000)


class WorldDirectoryEntry(StrictModel):
    id: Slug
    name: str = Field(max_length=80)


class WorldObservation(StrictModel):
    privacy_contract: Literal["isolated-world-v2"]
    self: ResidentContext
    world: Snapshot
    world_directory: list[WorldDirectoryEntry] = Field(max_length=64)
    residents: list[PublicResident] = Field(max_length=64)
    visited_world: Snapshot | None = None


class Credit(StrictModel):
    receipt_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:-]+$")
    amount_usd: float = Field(gt=0, le=10000, allow_inf_nan=False)
    note: str = Field(default="", max_length=300)
