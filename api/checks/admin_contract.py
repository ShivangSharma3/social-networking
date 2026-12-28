"""Generate a staged OpenAPI document without registering routes or opening a DB."""

import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from app.policies.routes import LIVE, PLANNED, USER
from app.schemas.admin_controls import (
    AccessResult,
    AccountDetail,
    AdminError,
    AdminMe,
    AuditDetail,
    AuditFilters,
    AuditPage,
    ErrorCode,
    OwnerAccountDetail,
    RoleChange,
    RolesResult,
    StatusChange,
)

OUTPUT = Path(__file__).resolve().parents[1] / "contracts" / "admin.openapi.json"
OPERATIONS = {
    ("GET", "/v1/admin/me"): ("Show my effective permissions", None, AdminMe),
    ("GET", USER): (
        "Show limited account details. Only owners receive role names.",
        None,
        AccountDetail,
    ),
    ("POST", USER + "/suspend"): (
        "Suspend an active account",
        StatusChange,
        AccessResult,
    ),
    ("POST", USER + "/restore"): (
        "Restore a suspended account with remaining roles",
        StatusChange,
        AccessResult,
    ),
    ("POST", USER + "/roles/grant"): (
        "Grant a role to another active account",
        RoleChange,
        RolesResult,
    ),
    ("POST", USER + "/roles/revoke"): (
        "Revoke a role while preserving an active owner",
        RoleChange,
        RolesResult,
    ),
    ("GET", "/v1/admin/audit"): (
        "List audit events newest first. Keep filters fixed. Start inclusive, end exclusive.",
        None,
        AuditPage,
    ),
    ("GET", "/v1/admin/audit/{event_id}"): (
        "Read a restricted audit event including its reason",
        None,
        AuditDetail,
    ),
}
ERRORS = {
    401: ErrorCode.INVALID_SESSION,
    403: ErrorCode.ACCESS_DENIED,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.ACCESS_CONFLICT,
    422: ErrorCode.INVALID_REQUEST,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


def ref(model):
    return {"$ref": "#/components/schemas/" + model.__name__}


def content(schema):
    return {"content": {"application/json": {"schema": schema}}}


def document():
    models = {AdminError, OwnerAccountDetail}
    for _, body, result in OPERATIONS.values():
        models.add(result)
        if body:
            models.add(body)
    _, definitions = models_json_schema(
        [(m, "validation") for m in sorted(models, key=lambda m: m.__name__)],
        ref_template="#/components/schemas/{model}",
    )
    doc = {
        "openapi": "3.1.0",
        "info": {
            "title": "Admin controls · live and planned operations",
            "version": "4.6",
            "description": "New and changed operations only. Every operation requires active staff, recent MFA and server-side permission checks. Mutations require a trimmed reason and current account access version. Never change your own status or roles. Moderators can act only on members.",
        },
        "security": [{"HTTPBearer": []}],
        "components": {
            "securitySchemes": {
                "HTTPBearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                }
            },
            "schemas": definitions["$defs"],
        },
        "paths": {},
    }
    for key, (summary, body, result) in OPERATIONS.items():
        method, path = key
        permission = PLANNED[key] if key in PLANNED else LIVE[key]
        parameters = [
            {
                "name": name,
                "in": "path",
                "required": True,
                "schema": {"type": "string", "format": "uuid"},
            }
            for name in ("account_id", "event_id")
            if "{" + name + "}" in path
        ]
        if result is AuditPage:
            parameters.extend(
                {"name": name, "in": "query", "required": False, "schema": schema}
                for name, schema in AuditFilters.model_json_schema()[
                    "properties"
                ].items()
            )
        success = (
            {"oneOf": [ref(AccountDetail), ref(OwnerAccountDetail)]}
            if result is AccountDetail
            else ref(result)
        )
        responses = {"200": {"description": "Committed result", **content(success)}}
        for status, code in ERRORS.items():
            if (
                (status == 409 and not body)
                or (status == 404 and "{" not in path)
                or (status == 422 and not parameters)
            ):
                continue
            responses[str(status)] = {
                "description": "ACCESS_DENIED or MFA_REQUIRED"
                if result is AdminMe and status == 403
                else code.value,
                **content(ref(AdminError)),
            }
        op = {
            "summary": summary,
            "x-permission": permission.value,
            "x-stage": "planned"
            if key in PLANNED
            else (
                "live"
                if body in (StatusChange, RoleChange)
                or result in (AuditPage, AuditDetail, AdminMe)
                else "proposed-extension"
            ),
            "parameters": parameters,
            "responses": responses,
        }
        if body:
            op["requestBody"] = {"required": True, **content(ref(body))}
        doc["paths"][path] = {method.lower(): op}
    return doc


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(document(), indent=2, ensure_ascii=False) + "\n")
