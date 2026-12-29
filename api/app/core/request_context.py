"""One server-generated identifier per HTTP request, including sync route workers."""

import logging
from contextvars import ContextVar
from time import monotonic
from uuid import UUID, uuid4

from fastapi import Request

from app.core.operations import elapsed_ms, report_request

REQUEST_HEADER = "X-Request-ID"
request_id: ContextVar[UUID] = ContextVar("request_id")
log = logging.getLogger("uvicorn.error.requests")


async def trace_request(request: Request, call_next):
    start = monotonic()
    uid = uuid4()
    previous = request_id.set(uid)
    try:
        response = await call_next(request)
        response.headers[REQUEST_HEADER] = str(uid)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.scope["scheme"] == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        if request.scope["path"] in ("/healthz", "/readyz"):
            path = request.scope["path"]
        report_request(log, uid, path, response.status_code, elapsed_ms(start))
        return response
    finally:
        request_id.reset(previous)
