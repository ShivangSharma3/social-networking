from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    q: str = Field(default="", max_length=80)
    status: Literal["active", "suspended"] | None = None
    profile: Literal["complete", "pending"] | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("q")
    @classmethod
    def check_term(cls, value):
        if "\x00" in value:
            raise ValueError("Invalid search term")
        return value


class DirectoryUser(BaseModel):
    id: UUID
    created_at: datetime
    status: str
    username: str | None
    display_name: str | None
    profile_completed: bool


class DirectoryPage(BaseModel):
    items: list[DirectoryUser]
    next_cursor: str | None
    has_more: bool


class DirectoryStats(BaseModel):
    total: int
    active: int
    completed: int
    pending: int
