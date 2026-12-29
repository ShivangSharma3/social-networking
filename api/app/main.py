import os

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import HOSTED, environment
from app.core.exceptions import AppError
from app.core.handlers import handle_app_error, handle_validation_error, safe_failures
from app.core.limits import TrafficError, traffic_error
from app.core.request_context import REQUEST_HEADER, trace_request
from app.core.traffic import TrafficGuard
from app.db.database import engine
from app.dependencies.auth import settings
from app.release_schema import config, head
from app.routes.v1 import (
    account_status,
    accounts,
    admin,
    audit_history,
    pictures,
    profiles,
)
from app.storage import storage_settings

if environment() in HOSTED:
    storage_settings()

app = FastAPI(openapi_url=None if environment() in HOSTED else "/openapi.json")
app.add_exception_handler(TrafficError, traffic_error)
app.add_middleware(TrafficGuard, require_https=environment() in HOSTED)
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


expected_revision = head(config())


@app.get("/readyz")
def ready():
    # The traffic guard already required a successful Redis operation.
    with engine.connect() as conn:
        revisions = conn.scalars(text("SELECT version_num FROM alembic_version")).all()
    if revisions != [expected_revision]:
        return JSONResponse({"ready": False}, status_code=503)
    return {"ready": True, "commit": os.getenv("RENDER_GIT_COMMIT")}


app.include_router(accounts.router, prefix="/v1")
app.include_router(admin.router, prefix="/v1")
app.include_router(profiles.router, prefix="/v1")
app.include_router(pictures.router, prefix="/v1")
app.include_router(account_status.router, prefix="/v1")
app.include_router(audit_history.router, prefix="/v1")
