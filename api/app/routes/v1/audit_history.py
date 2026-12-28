"""Staff history routes share sanitized, request-correlated errors."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.dependencies.auth import StaffIdentity
from app.routes.v1.account_status import ERRORS, AccessRoute
from app.schemas.admin_controls import AdminError, AuditDetail, AuditFilters, AuditPage
from app.services import audit_history

router = APIRouter(
    prefix="/admin/audit",
    tags=["admin"],
    route_class=AccessRoute,
    responses={status: {"model": AdminError} for status in ERRORS if status != 409},
)


@router.get("")
def history(
    user: StaffIdentity, filters: Annotated[AuditFilters, Query()]
) -> AuditPage:
    """Newest first. At most 31 days per window, start inclusive and end exclusive."""
    return audit_history.list_events(user, filters)


@router.get("/{event_id}")
def event(event_id: UUID, user: StaffIdentity) -> AuditDetail:
    return audit_history.get_event(user, event_id)
