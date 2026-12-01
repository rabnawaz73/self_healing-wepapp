import hashlib
import json
import time

import pytest
from botocore.exceptions import ClientError

from recovery import controller


class FakeBody:
    def __init__(self, value):
        self.value = value

    def read(self, limit):
        return self.value[:limit]


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.put_calls = []
        self.get_calls = []

    @staticmethod
    def _etag(body):
        return f'"{hashlib.sha256(body).hexdigest()}"'

    @staticmethod
    def _error(code, status):
        return ClientError(
            {
                "Error": {"Code": code, "Message": "conditional write failed"},
                "ResponseMetadata": {"HTTPStatusCode": status},
            },
            "PutObject",
        )

    def get_object(self, Bucket, Key):
        self.get_calls.append((Bucket, Key))
        try:
            body, etag = self.objects[(Bucket, Key)]
        except KeyError:
            raise self._error("NoSuchKey", 404)
        return {"Body": FakeBody(body), "ETag": etag}

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)
        bucket, key = kwargs["Bucket"], kwargs["Key"]
        current = self.objects.get((bucket, key))
        if kwargs.get("IfNoneMatch") == "*" and current is not None:
            raise self._error("PreconditionFailed", 412)
        if "IfMatch" in kwargs and (
            current is None or current[1] != kwargs["IfMatch"]
        ):
            raise self._error("PreconditionFailed", 412)
        body = kwargs["Body"]
        etag = self._etag(body)
        self.objects[(bucket, key)] = (body, etag)
        return {"ETag": etag}

    def seed(self, state, bucket="lock-bucket", key="recovery-locks/controller-state.json"):
        body = json.dumps(state, separators=(",", ":"), sort_keys=True).encode()
        self.objects[(bucket, key)] = (body, self._etag(body))

    def read_state(self, bucket="lock-bucket", key="recovery-locks/controller-state.json"):
        return json.loads(self.objects[(bucket, key)][0])


class FakePayload:
    def __init__(self, value):
        self.value = value

    def read(self, limit):
        assert limit == controller.MAX_RESPONSE_BYTES + 1
        return json.dumps(self.value).encode()


class FakeLambda:
    def __init__(self, responses):
        self.responses = responses
        self.updated_aliases = []

    def get_alias(self, **kwargs):
        return {
            "FunctionVersion": "8",
            "Description": "last-known-good=7;app=stable",
            "RevisionId": "revision-1",
        }

    def get_function_configuration(self, FunctionName, Qualifier):
        app_version = "candidate" if Qualifier == "8" else "stable"
        return {
            "Environment": {"Variables": {"APP_VERSION": app_version}},
            "LastModified": "2099-01-01T00:00:00.000+0000",
        }

    def invoke(self, FunctionName, Qualifier, InvocationType, Payload):
        event = json.loads(Payload)
        path = event["rawPath"]
        response = self.responses[Qualifier][path]
        return {"Payload": FakePayload(response)}

    def update_alias(self, **kwargs):
        self.updated_aliases.append(kwargs)


class FakeCloudWatch:
    def describe_alarms(self, **kwargs):
        return {"MetricAlarms": [{"StateValue": "ALARM"}]}


class FakeSNS:
    def __init__(self):
        self.messages = []

    def publish(self, **kwargs):
        self.messages.append(kwargs)


def _lambda_response(body, status=200):
    return {"statusCode": status, "body": json.dumps(body)}


def _healthy_responses(version):
    return {
        "/health/live": _lambda_response({"status": "alive", "version": version}),
        "/health/ready": _lambda_response({"status": "healthy", "version": version}),
        "/version": _lambda_response({"version": version}),
        "/products": _lambda_response({"products": [{"id": 1}], "count": 1}),
    }


def _event(timestamp="2025-01-01T00:00:00Z"):
    return {
        "id": "event-1",
        "detail-type": "CloudWatch Alarm State Change",
        "detail": {
            "alarmName": "canary-failed",
            "state": {"value": "ALARM", "timestamp": timestamp},
        },
    }


