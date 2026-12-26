"""Input and owner-only output for profile creation and editing."""

import re
from datetime import UTC, date, datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)


def normalize_username(value: str) -> str:
    name = value.lower()
    if name in {"admin", "settings", "api", "support"}:
        raise ValueError("This username is reserved")
    return name


Username = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^[a-zA-Z0-9_]{3,30}$"),
    AfterValidator(normalize_username),
]


class ProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    bio: str | None = Field(default=None, max_length=500)
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=100)
    website: HttpUrl | None = None

    @field_validator("*", mode="before")
    @classmethod
    def reject_null_bytes(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Null characters are not allowed")
        return value

    @field_validator("date_of_birth", mode="before")
    @classmethod
    def calendar_date(cls, value):
        if value is not None and (
            not isinstance(value, str)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
        ):
            raise ValueError("Use YYYY-MM-DD")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def reject_future_date(cls, value):
        if value is not None and value > datetime.now(UTC).date():
            raise ValueError("Birth date cannot be in the future")
        return value

    @field_validator("website")
    @classmethod
    def check_website(cls, value):
        if value is not None and (
            value.username or value.password or len(str(value)) > 2048
        ):
            raise ValueError(
                "Use an HTTP(S) URL without credentials, up to 2048 characters"
            )
        return value

    def writable_fields(self) -> dict:
        # Preserve explicit nulls, but never copy the expected version into SET.
        fields = self.model_dump(exclude_unset=True, exclude={"version"})
        if self.website is not None:
            fields["website"] = str(self.website)
        return fields


DisplayName = Annotated[str, Field(min_length=1, max_length=80)]


class ProfileCreate(ProfileFields):
    username: Username
    display_name: DisplayName


class ProfileUpdate(ProfileFields):
    version: int = Field(
        strict=True,
        ge=1,
        le=2147483647,
        description="Version returned by the last GET or save",
    )
    display_name: DisplayName | None = Field(
        default=None, description="May be omitted but cannot be cleared"
    )

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set - {"version"}:
            raise ValueError("Supply at least one editable field")
        if "display_name" in self.model_fields_set and self.display_name is None:
            raise ValueError("Display name cannot be cleared")
        return self


class ProfileView(BaseModel):
    """Only for the owner. Public and directory views need narrower schemas."""

    username: str
    display_name: str
    bio: str | None
    date_of_birth: date | None
    gender: str | None
    location: str | None
    website: str | None
    has_picture: bool = Field(
        description="Whether this profile has a saved picture.",
        json_schema_extra={"readOnly": True},
    )
    version: int
    created_at: datetime
    updated_at: datetime


class UsernameAvailability(BaseModel):
    username: str
    available: bool
