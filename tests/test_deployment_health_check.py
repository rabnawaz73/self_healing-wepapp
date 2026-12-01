import json

from scripts import health_check


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.payload


def mock_responses(monkeypatch, responses):
    def fake_urlopen(url, timeout):
        return FakeResponse(200, responses[url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(health_check, "urlopen", fake_urlopen)


def test_health_check_requires_readiness_version_and_catalog(monkeypatch):
    mock_responses(
        monkeypatch,
        {
            "ready": {
                "status": "healthy",
                "version": "release-123",
                "service": "CloudRescue",
            },
            "version": {"version": "release-123"},
            "products": {
                "count": 1,
                "products": [{"id": 1, "name": "Example", "price": 1.25}],
            },
        },
    )

    assert health_check.check_health(
        "https://example.test/",
        "release-123",
        attempts=1,
        interval=0,
    )


def test_health_check_rejects_unhealthy_readiness(monkeypatch):
    mock_responses(
        monkeypatch,
        {
            "ready": {
                "status": "unhealthy",
                "version": "release-old",
                "service": "CloudRescue",
            },
            "version": {"version": "release-old"},
            "products": {
                "count": 1,
                "products": [{"id": 1, "name": "Example", "price": 1.25}],
            },
        },
    )

    assert not health_check.check_health(
        "https://example.test/",
        "release-new",
        attempts=1,
        interval=0,
    )


def test_health_check_rejects_wrong_version_or_empty_catalog(monkeypatch):
    mock_responses(
        monkeypatch,
        {
            "ready": {
                "status": "healthy",
                "version": "release-123",
                "service": "CloudRescue",
            },
            "version": {"version": "release-123"},
            "products": {"count": 0, "products": []},
        },
    )

    assert not health_check.check_health(
        "https://example.test/",
        "release-123",
        attempts=1,
        interval=0,
    )


def test_health_check_rejects_malformed_catalog(monkeypatch):
    mock_responses(
        monkeypatch,
        {
            "ready": {
                "status": "healthy",
                "version": "release-123",
                "service": "CloudRescue",
            },
            "version": {"version": "release-123"},
            "products": {
                "count": 1,
                "products": [{"id": 1, "name": "Example", "price": "free"}],
            },
        },
    )

    assert not health_check.check_health(
        "https://example.test/",
        "release-123",
        attempts=1,
        interval=0,
    )


def test_health_check_rejects_non_object_payload(monkeypatch):
    monkeypatch.setattr(
        health_check,
        "urlopen",
        lambda url, timeout: FakeResponse(200, ["healthy"]),
    )

    assert not health_check.check_health(
        "https://example.test/",
        "release-new",
        attempts=1,
        interval=0,
    )
