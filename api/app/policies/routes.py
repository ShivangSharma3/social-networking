"""Inventory for review and drift tests. FastAPI does not dispatch through this map."""

from enum import StrEnum
from types import MappingProxyType

from app.policies.admin import Permission


class Scope(StrEnum):
    PUBLIC = "public"
    PROVISION = "verified-subject-provision"
    MEMBER = "active-self"


USER = "/v1/admin/users/{account_id}"
LIVE = MappingProxyType(
    {
        ("GET", "/healthz"): Scope.PUBLIC,
        ("GET", "/readyz"): Scope.PUBLIC,
        ("PUT", "/v1/me"): Scope.PROVISION,
        ("GET", "/v1/me"): Scope.MEMBER,
        ("GET", "/v1/usernames/{username}/availability"): Scope.MEMBER,
        **{(verb, "/v1/me/profile"): Scope.MEMBER for verb in ("GET", "POST", "PATCH")},
        **{
            (verb, "/v1/me/profile/picture"): Scope.MEMBER
            for verb in ("GET", "PUT", "DELETE")
        },
        ("GET", "/v1/admin/me"): Permission.ADMIN_READ,
        ("GET", "/v1/admin/users"): Permission.USERS_READ,
        ("GET", "/v1/admin/users/stats"): Permission.USERS_READ,
        ("POST", USER + "/suspend"): Permission.SUSPEND,
        ("POST", USER + "/restore"): Permission.RESTORE,
        ("POST", USER + "/roles/grant"): Permission.GRANT,
        ("POST", USER + "/roles/revoke"): Permission.REVOKE,
        ("GET", USER): Permission.USERS_READ,
        ("GET", USER + "/picture/status"): Permission.PICTURE_STATUS,
        ("POST", USER + "/picture/removal"): Permission.PICTURE_REMOVE,
        ("GET", "/v1/admin/audit"): Permission.AUDIT_READ,
        ("GET", "/v1/admin/audit/{event_id}"): Permission.AUDIT_READ,
    }
)
PLANNED = MappingProxyType({})
