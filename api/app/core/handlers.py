from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    AccountSuspended,
    AppError,
    IdentityUnavailable,
    InvalidCursor,
    InvalidPicture,
    InvalidSession,
    MfaRequired,
    PictureTooLarge,
    ProcessingUnavailable,
    ProfileExists,
    ProfileMissing,
    ProfileVersionConflict,
    UnsupportedPicture,
    UsernameTaken,
)
from app.core.request_context import request_id

ERRORS = {
    InvalidCursor: (422, "Invalid pagination cursor"),
    InvalidSession: (401, "Invalid session"),
    IdentityUnavailable: (503, "Identity service unavailable"),
    AccountMissing: (404, "Access denied"),
    ProfileMissing: (404, "Profile not found"),
    AccessDenied: (403, "Access denied"),
}


PICTURE_ERRORS = {
    PictureTooLarge: (
        413,
        "PICTURE_TOO_LARGE",
        "Use up to 5 MiB, 12 million pixels and 16,384 pixels per side.",
    ),
    UnsupportedPicture: (
        415,
        "UNSUPPORTED_MEDIA_TYPE",
        "Choose a JPEG or PNG with a matching content type.",
    ),
    InvalidPicture: (
        422,
        "INVALID_PICTURE_REQUEST",
        "Choose a valid, single-frame JPEG or PNG.",
    ),
    ProcessingUnavailable: (
        503,
        "SERVICE_UNAVAILABLE",
        "Picture processing is temporarily unavailable.",
    ),
}


async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    if isinstance(exc, (MfaRequired, AccountSuspended)):
        code = "MFA_REQUIRED" if isinstance(exc, MfaRequired) else "ACCOUNT_SUSPENDED"
        return JSONResponse(
            status_code=403,
            content={
                "error": {"code": code, "message": "Access denied"},
                "request_id": str(request_id.get()),
            },
        )
    if type(exc) in PICTURE_ERRORS:
        status, code, message = PICTURE_ERRORS[type(exc)]
        return JSONResponse(
            status_code=status, content={"error": {"code": code, "message": message}}
        )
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


async def safe_failures(request: Request, call_next):
    """Catch failures inside CORS so staff can read the support ID on errors."""
    try:
        return await call_next(request)
    except SQLAlchemyError:
        return JSONResponse({"detail": "Service temporarily unavailable"}, 503)
    except Exception:
        # No exception text, query strings, SQL or credentials in public errors.
        return JSONResponse({"detail": "Internal server error"}, 500)
