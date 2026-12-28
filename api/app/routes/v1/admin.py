from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.dependencies.auth import StaffIdentity
from app.schemas.admin_controls import AccountDetail, AdminMe, OwnerAccountDetail
from app.schemas.directory import DirectoryPage, DirectoryStats, Filters
from app.services import admin_service, directory_service

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/me")
def admin(user: StaffIdentity) -> AdminMe:
    return admin_service.verify_admin(user)


@router.get("/users")
def users(user: StaffIdentity, filters: Annotated[Filters, Query()]) -> DirectoryPage:
    """Newest accounts first. Keep filters fixed when following next_cursor."""
    return directory_service.list_users(user, filters)


@router.get("/users/stats")
def stats(user: StaffIdentity) -> DirectoryStats:
    """Global counts, independent of the current page and search."""
    return directory_service.stats(user)


@router.get("/users/{account_id}")
def detail(account_id: UUID, user: StaffIdentity) -> OwnerAccountDetail | AccountDetail:
    return directory_service.get_user(user, account_id)
