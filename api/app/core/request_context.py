"""One server-generated identifier per HTTP request, including sync route workers."""

import logging
from contextvars import ContextVar
from uuid import UUID, uuid4

from fastapi import Request

REQUEST_HEADER = "X-Request-ID"
request_id: ContextVar[UUID] = ContextVar("request_id")
log = logging.getLogger("uvicorn.error.requests")


async def trace_request(request: Request, call_next):
    uid = uuid4()
    previous = request_id.set(uid)
    try:
        response = await call_next(request)
        response.headers[REQUEST_HEADER] = str(uid)
        response.headers["Cache-Control"] = "private, no-store"
        route = request.scope.get("route")
        status = response.status_code
        log.log(
            logging.ERROR if status >= 500 else logging.INFO,
            "request_id=%s route=%s status=%d",
            uid,
            getattr(route, "path", "unmatched"),
            status,
        )
        return response
    finally:
        request_id.reset(previous)
