from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import AuthSettings
from app.core.exceptions import InvalidSession
from app.core.limits import account_limit
from app.core.security import SessionVerifier

bearer = HTTPBearer(auto_error=False)
settings = AuthSettings.from_env()
verifier = SessionVerifier(settings)


def identity(
    request: Request,
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict:
    if not auth:
        raise InvalidSession()
    return account_limit(request, verifier.verify(auth.credentials))


def staff_identity(
    request: Request,
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict:
    """Check the issuing app. Services still enforce roles and MFA in PostgreSQL."""
    if not auth:
        raise InvalidSession()
    return account_limit(request, verifier.verify(auth.credentials, admin=True))


StaffIdentity = Annotated[dict, Depends(staff_identity)]
CurrentUser = Annotated[dict, Depends(identity)]