def _configure_lock(monkeypatch, fake_s3=None):
    monkeypatch.setenv("ALARM_NAMES", '["canary-failed"]')
    monkeypatch.setenv("FUNCTION_NAME", "cloudrescue")
    monkeypatch.setenv("ALIAS_NAME", "live")
    monkeypatch.setenv("TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:alerts")
    monkeypatch.setenv("LOCK_BUCKET", "lock-bucket")
    monkeypatch.setenv("LOCK_KEY", "recovery-locks/controller-state.json")
    fake_s3 = fake_s3 or FakeS3()
    monkeypatch.setattr(controller, "s3", fake_s3)
    return fake_s3


def test_parse_known_good_requires_exact_version_and_app_marker():
    assert controller.parse_known_good("last-known-good=7;app=abc123") == ("7", "abc123")
    assert controller.parse_known_good("Healthy production version") is None
    assert controller.parse_known_good("last-known-good=$LATEST;app=abc123") is None


def test_non_alarm_transition_is_ignored(monkeypatch):
    monkeypatch.setenv("ALARM_NAMES", '["canary-failed"]')
    assert controller._alarm_name(
        {
            "detail-type": "CloudWatch Alarm State Change",
            "detail": {"alarmName": "canary-failed", "state": {"value": "OK"}},
        }
    ) is None


def test_lock_acquisition_is_exclusive_and_release_is_owner_scoped(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)

    first = controller._acquire_recovery_lock()
    assert first is not None
    assert fake_s3.get_calls == []
    assert controller._acquire_recovery_lock() is None
    assert len(fake_s3.get_calls) == 1
    assert fake_s3.put_calls[0]["IfNoneMatch"] == "*"
    assert controller._release_recovery_lock(first)

    second = controller._acquire_recovery_lock()
    assert second is not None
    assert second.owner_token != first.owner_token
    assert controller._release_recovery_lock(second)


