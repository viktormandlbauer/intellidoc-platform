"""Health check, error format and OpenAPI specification (REQ-AUT-2, NFR-8)."""

from typing import Any

from openapi_spec_validator import validate

from tests.unit.conftest import Api


def test_health_needs_no_authentication(api: Api) -> None:
    response = api.client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unknown_route_uses_error_format(api: Api) -> None:
    response = api.client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": "Not Found."}


def test_wrong_method_uses_error_format(api: Api) -> None:
    response = api.client.delete("/health")

    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"


def test_openapi_specification_is_valid(api: Api) -> None:
    spec = api.client.get("/openapi.json").json()

    validate(spec)
    assert spec["openapi"].startswith("3.")


def test_every_documented_error_uses_the_error_format(api: Api) -> None:
    spec: dict[str, Any] = api.client.get("/openapi.json").json()
    error_ref = "#/components/schemas/ErrorResponse"
    checked = 0

    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            for status, response in operation["responses"].items():
                if status.startswith(("2", "3")):
                    continue
                schema = response["content"]["application/json"]["schema"]
                assert schema == {"$ref": error_ref}, f"{method.upper()} {path} {status}"
                checked += 1

    assert checked > 0
    assert "HTTPValidationError" not in spec["components"]["schemas"]


def test_every_route_except_login_and_health_requires_authentication(api: Api) -> None:
    spec: dict[str, Any] = api.client.get("/openapi.json").json()
    public = {("post", "/auth/token"), ("get", "/health")}

    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            if (method, path) in public:
                assert "security" not in operation, f"{method} {path}"
            else:
                assert operation.get("security"), f"{method} {path}"
                assert "401" in operation["responses"], f"{method} {path}"


def test_swagger_ui_is_served(api: Api) -> None:
    assert api.client.get("/docs").status_code == 200
