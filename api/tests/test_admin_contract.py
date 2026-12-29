import json

import pytest
from fastapi.openapi.models import OpenAPI
from pydantic import ValidationError

from app.main import app
from app.policies.admin import Permission
from app.policies.routes import LIVE, PLANNED, Scope
from app.schemas.admin_controls import (
    AccountDetail,
    AuditFilters,
    AuditSummary,
    RoleChange,
    StatusChange,
)
from checks.admin_contract import OUTPUT, document


def test_inventory_matches_live_api():
    operations = {
        (method.upper(), path): op
        for path, methods in app.openapi()["paths"].items()
        for method, op in methods.items()
    }
    assert operations.keys() == LIVE.keys()
    assert not operations.keys() & PLANNED.keys()
    for key, op in operations.items():
        if key in {("GET", "/healthz"), ("GET", "/readyz")}:
            assert LIVE[key] == Scope.PUBLIC
        else:
            assert LIVE[key] != Scope.PUBLIC and op["security"] == [{"HTTPBearer": []}]
        assert isinstance(LIVE[key], Permission) == key[1].startswith("/v1/admin/")
    assert {
        p for p in [*LIVE.values(), *PLANNED.values()] if isinstance(p, Permission)
    } == set(Permission)


def test_contract_is_current_and_resolves():
    spec = json.loads(OUTPUT.read_text())
    OpenAPI.model_validate(spec)
    assert spec == document()

    def visit(value):
        if isinstance(value, dict):
            if "$ref" in value:
                target = spec
                for part in value["$ref"].removeprefix("#/").split("/"):
                    target = target[part]
            for item in value.values():
                visit(item)
        if isinstance(value, list):
            for item in value:
                visit(item)

    visit(spec)
    assert spec["security"] == [{"HTTPBearer": []}]
    seen = set()
    for path, ops in spec["paths"].items():
        for verb, op in ops.items():
            key = verb.upper(), path
            seen.add(key)
            assert op["x-permission"] == (LIVE | PLANNED)[key].value
            assert {"200", "401", "403", "503"} <= op["responses"].keys()
            if verb == "post":
                assert {"409", "422"} <= op["responses"].keys()
                assert op["requestBody"]["required"]
    assert seen == set(PLANNED) | {
        ("GET", "/v1/admin/audit"),
        ("GET", "/v1/admin/audit/{event_id}"),
        ("POST", "/v1/admin/users/{account_id}/roles/grant"),
        ("POST", "/v1/admin/users/{account_id}/roles/revoke"),
        ("POST", "/v1/admin/users/{account_id}/suspend"),
        ("POST", "/v1/admin/users/{account_id}/restore"),
        ("GET", "/v1/admin/me"),
        ("GET", "/v1/admin/users/{account_id}"),
    }


@pytest.mark.parametrize(
    "override",
    [
        {"version": True},
        {"version": 0},
        {"version": 2**31},
        {"version": "2"},
        {"version": 1.0},
        {"reason": "  "},
        {"reason": "a" * 501},
        {"reason": "a\x00b"},
        {"reason": None},
        {"actor": "fake"},
        {"permissions": ["roles.grant"]},
        {"status": "active"},
        {"target_id": "other"},
    ],
)
def test_strict_writes(override):
    with pytest.raises(ValidationError):
        StatusChange.model_validate({"version": 2, "reason": "OK"} | override)


def test_role_and_response_limits():
    valid = {"version": 1, "reason": "  case 37  "}
    assert RoleChange(**valid, role="owner").reason == "case 37"
    for role in ("root", "member", "OWNER", None):
        with pytest.raises(ValidationError):
            RoleChange(**valid, role=role)
    with pytest.raises(ValidationError):
        StatusChange(**valid, role="owner")
    assert (
        not {"roles", "subject", "avatar_key", "bio", "date_of_birth"}
        & AccountDetail.model_fields.keys()
    )
    assert not {"subject", "reason", "token"} & AuditSummary.model_fields.keys()


def test_audit_filters():
    assert (
        AuditFilters(
            limit="100", start="2026-04-01T00:00:00Z", end="2026-04-02T00:00:00Z"
        ).limit
        == 100
    )
    for invalid in [
        {"limit": 101},
        {"cursor": ""},
        {"start": "2026-04-01T00:00:00"},
        {"end": "2026-04-01T00:00:00Z", "start": "2026-04-02T00:00:00Z"},
        {"actor_account_id": "invalid"},
        {"unknown": "x"},
    ]:
        with pytest.raises(ValidationError):
            AuditFilters(**invalid)


def test_route_permissions_against_reviewed_matrix():
    # A route can retain bearer auth yet silently acquire the wrong permission.
    expected = {
        "GET /me": "admin.read",
        "GET /users": "users.read",
        "GET /users/stats": "users.read",
        "GET /users/{account_id}": "users.read",
        "GET /users/{account_id}/picture/status": "pictures.status",
        "POST /users/{account_id}/picture/removal": "pictures.remove",
        "POST /users/{account_id}/suspend": "users.suspend",
        "POST /users/{account_id}/restore": "users.restore",
        "POST /users/{account_id}/roles/grant": "roles.grant",
        "POST /users/{account_id}/roles/revoke": "roles.revoke",
        "GET /audit": "audit.read",
        "GET /audit/{event_id}": "audit.read",
    }
    actual = {
        f"{verb} {path.removeprefix('/v1/admin')}": permission.value
        for (verb, path), permission in (LIVE | PLANNED).items()
        if path.startswith("/v1/admin/")
    }
    assert actual == expected
    assert LIVE["PUT", "/v1/me"] == Scope.PROVISION
    for key, scope in LIVE.items():
        if (
            key[1].startswith("/v1/")
            and not key[1].startswith("/v1/admin/")
            and key != ("PUT", "/v1/me")
        ):
            assert scope == Scope.MEMBER
