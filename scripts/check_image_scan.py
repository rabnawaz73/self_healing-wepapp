#!/usr/bin/env python3
"""Fail deployment when ECR reports unresolved critical or high findings."""

from __future__ import annotations

import json
import sys
from typing import TextIO


def check_findings(source: TextIO) -> int:
    try:
        counts = json.load(source)
    except json.JSONDecodeError as exc:
        raise ValueError("ECR scan findings were not valid JSON") from exc

    if not isinstance(counts, dict):
        raise ValueError("ECR scan severity counts must be a JSON object")

    critical = int(counts.get("CRITICAL", 0) or 0)
    high = int(counts.get("HIGH", 0) or 0)
    print(f"ECR scan findings: CRITICAL={critical}, HIGH={high}")
    if critical or high:
        print(
            "Deployment blocked: remediate critical/high findings and rebuild the image.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(check_findings(sys.stdin))
    except (TypeError, ValueError) as exc:
        print(f"Invalid ECR scan result: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
