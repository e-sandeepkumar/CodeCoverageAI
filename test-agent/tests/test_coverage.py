from pathlib import Path

import pytest

from agent.coverage import diff_reports, parse_jacoco_xml
from agent.exceptions import CoverageDataMissingError
from tests.conftest import SAMPLE_JACOCO_XML, SAMPLE_JACOCO_XML_FULLY_COVERED


def test_parse_jacoco_xml(tmp_path):
    path = tmp_path / "jacoco.xml"
    path.write_text(SAMPLE_JACOCO_XML, encoding="utf-8")

    report = parse_jacoco_xml(path)
    class_coverage = report.for_class("com.example.demo.service.UserService")

    assert class_coverage is not None
    assert class_coverage.metrics.line_pct == 50.0
    assert class_coverage.metrics.branch_pct == 50.0
    assert class_coverage.uncovered_methods == ("findById",)
    assert class_coverage.covered_methods == ("findActive",)
    assert 17 in class_coverage.uncovered_lines
    assert 26 not in class_coverage.uncovered_lines


def test_parse_jacoco_xml_missing_file_raises(tmp_path):
    with pytest.raises(CoverageDataMissingError):
        parse_jacoco_xml(tmp_path / "does-not-exist.xml")


def test_diff_reports_shows_improvement(tmp_path):
    before_path = tmp_path / "before.xml"
    after_path = tmp_path / "after.xml"
    before_path.write_text(SAMPLE_JACOCO_XML, encoding="utf-8")
    after_path.write_text(SAMPLE_JACOCO_XML_FULLY_COVERED, encoding="utf-8")

    before = parse_jacoco_xml(before_path)
    after = parse_jacoco_xml(after_path)
    delta = diff_reports(before, after)

    assert delta["line_before"] == 50.0
    assert delta["line_after"] == 100.0
    assert delta["line_delta"] == 50.0
    assert delta["branch_delta"] == 50.0
