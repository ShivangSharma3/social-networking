from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.core.exceptions import AppError
from app.core.handlers import handle_app_error, handle_validation_error, safe_failures
from app.core.request_context import REQUEST_HEADER, trace_request
from app.dependencies.auth import settings
from app.routes.v1 import (
    account_status,
    accounts,
    admin,
    audit_history,
    pictures,
    profiles,
)

app = FastAPI()
app.add_exception_handler(AppError, handle_app_error)
app.add_exception_handler(RequestValidationError, handle_validation_error)
# Outer trace covers preflight, then CORS wraps even sanitized failures.
app.middleware("http")(safe_failures)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in (settings.origin, settings.admin_origin) if o],
    allow_methods=["GET", "PUT", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization"],
    expose_headers=["Retry-After", REQUEST_HEADER],
)
app.middleware("http")(trace_request)


@app.get("/healthz")
def health():
    return {"ok": True}


app.include_router(accounts.router, prefix="/v1")
app.include_router(admin.router, prefix="/v1")
app.include_router(profiles.router, prefix="/v1")
app.include_router(pictures.router, prefix="/v1")
app.include_router(account_status.router, prefix="/v1")
app.include_router(audit_history.router, prefix="/v1")
