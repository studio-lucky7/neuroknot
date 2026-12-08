from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from psycopg import OperationalError
from pydantic import BaseModel
import pytest

from backend.http_errors import install_error_handlers


@pytest.fixture
def client():
    app = FastAPI()
    install_error_handlers(app)

    class Body(BaseModel):
        count: int

    @app.post("/validate")
    def validate(body: Body):
        return body

    @app.get("/legacy/{status}")
    def legacy(status: int):
        raise HTTPException(status, "기존 메시지", headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)

    @app.get("/failed")
    def failed():
        raise RuntimeError("private server details")

    @app.get("/busy")
    def busy():
        raise OperationalError("private database details")

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 429])
def test_legacy_error_status_body_and_authentication_header(client, status):
    response = client.get(f"/legacy/{status}")
    assert response.status_code == status
    assert response.json() == {"detail": "기존 메시지"}
    if status == 401:
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_validation_list_has_field_location_without_original_input(client):
    response = client.post("/validate", json={"count": "private user input"})
    assert response.status_code == 422
    issues = response.json()["detail"]
    assert len(issues) == 1
    assert issues[0]["loc"] == ["body", "count"]
    assert issues[0]["type"] == "int_parsing"
    assert "input" not in issues[0] and "ctx" not in issues[0]
    assert "private user input" not in response.text


@pytest.mark.parametrize(("route", "status", "code"), [
    ("/failed", 500, "internal_error"), ("/busy", 503, "retry_request"),
])
def test_server_errors_use_public_detail(client, route, status, code):
    response = client.get(route)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert "private " not in response.text
    if status == 503:
        assert response.headers["Retry-After"] == "1"
