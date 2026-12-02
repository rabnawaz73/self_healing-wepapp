"""Health and application information endpoint tests."""

from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.store import DSQLStore, get_store


client = TestClient(app)


def test_root_returns_the_storefront():
    response = client.get("/")

    assert response.status_code == 200
    assert "<title>CloudRescue</title>" in response.text
    assert '<div class="brand">RAB NAWAZ</div>' in response.text
    assert "text/html" in response.headers["content-type"]


def test_health_returns_healthy():
    config.FORCE_UNHEALTHY = False

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "version": "1.0",
        "service": "CloudRescue",
    }


def test_liveness_does_not_depend_on_dsql(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "")
    app.dependency_overrides[get_store] = DSQLStore
    try:
        response = client.get("/health/live")
    finally:
        app.dependency_overrides.pop(get_store, None)

    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "version": "1.0",
        "service": "CloudRescue",
    }


def test_readiness_route_checks_dsql(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "")
    app.dependency_overrides[get_store] = DSQLStore
    try:
        response = client.get("/health/ready")
    finally:
        app.dependency_overrides.pop(get_store, None)

    assert response.status_code == 503
    assert response.json()["detail"]["status"] == "unhealthy"


def test_health_returns_unhealthy_when_failure_is_forced(monkeypatch):
    monkeypatch.setattr(config, "FORCE_UNHEALTHY", True)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "status": "unhealthy",
        "version": "1.0",
        "service": "CloudRescue",
    }


def test_health_fails_closed_when_dsql_is_not_configured(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "")
    app.dependency_overrides[get_store] = DSQLStore
    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_store, None)

    assert response.status_code == 503
    assert response.json()["detail"]["status"] == "unhealthy"


def test_version_returns_deployed_version():
    response = client.get("/version")

    assert response.status_code == 200
    assert response.json() == {
        "version": "1.0",
        "environment": "production",
    }
