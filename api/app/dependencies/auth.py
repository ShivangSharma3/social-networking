from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import AuthSettings
from app.core.exceptions import InvalidSession
from app.core.security import SessionVerifier

bearer = HTTPBearer(auto_error=False)
settings = AuthSettings.from_env()
verifier = SessionVerifier(settings)


def identity(
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict:
    if not auth:
        raise InvalidSession()
    return verifier.verify(auth.credentials)


CurrentUser = Annotated[dict, Depends(identity)]
