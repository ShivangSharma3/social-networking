from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.dependencies.auth import CurrentUser
from app.schemas.account import AccountView
from app.schemas.directory import DirectoryPage, DirectoryStats, DirectoryUser, Filters
from app.services import admin_service, directory_service

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/me")
def admin(user: CurrentUser) -> AccountView:
    return admin_service.verify_admin(user["sub"], user.get("fva"))


@router.get("/users")
def users(user: CurrentUser, filters: Annotated[Filters, Query()]) -> DirectoryPage:
    """Newest accounts first. Keep filters fixed when following next_cursor."""
    return directory_service.list_users(user, filters)


@router.get("/users/stats")
def stats(user: CurrentUser) -> DirectoryStats:
    """Global counts, independent of the current page and search."""
    return directory_service.stats(user)


@router.get("/users/{account_id}")
def detail(account_id: UUID, user: CurrentUser) -> DirectoryUser:
    return directory_service.get_user(user, account_id)
