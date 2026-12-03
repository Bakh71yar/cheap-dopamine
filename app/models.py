from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Minute = Annotated[int, Field(ge=0, le=1440)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Period = Literal["any", "morning", "afternoon", "evening"]
PERIODS = {"morning": (0, 720), "afternoon": (720, 1080), "evening": (1080, 1440)}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Window(StrictModel):
    start: Minute
    end: Minute

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("An end time must be after its start time.")
        return self


class Commitment(Window):
    title: Label


class Goal(StrictModel):
    title: Label
    minutes: Annotated[int, Field(ge=5, le=360)]
    required: bool = True
    period: Period = "any"


def intersects(a: Window, b: Window) -> bool:
    return a.start < b.end and b.start < a.end


def contains(outer: Window, inner: Window) -> bool:
    return outer.start <= inner.start < inner.end <= outer.end


def overlapping(windows: list[Window]) -> bool:
    ordered = sorted(windows, key=lambda span: span.start)
    return any(intersects(a, b) for a, b in zip(ordered, ordered[1:]))


class Profile(StrictModel):
    availability: Annotated[list[Window], Field(min_length=1, max_length=4)]
    commitments: Annotated[list[Commitment], Field(max_length=8)] = Field(default_factory=list)
    goals: Annotated[list[Goal], Field(min_length=1, max_length=8)]
    distraction: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] = ""
    preferences: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ""

    @model_validator(mode="after")
    def consistent(self):
        if overlapping(self.availability):
            raise ValueError("Availability windows overlap.")
        if overlapping(self.commitments):
            raise ValueError("Fixed commitments overlap.")
        if any(not any(contains(w, c) for w in self.availability) for c in self.commitments):
            raise ValueError("Each fixed commitment must be inside one availability window.")
        return self


class Block(Window):
    ref: Annotated[str, StringConstraints(pattern=r"^[gc][1-8]$")]


class Schedule(StrictModel):
    blocks: Annotated[list[Block], Field(max_length=16)]


class PlanRequest(StrictModel):
    profile: Profile
    mode: Literal["local", "ai"] = "local"
    revision: Annotated[int, Field(ge=0, le=20)] = 0


class EditRequest(StrictModel):
    profile: Profile
    schedule: Schedule


class PlanResult(StrictModel):
    schedule: Schedule
    source: Literal["local", "ai", "fallback", "edited"]
    omitted: list[str]
    warnings: list[str] = Field(default_factory=list)
