"""Proposed admin API payloads. Never accept an actor or effective permissions as input."""

from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.policies.admin import Permission, Role
from app.schemas.directory import DirectoryUser
from app.schemas.moderation import Version

Status = Literal["active", "suspended"]
Reason = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
    ),
]
Action = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")
]
Outcome = Literal["allowed", "denied", "missing", "invalid", "conflict"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StatusChange(Contract):
    version: Version = Field(
        description="Current account access_version, independent of the profile version."
    )
    reason: Reason = Field(
        description="Trim whitespace and reject blank reasons. Omit sensitive details."
    )


class RoleChange(StatusChange):
    role: Role


class AccessResult(Contract):
    status: Status
    access_version: Version


class RolesResult(AccessResult):
    roles: frozenset[Role]


class AdminMe(Contract):
    id: UUID
    status: Literal["active"]
    permissions: frozenset[Permission]
    mfa_remaining_seconds: int = Field(
        ge=1,
        description="Seconds until the current signed factor age first exceeds policy.",
    )


class AccountDetail(DirectoryUser):
    model_config = ConfigDict(extra="forbid")
    status: Status
    access_version: Version
    allowed_actions: frozenset[Permission]


class OwnerAccountDetail(AccountDetail):
    """Only the owner projection contains staff role names."""

    roles: frozenset[Role]


class AuditFilters(Contract):
    actor_account_id: UUID | None = None
    target_id: UUID | None = None
    action: Action | None = None
    outcome: Outcome | None = None
    request_id: UUID | None = None
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def valid_interval(self):
        if self.start and self.end and self.start >= self.end:
            raise ValueError("Expected start before end")
        if self.start and self.end and self.end - self.start > timedelta(days=31):
            raise ValueError("Maximum audit interval is 31 days")
        return self


class AuditSummary(Contract):
    id: UUID
    created_at: AwareDatetime
    actor_account_id: UUID | None
    target_id: UUID | None
    request_id: UUID | None
    action: Action | None
    outcome: Outcome | None
    read_event_id: UUID | None
    legacy_event: str | None = None


class AuditDetail(AuditSummary):
    reason: Reason | None
    previous_status: Status | None
    new_status: Status | None
    affected_role: Role | None


class AuditPage(Contract):
    items: list[AuditSummary] = Field(max_length=100)
    next_cursor: str | None
    has_more: bool


class ErrorCode(StrEnum):
    INVALID_SESSION = "INVALID_SESSION"
    MFA_REQUIRED = "MFA_REQUIRED"
    ACCESS_DENIED = "ACCESS_DENIED"
    NOT_FOUND = "NOT_FOUND"
    ACCESS_CONFLICT = "ACCESS_CONFLICT"
    INVALID_REQUEST = "INVALID_REQUEST"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"


class ErrorInfo(Contract):
    code: ErrorCode
    message: str


class AdminError(Contract):
    error: ErrorInfo
    request_id: UUID
