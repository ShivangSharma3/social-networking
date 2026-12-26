"""Keep the design document separate from routes the running API can serve."""

import json
from pathlib import Path

from fastapi.openapi.models import OpenAPI

from app.main import app

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "pictures.openapi.json"


def test_picture_contract_references_and_profile_shape():
    spec = json.loads(CONTRACT.read_text())
    OpenAPI.model_validate(spec)

    def check_refs(value):
        if isinstance(value, dict):
            if "$ref" in value:
                assert value["$ref"].startswith("#/")
                target = spec
                for key in value["$ref"][2:].split("/"):
                    target = target[key]
            for child in value.values():
                check_refs(child)
        elif isinstance(value, list):
            for child in value:
                check_refs(child)

    check_refs(spec)
    for path, operations in spec["paths"].items():
        routes = app.openapi()["paths"][path]
        for method, operation in operations.items():
            if method != "parameters":
                assert (
                    routes[method]["responses"].keys() == operation["responses"].keys()
                )
    live = app.openapi()["components"]["schemas"]
    assert spec["components"]["schemas"]["ProfileView"] == live["ProfileView"]
    assert live["ProfileView"]["properties"]["has_picture"]["readOnly"]
    for model in ("ProfileCreate", "ProfileUpdate", "DirectoryUser"):
        assert "has_picture" not in live[model]["properties"]
        assert "avatar_key" not in live[model]["properties"]