def test_expired_lock_is_reclaimed_with_etag_compare_and_swap(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    fake_s3.seed(
        {
            "schema_version": 1,
            "lock": {"owner_token": "stale-owner", "expires_at": time.time() - 1},
            "cooldown_until": 0,
            "incidents": {},
        }
    )

    lease = controller._acquire_recovery_lock()

    assert lease is not None
    assert lease.owner_token != "stale-owner"
    assert any("IfMatch" in call for call in fake_s3.put_calls)
    assert fake_s3.read_state()["lock"]["owner_token"] == lease.owner_token


def test_expired_owner_cannot_release_new_owners_lock(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr(controller.time, "time", lambda: clock[0])

    old_lease = controller._acquire_recovery_lock()
    assert old_lease is not None
    clock[0] = old_lease.expires_at + 1
    new_lease = controller._acquire_recovery_lock()
    assert new_lease is not None
    assert new_lease.owner_token != old_lease.owner_token

    assert not controller._release_recovery_lock(old_lease)
    assert fake_s3.read_state()["lock"]["owner_token"] == new_lease.owner_token


def test_controller_rolls_back_once_for_a_duplicate_alarm_transition(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    monkeypatch.setattr(controller, "_release_age_minutes", lambda _: 10)

    candidate = _healthy_responses("candidate")
    candidate["/products"] = _lambda_response({"products": [], "count": 0})
    fake_lambda = FakeLambda({"8": candidate, "7": _healthy_responses("stable")})
    fake_sns = FakeSNS()
    monkeypatch.setattr(controller, "lambda_client", fake_lambda)
    monkeypatch.setattr(controller, "cloudwatch", FakeCloudWatch())
    monkeypatch.setattr(controller, "sns", fake_sns)

    event = _event()
    result = controller.handler(event, None)

    assert result["action"] == "rolled_back"
    assert fake_lambda.updated_aliases == [
        {
            "FunctionName": "cloudrescue",
            "Name": "live",
            "FunctionVersion": "7",
            "Description": "last-known-good=7;app=stable",
            "RevisionId": "revision-1",
        }
    ]
    assert controller.handler(event, None)["action"] == "duplicate"
    assert len(fake_sns.messages) == 1
    state = fake_s3.read_state()
    assert state["cooldown_until"] > time.time()
    assert len(state["incidents"]) == 1


def test_controller_exits_gracefully_when_another_recovery_is_running(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    fake_s3.seed(
        {
            "schema_version": 1,
            "lock": {"owner_token": "active-owner", "expires_at": time.time() + 60},
            "cooldown_until": 0,
            "incidents": {},
        }
    )

    assert controller.handler(_event(), None)["action"] == "busy"


def test_controller_enforces_post_rollback_cooldown(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    fake_s3.seed(
        {
            "schema_version": 1,
            "lock": None,
            "cooldown_until": time.time() + 60,
            "incidents": {},
        }
    )

    assert controller.handler(_event(), None)["action"] == "cooldown"
    assert next(iter(fake_s3.read_state()["incidents"].values()))["status"] == "suppressed"


def test_controller_stops_after_the_configured_incident_attempt_limit(monkeypatch):
    fake_s3 = _configure_lock(monkeypatch)
    event = _event()
    incident_key = controller._incident_key(event, "canary-failed")
    fake_s3.seed(
        {
            "schema_version": 1,
            "lock": None,
            "cooldown_until": 0,
            "incidents": {
                incident_key: {
                    "status": "retryable_failure",
                    "attempts": controller.MAX_ATTEMPTS_PER_INCIDENT,
                    "updated_at": time.time(),
                }
            },
        }
    )

    assert controller.handler(event, None)["action"] == "retry_limit"


def test_controller_retries_transient_incident_failures_only_to_the_limit(monkeypatch):
    _configure_lock(monkeypatch)
    calls = []

    def fail_recovery(_alarm_name):
        calls.append(1)
        raise RuntimeError("transient failure")

    monkeypatch.setattr(controller, "_perform_recovery", fail_recovery)
    event = _event()

    for _ in range(controller.MAX_ATTEMPTS_PER_INCIDENT):
        with pytest.raises(RuntimeError, match="transient failure"):
            controller.handler(event, None)

    assert controller.handler(event, None)["action"] == "duplicate"
    assert len(calls) == controller.MAX_ATTEMPTS_PER_INCIDENT


def test_controller_does_not_rollback_when_shared_dependency_fails(monkeypatch):
    _configure_lock(monkeypatch)
    monkeypatch.setattr(controller, "_release_age_minutes", lambda _: 10)

    failing = _healthy_responses("candidate")
    failing["/health/ready"] = _lambda_response({"detail": "unavailable"}, status=503)
    fake_lambda = FakeLambda({"8": failing, "7": _healthy_responses("stable")})
    baseline = _healthy_responses("stable")
    baseline["/health/ready"] = _lambda_response({"detail": "unavailable"}, status=503)
    fake_lambda.responses["7"] = baseline
    fake_sns = FakeSNS()
    monkeypatch.setattr(controller, "lambda_client", fake_lambda)
    monkeypatch.setattr(controller, "cloudwatch", FakeCloudWatch())
    monkeypatch.setattr(controller, "sns", fake_sns)

    result = controller.handler(_event(), None)

    assert result["action"] == "not_applied"
    assert fake_lambda.updated_aliases == []
    assert len(fake_sns.messages) == 1


def test_controller_ignores_unapproved_alarm(monkeypatch):
    monkeypatch.setenv("ALARM_NAMES", '["canary-failed"]')
    result = controller.handler(
        {
            "detail-type": "CloudWatch Alarm State Change",
            "detail": {"alarmName": "other-alarm", "state": {"value": "ALARM"}},
        },
        None,
    )
    assert result["action"] == "ignored"


def test_controller_requires_stable_incident_identifier(monkeypatch):
    _configure_lock(monkeypatch)
    event = _event()
    del event["detail"]["state"]["timestamp"]
    del event["id"]

    result = controller.handler(event, None)

    assert result["action"] == "ignored"
    assert "stable incident identifier" in result["reason"]
