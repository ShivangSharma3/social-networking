"""Strict account access commands use the reviewed staff error contract."""

from uuid import UUID

from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    AuditEventMissing,
    IdentityUnavailable,
    InvalidCursor,
    InvalidSession,
)
from app.core.request_context import request_id
from app.dependencies.auth import StaffIdentity
from app.policies.admin import AccessConflict
from app.schemas.admin_controls import (
    AccessResult,
    AdminError,
    ErrorCode,
    ErrorInfo,
    RoleChange,
    RolesResult,
    StatusChange,
)
from app.services import account_status, staff_roles

ERRORS = {
    401: (ErrorCode.INVALID_SESSION, "Sign in again."),
    403: (ErrorCode.ACCESS_DENIED, "Access denied."),
    404: (ErrorCode.NOT_FOUND, "Record unavailable."),
    409: (ErrorCode.ACCESS_CONFLICT, "Reload account details and review the change."),
    422: (
        ErrorCode.INVALID_REQUEST,
        "Check the request fields and identifiers.",
    ),
    503: (ErrorCode.SERVICE_UNAVAILABLE, "Service temporarily unavailable."),
}


def error(status: int):
    code, message = ERRORS[status]
    body = AdminError(
        error=ErrorInfo(code=code, message=message), request_id=request_id.get()
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=status)


class AccessRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            try:
                return await original(request)
            except InvalidSession:
                return error(401)
            except AccessDenied:
                return error(403)
            except (AccountMissing, AuditEventMissing):
                return error(404)
            except AccessConflict:
                return error(409)
            except (RequestValidationError, InvalidCursor):
                return error(422)
            except (SQLAlchemyError, IdentityUnavailable):
                return error(503)

        return handle


router = APIRouter(
    prefix="/admin/users",
    tags=["admin"],
    route_class=AccessRoute,
    responses={status: {"model": AdminError} for status in ERRORS},
)


@router.post("/{account_id}/suspend")
def suspend(account_id: UUID, data: StatusChange, user: StaffIdentity) -> AccessResult:
    return account_status.change(user, account_id, data, suspend=True)


@router.post("/{account_id}/restore")
def restore(account_id: UUID, data: StatusChange, user: StaffIdentity) -> AccessResult:
    return account_status.change(user, account_id, data, suspend=False)


@router.post("/{account_id}/roles/grant")
def grant_role(account_id: UUID, data: RoleChange, user: StaffIdentity) -> RolesResult:
    return staff_roles.change(user, account_id, data, grant=True)


@router.post("/{account_id}/roles/revoke")
def revoke_role(account_id: UUID, data: RoleChange, user: StaffIdentity) -> RolesResult:
    return staff_roles.change(user, account_id, data, grant=False)
