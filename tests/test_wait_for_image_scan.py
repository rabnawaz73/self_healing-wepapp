import json
import subprocess

import pytest

from scripts.wait_for_image_scan import wait_for_findings


def test_wait_for_findings_retries_until_scan_is_complete():
    responses = [
        subprocess.CompletedProcess(
            args=[],
            returncode=255,
            stdout="",
            stderr="An error occurred (ScanNotFoundException)",
        ),
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps({"imageScanStatus": {"status": "IN_PROGRESS"}}),
            stderr="",
        ),
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "imageScanStatus": {"status": "COMPLETE"},
                    "imageScanFindings": {"findingSeverityCounts": {"HIGH": 0}},
                }
            ),
            stderr="",
        ),
    ]
    sleeps = []

    def run(*args, **kwargs):
        return responses.pop(0)

    counts = wait_for_findings(
        "cloudrescue",
        "sha-test",
        "us-east-1",
        max_attempts=3,
        poll_interval_seconds=1,
        run=run,
        sleep=sleeps.append,
    )

    assert counts == {"HIGH": 0}
    assert sleeps == [1, 1]


def test_wait_for_findings_fails_immediately_on_other_aws_errors():
    response = subprocess.CompletedProcess(
        args=[],
        returncode=255,
        stdout="",
        stderr="An error occurred (AccessDeniedException)",
    )

    with pytest.raises(RuntimeError, match="AccessDeniedException"):
        wait_for_findings(
            "cloudrescue",
            "sha-test",
            "us-east-1",
            run=lambda *args, **kwargs: response,
            sleep=lambda _: pytest.fail("unexpected retry"),
        )


def test_wait_for_findings_times_out_if_scan_never_completes():
    response = subprocess.CompletedProcess(
        args=[],
        returncode=0,
        stdout=json.dumps({"imageScanStatus": {"status": "IN_PROGRESS"}}),
        stderr="",
    )

    with pytest.raises(TimeoutError, match="did not complete"):
        wait_for_findings(
            "cloudrescue",
            "sha-test",
            "us-east-1",
            max_attempts=2,
            poll_interval_seconds=1,
            run=lambda *args, **kwargs: response,
            sleep=lambda _: None,
        )
