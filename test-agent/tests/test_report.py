from agent.coverage import parse_jacoco_xml
from agent.models import ClassInfo, ClassResult, ClassType, PipelineResult
from agent.report import render_markdown
from tests.conftest import SAMPLE_JACOCO_XML, SAMPLE_JACOCO_XML_FULLY_COVERED


def _class_info():
    return ClassInfo(
        file_path="UserService.java",
        file_hash="abc",
        package="com.example.demo.service",
        class_name="UserService",
        class_type=ClassType.SERVICE,
    )


def test_render_markdown_includes_coverage_table(tmp_path):
    before = parse_jacoco_xml(_write(tmp_path / "before.xml", SAMPLE_JACOCO_XML))
    after = parse_jacoco_xml(_write(tmp_path / "after.xml", SAMPLE_JACOCO_XML_FULLY_COVERED))

    result = PipelineResult(
        project_name="demo",
        files_analyzed=1,
        files_modified=1,
        tests_added=1,
        coverage_before=before,
        coverage_after=after,
        execution_seconds=5.5,
        tokens_estimated=1234,
        retry_count=1,
        class_results=[
            ClassResult(
                class_info=_class_info(),
                test_class_path="UserServiceTest.java",
                test_class_created=False,
                methods_added=["testFindById_whenUserNotFound_throwsException"],
                tokens_estimated=1234,
            )
        ],
    )

    md = render_markdown(result)

    assert "# Test Coverage Agent Report — demo" in md
    assert "50.00%" in md and "100.00%" in md
    assert "testFindById_whenUserNotFound_throwsException" in md
    assert "**Tests added:** 1" in md


def test_render_markdown_lists_skipped_classes_and_failures():
    result = PipelineResult(
        project_name="demo",
        class_results=[
            ClassResult(
                class_info=_class_info(),
                test_class_path="UserServiceTest.java",
                test_class_created=False,
                skipped=True,
                skip_reason="fully covered",
            )
        ],
        failures=["mvn test failed after 3 retries"],
    )

    md = render_markdown(result)

    assert "## Skipped Classes" in md
    assert "fully covered" in md
    assert "## Failures" in md
    assert "mvn test failed after 3 retries" in md


def _write(path, content):
    path.write_text(content, encoding="utf-8")
    return path
