"""Conservative, alarm-driven rollback for confirmed Lambda release regressions."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

lambda_client = boto3.client("lambda")
cloudwatch = boto3.client("cloudwatch")
sns = boto3.client("sns")
s3 = boto3.client("s3")

KNOWN_GOOD_PATTERN = re.compile(r"^last-known-good=([1-9][0-9]*);app=([A-Za-z0-9._-]{1,128})$")
PROBE_PATHS = ("/health/live", "/health/ready", "/version", "/products")
MAX_RESPONSE_BYTES = 1_048_576
MAX_LOCK_STATE_BYTES = 8_388_608
LOCK_TTL_SECONDS = 420
LOCK_ACQUIRE_ATTEMPTS = 3
MAX_ATTEMPTS_PER_INCIDENT = 2
RECOVERY_COOLDOWN_SECONDS = 15 * 60
INCIDENT_RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_INCIDENT_RECORDS = 20_000


@dataclass
class LockLease:
    owner_token: str
    expires_at: float
    etag: str
    state: dict[str, Any]


class LockOwnershipLost(RuntimeError):
    """Raised when a conditional state write proves this invocation lost its lease."""


def parse_known_good(description: str | None) -> tuple[str, str] | None:
    if not description:
        return None
    match = KNOWN_GOOD_PATTERN.fullmatch(description)
    if not match:
        return None
    return match.group(1), match.group(2)


def _alarm_name(event: dict[str, Any]) -> str | None:
    detail = event.get("detail", {})
    if (
        event.get("detail-type") != "CloudWatch Alarm State Change"
        or detail.get("state", {}).get("value") != "ALARM"
    ):
        return None
    name = detail.get("alarmName")
    if not isinstance(name, str) or name not in json.loads(os.environ["ALARM_NAMES"]):
        return None
    return name


def _api_event(path: str) -> bytes:
    now = datetime.now(timezone.utc)
    return json.dumps(
        {
            "version": "2.0",
            "routeKey": "$default",
            "rawPath": path,
            "rawQueryString": "",
            "headers": {
                "host": "recovery-controller.invalid",
                "x-forwarded-proto": "https",
                "user-agent": "cloudrescue-recovery-controller",
            },
            "requestContext": {
                "accountId": "anonymous",
                "apiId": "cloudrescue-recovery",
                "domainName": "recovery-controller.invalid",
                "domainPrefix": "cloudrescue-recovery",
                "http": {
                    "method": "GET",
                    "path": path,
                    "protocol": "HTTP/1.1",
                    "sourceIp": "127.0.0.1",
                    "userAgent": "cloudrescue-recovery-controller",
                },
                "requestId": f"recovery-{now.timestamp()}",
                "routeKey": "$default",
                "stage": "$default",
                "time": now.strftime("%d/%b/%Y:%H:%M:%S +0000"),
                "timeEpoch": int(now.timestamp() * 1000),
            },
            "isBase64Encoded": False,
        }
    ).encode("utf-8")


def _invoke_version(function_name: str, version: str, path: str) -> dict[str, Any]:
    result = lambda_client.invoke(
        FunctionName=function_name,
        Qualifier=version,
        InvocationType="RequestResponse",
        Payload=_api_event(path),
    )
    if result.get("FunctionError"):
        raise RuntimeError(f"Lambda version {version} raised during {path}")
    raw_body = result["Payload"].read(MAX_RESPONSE_BYTES + 1)
    if len(raw_body) > MAX_RESPONSE_BYTES:
        raise RuntimeError(f"Lambda version {version} returned an oversized response")
    response = json.loads(raw_body)
    status_code = response.get("statusCode")
    if not isinstance(status_code, int) or status_code < 200 or status_code >= 300:
        raise RuntimeError(f"Lambda version {version} returned HTTP {status_code} for {path}")
    body = response.get("body")
    if not isinstance(body, str):
        raise RuntimeError(f"Lambda version {version} returned no response body for {path}")
    parsed_body = json.loads(body)
    return {"status_code": status_code, "body": parsed_body}


def _version_is_healthy(function_name: str, version: str, app_version: str) -> tuple[bool, str]:
    try:
        for path in PROBE_PATHS:
            response = _invoke_version(function_name, version, path)
            body = response["body"]
            if path == "/health/live" and (
                body.get("status") != "alive" or body.get("version") != app_version
            ):
                return False, f"{path} returned an unexpected status or version"
            if path == "/health/ready" and (
                body.get("status") != "healthy" or body.get("version") != app_version
            ):
                return False, f"{path} returned an unexpected status or version"
            if path == "/version" and body.get("version") != app_version:
                return False, f"{path} returned an unexpected application version"
            if path == "/products":
                products = body.get("products")
                if (
                    not isinstance(products, list)
                    or not products
                    or body.get("count") != len(products)
                ):
                    return False, f"{path} returned an invalid or empty catalog"
        return True, "all read-only health and catalog probes passed"
    except (RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return False, str(exc)


def _release_age_minutes(last_modified: str) -> float:
    parsed = datetime.fromisoformat(last_modified.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds() / 60


def _notify(topic_arn: str, subject: str, message: str) -> None:
    sns.publish(TopicArn=topic_arn, Subject=subject[:100], Message=message[:256_000])


def _new_lock_state() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "lock": None,
        "cooldown_until": 0,
        "incidents": {},
    }


def _is_missing_object(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    return error.get("Code") in {"NoSuchKey", "NotFound"} or exc.response.get(
        "ResponseMetadata", {}
    ).get("HTTPStatusCode") == 404


def _is_conditional_conflict(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    return error.get("Code") in {
        "ConditionalRequestConflict",
        "PreconditionFailed",
    } or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") in {409, 412}


def _read_lock_state(bucket: str, key: str) -> tuple[dict[str, Any], str | None]:
    try:
        response = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if _is_missing_object(exc):
            return _new_lock_state(), None
        raise

    body = response["Body"]
    raw = body.read(MAX_LOCK_STATE_BYTES + 1)
    if len(raw) > MAX_LOCK_STATE_BYTES:
        raise RuntimeError("recovery lock state exceeds the configured size limit")
    try:
        state = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("recovery lock state is not valid JSON") from exc
    if (
        not isinstance(state, dict)
        or state.get("schema_version") != 1
        or not isinstance(state.get("incidents"), dict)
        or not isinstance(state.get("cooldown_until"), (int, float))
    ):
        raise RuntimeError("recovery lock state has an unsupported structure")
    lock = state.get("lock")
    if lock is not None and (
        not isinstance(lock, dict)
        or not isinstance(lock.get("owner_token"), str)
        or not isinstance(lock.get("expires_at"), (int, float))
    ):
        raise RuntimeError("recovery lock state has an invalid owner record")
    return state, response["ETag"]


def _put_lock_state(
    bucket: str, key: str, state: dict[str, Any], condition: dict[str, str]
) -> dict[str, Any]:
    return s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=json.dumps(state, separators=(",", ":"), sort_keys=True).encode("utf-8"),
        ContentType="application/json",
        ServerSideEncryption="AES256",
        **condition,
    )


def _acquire_recovery_lock() -> LockLease | None:
    bucket = os.environ["LOCK_BUCKET"]
    key = os.environ.get("LOCK_KEY", "recovery-locks/controller-state.json")
    owner_token = uuid.uuid4().hex

    for attempt in range(LOCK_ACQUIRE_ATTEMPTS):
        state = _new_lock_state()
        expires_at = time.time() + LOCK_TTL_SECONDS
        state["lock"] = {"owner_token": owner_token, "expires_at": expires_at}
        try:
            response = _put_lock_state(bucket, key, state, {"IfNoneMatch": "*"})
            return LockLease(owner_token, expires_at, response["ETag"], state)
        except ClientError as exc:
            if not _is_conditional_conflict(exc):
                raise
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 409:
                time.sleep(0.02 * (attempt + 1))
                continue

        state, etag = _read_lock_state(bucket, key)
        now = time.time()
        current_lock = state.get("lock")
        if current_lock is not None and float(current_lock["expires_at"]) > now:
            return None

        expires_at = now + LOCK_TTL_SECONDS
        state["lock"] = {"owner_token": owner_token, "expires_at": expires_at}
        condition = {"IfNoneMatch": "*"} if etag is None else {"IfMatch": etag}
        try:
            response = _put_lock_state(bucket, key, state, condition)
            return LockLease(owner_token, expires_at, response["ETag"], state)
        except ClientError as exc:
            if not _is_conditional_conflict(exc):
                raise
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 409:
                time.sleep(0.02 * (attempt + 1))

    return None


def _write_owned_state(lease: LockLease) -> None:
    if time.time() >= lease.expires_at:
        raise LockOwnershipLost("recovery lock lease expired before state update")
    current_lock = lease.state.get("lock")
    if not isinstance(current_lock, dict) or current_lock.get("owner_token") != lease.owner_token:
        raise LockOwnershipLost("recovery lock owner token no longer matches")

    bucket = os.environ["LOCK_BUCKET"]
    key = os.environ.get("LOCK_KEY", "recovery-locks/controller-state.json")
    try:
        response = _put_lock_state(bucket, key, lease.state, {"IfMatch": lease.etag})
    except ClientError as exc:
        if _is_conditional_conflict(exc):
            raise LockOwnershipLost("recovery lock changed before state update") from exc
        raise
    lease.etag = response["ETag"]


def _release_recovery_lock(lease: LockLease) -> bool:
    bucket = os.environ["LOCK_BUCKET"]
    key = os.environ.get("LOCK_KEY", "recovery-locks/controller-state.json")

    for attempt in range(LOCK_ACQUIRE_ATTEMPTS):
        state, etag = _read_lock_state(bucket, key)
        current_lock = state.get("lock")
        if (
            etag is None
            or not isinstance(current_lock, dict)
            or current_lock.get("owner_token") != lease.owner_token
        ):
            return False
        state["lock"] = None
        try:
            _put_lock_state(bucket, key, state, {"IfMatch": etag})
            return True
        except ClientError as exc:
            if _is_missing_object(exc):
                return False
            if not _is_conditional_conflict(exc):
                raise
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 409:
                time.sleep(0.02 * (attempt + 1))

    return False


def _incident_key(event: dict[str, Any], alarm_name: str) -> str | None:
    detail = event.get("detail", {})
    timestamp = detail.get("state", {}).get("timestamp")
    identity = timestamp if isinstance(timestamp, str) and timestamp else event.get("id")
    if not isinstance(identity, str) or not identity:
        return None
    return hashlib.sha256(f"{alarm_name}\0{identity}".encode("utf-8")).hexdigest()


def _prune_incidents(incidents: dict[str, Any], now: float) -> None:
    cutoff = now - INCIDENT_RETENTION_SECONDS
    retained = {
        key: record
        for key, record in incidents.items()
        if isinstance(record, dict)
        and isinstance(record.get("updated_at"), (int, float))
        and record["updated_at"] >= cutoff
    }
    if len(retained) > MAX_INCIDENT_RECORDS:
        retained = dict(
            sorted(retained.items(), key=lambda item: item[1]["updated_at"])[
                -MAX_INCIDENT_RECORDS:
            ]
        )
    incidents.clear()
    incidents.update(retained)


def _perform_recovery(alarm_name: str) -> dict[str, str]:
    function_name = os.environ["FUNCTION_NAME"]
    alias_name = os.environ["ALIAS_NAME"]
    topic_arn = os.environ["TOPIC_ARN"]
    alarms = cloudwatch.describe_alarms(AlarmNames=[alarm_name]).get("MetricAlarms", [])
    if not alarms or alarms[0].get("StateValue") != "ALARM":
        return {"action": "ignored", "reason": "alarm is no longer in ALARM state"}

    alias = lambda_client.get_alias(FunctionName=function_name, Name=alias_name)
    current_version = alias["FunctionVersion"]
    known_good = parse_known_good(alias.get("Description"))
    if known_good is None:
        reason = "alias has no valid known-good marker; automatic rollback is disabled"
        _notify(topic_arn, "CloudRescue recovery not applied", f"{alarm_name}: {reason}")
        return {"action": "not_applied", "reason": reason}

    known_good_version, known_good_app = known_good
    if current_version == known_good_version:
        reason = "alias already points to its known-good version"
        _notify(topic_arn, "CloudRescue alarm", f"{alarm_name}: {reason}")
        return {"action": "not_needed", "reason": reason}

    candidate_config = lambda_client.get_function_configuration(
        FunctionName=function_name, Qualifier=current_version
    )
    baseline_config = lambda_client.get_function_configuration(
        FunctionName=function_name, Qualifier=known_good_version
    )
    candidate_app = candidate_config.get("Environment", {}).get("Variables", {}).get("APP_VERSION")
    baseline_app = baseline_config.get("Environment", {}).get("Variables", {}).get("APP_VERSION")
    if baseline_app != known_good_app or not candidate_app:
        reason = "alias marker does not match the candidate/baseline Lambda configuration"
        _notify(topic_arn, "CloudRescue recovery not applied", f"{alarm_name}: {reason}")
        return {"action": "not_applied", "reason": reason}

    max_age_minutes = int(os.environ.get("ROLLBACK_WINDOW_MINUTES", "60"))
    age_minutes = _release_age_minutes(candidate_config["LastModified"])
    if age_minutes < 0 or age_minutes > max_age_minutes:
        reason = f"release age {age_minutes:.1f} minutes is outside the rollback window"
        _notify(topic_arn, "CloudRescue recovery not applied", f"{alarm_name}: {reason}")
        return {"action": "not_applied", "reason": reason}

    candidate_ok, candidate_result = _version_is_healthy(
        function_name, current_version, candidate_app
    )
    baseline_ok, baseline_result = _version_is_healthy(
        function_name, known_good_version, known_good_app
    )
    if candidate_ok or not baseline_ok:
        reason = (
            f"rollback criteria not met; candidate healthy={candidate_ok} "
            f"({candidate_result}); known-good healthy={baseline_ok} ({baseline_result})"
        )
        _notify(topic_arn, "CloudRescue recovery not applied", f"{alarm_name}: {reason}")
        return {"action": "not_applied", "reason": reason}

    try:
        lambda_client.update_alias(
            FunctionName=function_name,
            Name=alias_name,
            FunctionVersion=known_good_version,
            Description=alias.get("Description", ""),
            RevisionId=alias["RevisionId"],
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "PreconditionFailedException":
            reason = "alias changed during diagnosis; revision guard prevented rollback"
            _notify(topic_arn, "CloudRescue recovery not applied", f"{alarm_name}: {reason}")
            return {"action": "not_applied", "reason": reason}
        raise

    reason = (
        f"rolled alias {function_name}:{alias_name} from {current_version} to "
        f"known-good version {known_good_version}; candidate failed probes "
        f"({candidate_result}) while baseline passed ({baseline_result})"
    )
    logger.error("%s (alarm=%s)", reason, alarm_name)
    _notify(topic_arn, "CloudRescue automatic rollback", f"{alarm_name}: {reason}")
    return {"action": "rolled_back", "reason": reason}


def _process_incident(
    alarm_name: str, incident_key: str, lease: LockLease
) -> dict[str, str]:
    state = lease.state
    incidents = state["incidents"]
    now = time.time()
    _prune_incidents(incidents, now)
    previous = incidents.get(incident_key)

    if isinstance(previous, dict) and previous.get("status") in {
        "completed",
        "suppressed",
        "retry_exhausted",
    }:
        return {
            "action": "duplicate",
            "reason": "this alarm transition was already handled",
        }

    attempts = previous.get("attempts", 0) if isinstance(previous, dict) else 0
    if not isinstance(attempts, int) or attempts < 0:
        raise RuntimeError("incident attempt count is invalid")
    if attempts >= MAX_ATTEMPTS_PER_INCIDENT:
        incidents[incident_key] = {
            "status": "retry_exhausted",
            "action": "retry_limit",
            "attempts": attempts,
            "updated_at": now,
        }
        _write_owned_state(lease)
        return {"action": "retry_limit", "reason": "maximum attempts reached for this incident"}

    if state["cooldown_until"] > now:
        incidents[incident_key] = {
            "status": "suppressed",
            "action": "cooldown",
            "attempts": attempts,
            "updated_at": now,
        }
        _write_owned_state(lease)
        return {"action": "cooldown", "reason": "post-rollback recovery cooldown is active"}

    attempts += 1
    record = {
        "status": "in_progress",
        "attempts": attempts,
        "updated_at": now,
    }
    incidents[incident_key] = record
    _write_owned_state(lease)

    try:
        result = _perform_recovery(alarm_name)
    except Exception as exc:
        record["status"] = (
            "retryable_failure"
            if attempts < MAX_ATTEMPTS_PER_INCIDENT
            else "retry_exhausted"
        )
        record["action"] = "retryable_failure" if attempts < MAX_ATTEMPTS_PER_INCIDENT else "retry_limit"
        record["error_type"] = type(exc).__name__
        record["updated_at"] = time.time()
        _write_owned_state(lease)
        raise

    record["status"] = "completed"
    record["action"] = result["action"]
    record["updated_at"] = time.time()
    if result["action"] == "rolled_back":
        state["cooldown_until"] = time.time() + RECOVERY_COOLDOWN_SECONDS
    _write_owned_state(lease)
    return result


def handler(event: dict[str, Any], context: Any) -> dict[str, str]:
    alarm_name = _alarm_name(event)
    if alarm_name is None:
        return {"action": "ignored", "reason": "event is not an allowed ALARM transition"}
    incident_key = _incident_key(event, alarm_name)
    if incident_key is None:
        return {"action": "ignored", "reason": "alarm event has no stable incident identifier"}

    lease = _acquire_recovery_lock()
    if lease is None:
        logger.info("Recovery skipped because another invocation holds the distributed lock")
        return {"action": "busy", "reason": "another recovery operation is already running"}

    try:
        return _process_incident(alarm_name, incident_key, lease)
    finally:
        if not _release_recovery_lock(lease):
            logger.warning("Recovery lock release skipped because ownership changed or expired")
