#!/usr/bin/env python3
"""Wait for an ECR push scan and emit its severity counts as JSON."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable


def wait_for_findings(
    repository_name: str,
    image_tag: str,
    region: str,
    *,
    max_attempts: int = 30,
    poll_interval_seconds: int = 10,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    sleep: Callable[[int], None] | None = None,
) -> dict[str, int]:
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least one")

    run_command = run or subprocess.run
    pause = sleep or time.sleep
    command = [
        "aws",
        "ecr",
        "describe-image-scan-findings",
        "--repository-name",
        repository_name,
        "--image-id",
        f"imageTag={image_tag}",
        "--region",
        region,
        "--output",
        "json",
    ]

    for attempt in range(max_attempts):
        result = run_command(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            if "ScanNotFoundException" in result.stderr:
                if attempt < max_attempts - 1:
                    pause(poll_interval_seconds)
                continue
            message = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"Unable to read ECR scan findings: {message}")

        try:
            response = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError("ECR scan response was not valid JSON") from exc
        if not isinstance(response, dict):
            raise ValueError("ECR scan response must be a JSON object")

        scan_status = response.get("imageScanStatus")
        if not isinstance(scan_status, dict):
            raise ValueError("ECR scan response is missing imageScanStatus")
        status = scan_status.get("status")
        if status == "COMPLETE":
            findings = response.get("imageScanFindings")
            counts = findings.get("findingSeverityCounts") if isinstance(findings, dict) else None
            if not isinstance(counts, dict):
                raise ValueError("Completed ECR scan is missing severity counts")
            return counts
        if status != "IN_PROGRESS":
            raise RuntimeError(f"ECR scan returned unexpected status: {status!r}")
        if attempt < max_attempts - 1:
            pause(poll_interval_seconds)

    raise TimeoutError(f"ECR image scan did not complete after {max_attempts} checks")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository-name", required=True)
    parser.add_argument("--image-tag", required=True)
    parser.add_argument("--region", required=True)
    args = parser.parse_args()

    try:
        counts = wait_for_findings(args.repository_name, args.image_tag, args.region)
    except (RuntimeError, ValueError, TimeoutError) as exc:
        print(f"ECR image scan failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
