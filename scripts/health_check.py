"""Verify that the deployed Lambda Function URL serves the expected healthy version."""

import argparse
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def check_health(
    function_url: str,
    expected_version: str,
    attempts: int = 8,
    interval: float = 5,
    timeout: float = 5,
) -> bool:
    if attempts < 1:
        raise ValueError("attempts must be at least one")

    health_url = f"{function_url.rstrip('/')}/health"
    last_error = "no response"

    for attempt in range(attempts):
        try:
            with urlopen(health_url, timeout=timeout) as response:
                status_code = response.status
                payload = json.loads(response.read().decode("utf-8"))

            if not isinstance(payload, dict):
                last_error = "health response must be a JSON object"
            elif (
                status_code == 200
                and payload.get("status") == "healthy"
                and payload.get("version") == expected_version
            ):
                return True
            else:
                last_error = (
                    f"unexpected response (HTTP {status_code}): "
                    f"status={payload.get('status')!r}, version={payload.get('version')!r}"
                )
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)

        if attempt + 1 < attempts:
            time.sleep(interval)

    print(f"Health check failed for {health_url}: {last_error}", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("function_url")
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--attempts", type=int, default=8)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--timeout", type=float, default=5)
    args = parser.parse_args()

    if check_health(
        args.function_url,
        args.expected_version,
        attempts=args.attempts,
        interval=args.interval,
        timeout=args.timeout,
    ):
        print(f"Health check passed for version {args.expected_version}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
