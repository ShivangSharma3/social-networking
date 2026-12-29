"""Guard HTTP before JSON parsing, token verification and database access."""

import asyncio
from ipaddress import ip_address

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core import limits

MAX_BODY = 32 * 1024
BODY_TIMEOUT = 10


def peer(request):
    # Uvicorn supplies the peer. Don't parse client-provided forwarding headers here.
    try:
        address = ip_address(request.client.host)
        return str(getattr(address, "ipv4_mapped", None) or address)
    except (ValueError, AttributeError):
        return "unknown"


class TrafficGuard:
    def __init__(self, app, require_https=False):
        self.require_https = require_https
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or (
            scope["path"] == "/healthz" and scope["method"] == "GET"
        ):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status)(scope, receive, send)

        if self.require_https and scope["scheme"] != "https":
            return await reject(400, "HTTPS required")

        try:
            await run_in_threadpool(limits.check, "ip", peer(request))
        except limits.TrafficError as exc:
            response = await limits.traffic_error(request, exc)
            return await response(scope, receive, send)

        # The multipart endpoint verifies identity before streaming its own bounded body.
        if scope["path"] == "/v1/me/profile/picture" and request.method == "PUT":
            return await self.app(scope, receive, send)
        lengths = request.headers.getlist("content-length")
        if lengths:
            length = lengths[0]
            if (
                len(lengths) > 1
                or len(length) > 19
                or not length.isascii()
                or not length.isdecimal()
            ):
                return await reject(400, "Invalid request length")
            if int(length) > MAX_BODY:
                return await reject(413, "Request body too large")

        body = bytearray()
        try:
            async with asyncio.timeout(BODY_TIMEOUT):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > MAX_BODY:
                        return await reject(413, "Request body too large")
                    body.extend(chunk)
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            return await reject(408, "Request body timed out")

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
