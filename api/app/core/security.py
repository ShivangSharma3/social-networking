import jwt

from app.core.config import AuthSettings
from app.core.exceptions import IdentityUnavailable, InvalidSession


class SessionVerifier:
    """Reuse the JWKS cache across requests to this Clerk instance."""

    def __init__(self, settings: AuthSettings):
        self.settings = settings
        self.keys = jwt.PyJWKClient(
            settings.issuer + "/.well-known/jwks.json", timeout=4
        )

    def verify(self, token: str, *, admin: bool = False) -> dict:
        try:
            claims = jwt.decode(
                token,
                self.keys.get_signing_key_from_jwt(token).key,
                algorithms=["RS256"],
                issuer=self.settings.issuer,
                audience=self.settings.audience,
                options={"require": ["sub", "sid", "exp", "iat", "nbf", "azp"]},
            )
        except jwt.PyJWKClientConnectionError:
            raise IdentityUnavailable() from None
        except (jwt.PyJWTError, TypeError, ValueError):
            raise InvalidSession() from None
        expected = self.settings.admin_origin if admin else self.settings.origin
        if (
            not expected
            or claims["azp"] != expected
            or claims.get("sts") == "pending"
            or not claims["sub"]
            or not claims["sid"]
        ):
            raise InvalidSession()
        return claims
