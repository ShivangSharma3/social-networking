from fastapi import APIRouter

from app.dependencies.auth import CurrentUser
from app.schemas.account import AccountView
from app.services import account_service

router = APIRouter(tags=["accounts"])


@router.put("/me")
def provision(user: CurrentUser) -> AccountView:
    return account_service.provision_account(user["sub"])


@router.get("/me")
def me(user: CurrentUser) -> AccountView:
    return account_service.get_account(user["sub"])
