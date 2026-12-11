from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from openapi_spec_validator.readers import read_from_filename
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from opspilot.main import app

CONTRACT_PATH = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"


@pytest.fixture
def clients() -> Iterator[tuple[TestClient, MagicMock, AsyncMock]]:
    database = MagicMock()
    database.dispose = AsyncMock()
    connection = database.connect.return_value.__aenter__.return_value
    connection.execute = AsyncMock()
    broker = AsyncMock()

    with (
        patch.dict("os.environ", {"POSTGRES_PASSWORD": "local-test-fixture"}),
        patch("opspilot.main.create_database_engine", return_value=database),
        patch("opspilot.main.Redis", return_value=broker),
        TestClient(app) as client,
    ):
        yield client, database, broker

    database.dispose.assert_awaited_once()
    broker.aclose.assert_awaited_once()


def validate_response(body: object, path: str, status_code: int) -> None:
    contract, _ = read_from_filename(str(CONTRACT_PATH))
    schema = contract["paths"][path]["get"]["responses"][str(status_code)]["content"][
        "application/json"
    ]["schema"]
    name = schema["$ref"].rsplit("/", 1)[-1]
    Draft202012Validator(contract["components"]["schemas"][name]).validate(body)


def test_live_does_not_contact_dependencies(
    clients: tuple[TestClient, MagicMock, AsyncMock],
) -> None:
    client, database, broker = clients
    response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "OK"}
    assert response.headers["Cache-Control"] == "no-store"
    assert UUID(response.headers["X-Request-ID"]).version == 4
    validate_response(response.json(), "/health/live", 200)
    database.connect.assert_not_called()
    broker.ping.assert_not_awaited()


def test_ready_contacts_both_dependencies(
    clients: tuple[TestClient, MagicMock, AsyncMock],
) -> None:
    client, database, broker = clients
    broker.ping.return_value = True
    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "OK"}
    validate_response(response.json(), "/health/ready", 200)
    database.connect.return_value.__aenter__.return_value.execute.assert_awaited_once()
    broker.ping.assert_awaited_once()


@pytest.mark.parametrize("unavailable", ["postgres", "redis", "timeout", "no-pong"])
def test_ready_reports_unavailable_without_leaking_dependency_error(
    clients: tuple[TestClient, MagicMock, AsyncMock], unavailable: str
) -> None:
    client, database, broker = clients
    broker.ping.return_value = False
    if unavailable == "postgres":
        database.connect.side_effect = OperationalError(None, None, Exception("fixture secret"))
    elif unavailable == "redis":
        broker.ping.side_effect = RedisConnectionError("fixture secret")
    elif unavailable == "timeout":
        broker.ping.side_effect = TimeoutError("fixture secret")

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "DEPENDENCY_UNAVAILABLE",
            "message": "A required service is unavailable.",
            "request_id": response.headers["X-Request-ID"],
        }
    }
    assert "fixture secret" not in response.text
    validate_response(response.json(), "/health/ready", 503)
