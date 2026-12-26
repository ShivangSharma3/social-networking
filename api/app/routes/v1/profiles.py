from fastapi import APIRouter, Depends

from app.dependencies.auth import CurrentUser
from app.dependencies.username_limit import limit_username_checks
from app.schemas.profile import (
    ProfileCreate,
    ProfileUpdate,
    ProfileView,
    Username,
    UsernameAvailability,
)
from app.services import profile_service

router = APIRouter(tags=["profiles"])


@router.post(
    "/me/profile",
    status_code=201,
    responses={
        409: {"description": "USERNAME_TAKEN or PROFILE_EXISTS"},
        404: {"description": "Provision the account with PUT /v1/me first"},
    },
)
def create_profile(data: ProfileCreate, user: CurrentUser) -> ProfileView:
    """Create the signed-in member's private profile once."""
    return profile_service.create_profile(user["sub"], data)


@router.get(
    "/usernames/{username}/availability",
    dependencies=[Depends(limit_username_checks)],
    responses={429: {"description": "Retry after the indicated number of seconds"}},
)
def username_availability(
    username: Username, user: CurrentUser
) -> UsernameAvailability:
    """Check a normalized username without reserving it or revealing the owner."""
    return profile_service.check_username(user["sub"], username)


@router.get(
    "/me/profile", responses={404: {"description": "Account or profile missing"}}
)
def get_profile(user: CurrentUser) -> ProfileView:
    """Retrieve the signed-in member's private profile and its current version."""
    return profile_service.get_profile(user["sub"])


@router.patch(
    "/me/profile",
    responses={
        404: {"description": "Account or profile missing"},
        409: {
            "description": "PROFILE_VERSION_CONFLICT — fetch the latest version and review changes"
        },
    },
)
def update_profile(data: ProfileUpdate, user: CurrentUser) -> ProfileView:
    """Send version plus changed fields. Null clears optional fields. Username is fixed."""
    return profile_service.update_profile(user["sub"], data)
