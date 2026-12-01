"""Verify that the deployed Lambda Function URL serves the expected healthy version."""

import argparse
import json
import math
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

    base_url = function_url.rstrip("/")
    readiness_url = f"{base_url}/health/ready"
    version_url = f"{base_url}/version"
    products_url = f"{base_url}/products"
    last_error = "no response"

    for attempt in range(attempts):
        try:
            with urlopen(readiness_url, timeout=timeout) as response:
                status_code = response.status
                payload = json.loads(response.read().decode("utf-8"))

            if not isinstance(payload, dict):
                last_error = "readiness response must be a JSON object"
            elif (
                status_code != 200
                or payload.get("status") != "healthy"
                or payload.get("service") != "CloudRescue"
            ):
                last_error = (
                    f"readiness failed (HTTP {status_code}): "
                    f"status={payload.get('status')!r}"
                )
            elif payload.get("version") != expected_version:
                last_error = (
                    "readiness served unexpected version "
                    f"{payload.get('version')!r}"
                )
            else:
                with urlopen(version_url, timeout=timeout) as response:
                    version_status = response.status
                    version_payload = json.loads(response.read().decode("utf-8"))

                if (
                    version_status != 200
                    or not isinstance(version_payload, dict)
                    or version_payload.get("version") != expected_version
                ):
                    last_error = "version endpoint did not return the expected version"
                else:
                    with urlopen(products_url, timeout=timeout) as response:
                        products_status = response.status
                        products_payload = json.loads(response.read().decode("utf-8"))

                    products = (
                        products_payload.get("products")
                        if isinstance(products_payload, dict)
                        else None
                    )
                    if (
                        products_status != 200
                        or not isinstance(products, list)
                        or not products
                        or products_payload.get("count") != len(products)
                        or any(
                            not isinstance(product, dict)
                            or not isinstance(product.get("id"), int)
                            or not isinstance(product.get("name"), str)
                            or not product["name"].strip()
                            or not isinstance(product.get("price"), (int, float))
                            or not math.isfinite(product["price"])
                            or product["price"] <= 0
                            for product in products
                        )
                    ):
                        last_error = "product catalog endpoint returned invalid or empty data"
                    else:
                        return True
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)

        if attempt + 1 < attempts:
            time.sleep(interval)

    print(f"Deployment health check failed: {last_error}", file=sys.stderr)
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
