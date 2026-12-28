"""Authenticate before consuming multipart data. Limit the whole envelope, even chunked."""

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    AppError,
    BadMultipart,
    IdentityUnavailable,
    InvalidPicture,
    InvalidSession,
    PictureNotFound,
    PictureRateLimited,
    PictureTooLarge,
    ProcessingUnavailable,
    ProfileMissing,
    UnsupportedPicture,
)
from app.dependencies.auth import CurrentUser, StaffIdentity
from app.dependencies.pictures import limit_write, store_factory
from app.schemas.moderation import PictureStatus, Removal
from app.schemas.profile import ProfileView
from app.services import moderation, picture_service
from app.services.image_worker import MAX_INPUT
from app.storage.base import PictureStore, StorageError


class InvalidModeration(AppError):
    pass


MAX_BODY = MAX_INPUT + 64 * 1024
ERRORS = {
    InvalidModeration: (
        422,
        "INVALID_PICTURE_REQUEST",
        "Provide a valid version and a reason of 1–500 characters.",
    ),
    BadMultipart: (400, "BAD_MULTIPART", "The upload form could not be parsed."),
    InvalidSession: (401, "INVALID_SESSION", "Sign in again."),
    AccessDenied: (403, "ACCESS_DENIED", "Access denied."),
    AccountMissing: (404, "PROFILE_NOT_FOUND", "Profile not found."),
    ProfileMissing: (404, "PROFILE_NOT_FOUND", "Profile not found."),
    PictureNotFound: (404, "PICTURE_NOT_FOUND", "No picture is available."),
    PictureRateLimited: (429, "RATE_LIMITED", "Wait before trying again."),
}


class PictureRoute(APIRoute):
    """Keep authentication errors consistent here without changing other v1 contracts."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            try:
                return await original(request)
            except (StorageError, SQLAlchemyError, IdentityUnavailable):
                raise ProcessingUnavailable() from None
            except RequestValidationError:
                return JSONResponse(
                    {
                        "error": {
                            "code": "INVALID_PICTURE_REQUEST",
                            "message": "Invalid picture request.",
                        }
                    },
                    status_code=422,
                )
            except AppError as exc:
                if type(exc) not in ERRORS:
                    raise
                status, code, message = ERRORS[type(exc)]
                headers = (
                    {"Retry-After": str(exc.retry_after)}
                    if isinstance(exc, PictureRateLimited)
                    else {}
                )
                return JSONResponse(
                    {"error": {"code": code, "message": message}},
                    status_code=status,
                    headers=headers,
                )

            except Exception as exc:
                logging.getLogger(__name__).error(
                    "Picture operation failed (%s)", type(exc).__name__
                )
                return JSONResponse(
                    {
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "Unable to complete this request.",
                        }
                    },
                    status_code=500,
                )

        return handle


class ErrorDetail(BaseModel):
    code: str
    message: str


class PictureError(BaseModel):
    error: ErrorDetail


def failures(*statuses):
    return {status: {"model": PictureError} for status in statuses}


router = APIRouter(
    route_class=PictureRoute,
    tags=["pictures"],
    responses=failures(401, 403, 404, 500, 503),
)
PATH = "/me/profile/picture"
StoreFactory = Annotated[Callable[[], PictureStore], Depends(store_factory)]
VERSION = {"type": "integer", "minimum": 1, "maximum": 2147483647}
UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "version": VERSION,
                    },
                    "required": ["file", "version"],
                    "additionalProperties": False,
                }
            }
        },
    }
}


def version(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch("[1-9][0-9]{0,9}", value)
        or int(value) > 2147483647
    ):
        raise InvalidPicture()
    return int(value)


async def bounded(request):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise PictureTooLarge()
        yield chunk


class UploadParser(MultiPartParser):
    finished = False

    def on_end(self):
        self.finished = True


async def multipart(request: Request):
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "multipart/form-data"
    ):
        raise UnsupportedPicture()
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch("[0-9]{1,19}", length):
            raise BadMultipart()
        if int(length) > MAX_BODY:
            raise PictureTooLarge()
    parser = UploadParser(
        request.headers, bounded(request), max_files=1, max_fields=1, max_part_size=64
    )
    try:
        async with asyncio.timeout(20):
            form = await parser.parse()
    except MultiPartException as exc:
        if exc.message.startswith(("Too many", "Part exceeded")):
            raise InvalidPicture() from None
        raise BadMultipart() from None
    except (ClientDisconnect, TimeoutError, ValueError, KeyError):
        raise BadMultipart() from None
    if not parser.finished:
        await form.close()
        raise BadMultipart()
    return form


@router.put(
    PATH, openapi_extra=UPLOAD, responses=failures(400, 409, 413, 415, 422, 429)
)
async def upload(
    request: Request, user: CurrentUser, get_store: StoreFactory
) -> ProfileView:
    subject = user["sub"]
    limit_write(subject)
    if request.query_params:
        raise InvalidPicture()
    await run_in_threadpool(picture_service.check_owner, subject)
    form = await multipart(request)
    try:
        file = form.get("file")
        if set(form) != {"file", "version"} or not isinstance(file, UploadFile):
            raise InvalidPicture()
        if file.size is not None and file.size > MAX_INPUT:
            raise PictureTooLarge()
        return await run_in_threadpool(
            picture_service.upload,
            subject,
            version(form["version"]),
            file.file,
            file.content_type,
            await run_in_threadpool(get_store),
        )
    finally:
        await form.close()


@router.get(
    PATH,
    response_class=Response,
    responses={
        200: {
            "content": {
                "image/webp": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
def picture(user: CurrentUser, get_store: StoreFactory) -> Response:
    data = picture_service.read(user["sub"], get_store)
    return Response(
        data, media_type="image/webp", headers={"X-Content-Type-Options": "nosniff"}
    )


@router.delete(
    PATH,
    responses=failures(409, 422, 429),
    openapi_extra={
        "parameters": [
            {"name": "version", "in": "query", "required": True, "schema": VERSION}
        ]
    },
)
def remove(request: Request, user: CurrentUser) -> ProfileView:
    limit_write(user["sub"])
    params = request.query_params
    if len(params.multi_items()) != 1:
        raise InvalidPicture()
    return picture_service.remove(user["sub"], version(params.get("version")))


ADMIN_PATH = "/admin/users/{account_id}/picture"


@router.get(ADMIN_PATH + "/status", responses=failures(422))
def moderation_status(account_id: UUID, user: StaffIdentity) -> PictureStatus:
    return moderation.moderate(user, account_id)


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


@router.post(
    ADMIN_PATH + "/removal",
    responses=failures(409, 415, 422, 429),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": Removal.model_json_schema()}},
        }
    },
)
async def moderate_picture(
    request: Request, account_id: UUID, user: StaffIdentity
) -> PictureStatus:
    limit_write(user["sub"])
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        return JSONResponse(
            {
                "error": {
                    "code": "UNSUPPORTED_MEDIA_TYPE",
                    "message": "Use application/json.",
                }
            },
            status_code=415,
        )
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16384:
            raise InvalidModeration()
        body.extend(chunk)
    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields)
        removal = Removal.model_validate(payload)
    except (ValueError, RecursionError):
        raise InvalidModeration() from None
    return await run_in_threadpool(moderation.moderate, user, account_id, removal)
