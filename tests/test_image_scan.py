import io

from scripts.check_image_scan import check_findings


def test_image_scan_allows_no_critical_or_high_findings(capsys):
    assert check_findings(io.StringIO('{"MEDIUM": 2, "LOW": 1}')) == 0
    assert "CRITICAL=0, HIGH=0" in capsys.readouterr().out


def test_image_scan_blocks_high_findings(capsys):
    assert check_findings(io.StringIO('{"HIGH": 1}')) == 1
    assert "Deployment blocked" in capsys.readouterr().err


def test_image_scan_blocks_critical_findings():
    assert check_findings(io.StringIO('{"CRITICAL": 1}')) == 1


def test_image_scan_rejects_non_object_result():
    try:
        check_findings(io.StringIO("[]"))
    except ValueError as exc:
        assert "JSON object" in str(exc)
    else:
        raise AssertionError("non-object scan results must fail closed")


def test_image_scan_rejects_missing_severity_counts():
    try:
        check_findings(io.StringIO("null"))
    except ValueError as exc:
        assert "JSON object" in str(exc)
    else:
        raise AssertionError("missing scan counts must fail closed")
