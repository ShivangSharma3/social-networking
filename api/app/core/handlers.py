from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    AppError,
    IdentityUnavailable,
    InvalidCursor,
    InvalidSession,
    ProfileExists,
    ProfileMissing,
    ProfileVersionConflict,
    UsernameTaken,
)

ERRORS = {
    InvalidCursor: (422, "Invalid pagination cursor"),
    InvalidSession: (401, "Invalid session"),
    IdentityUnavailable: (503, "Identity service unavailable"),
    AccountMissing: (404, "Access denied"),
    ProfileMissing: (404, "Profile not found"),
    AccessDenied: (403, "Access denied"),
}


async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    conflicts = {
        ProfileVersionConflict: (
            "PROFILE_VERSION_CONFLICT",
            "Profile changed. Reload and review your edits before saving again.",
        ),
        UsernameTaken: ("USERNAME_TAKEN", "This username is unavailable."),
        ProfileExists: ("PROFILE_EXISTS", "This account already has a profile."),
    }
    if type(exc) in conflicts:
        code, message = conflicts[type(exc)]
        return JSONResponse(
            status_code=409, content={"error": {"code": code, "message": message}}
        )
    status, detail = ERRORS.get(type(exc), (500, "Internal server error"))
    return JSONResponse(status_code=status, content={"detail": detail})


async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Keep field-level errors useful without reflecting input or validator context."""
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {key: issue[key] for key in ("loc", "type", "msg")}
                for issue in exc.errors()
            ]
        },
    )
