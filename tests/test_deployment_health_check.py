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


def test_health_check_requires_expected_healthy_version(monkeypatch):
    monkeypatch.setattr(
        health_check,
        "urlopen",
        lambda url, timeout: FakeResponse(
            200,
            {"status": "healthy", "version": "release-123"},
        ),
    )

    assert health_check.check_health(
        "https://example.test/",
        "release-123",
        attempts=1,
        interval=0,
    )


def test_health_check_rejects_unhealthy_or_wrong_version(monkeypatch):
    monkeypatch.setattr(
        health_check,
        "urlopen",
        lambda url, timeout: FakeResponse(
            200,
            {"status": "unhealthy", "version": "release-old"},
        ),
    )

    assert not health_check.check_health(
        "https://example.test/",
        "release-new",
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
