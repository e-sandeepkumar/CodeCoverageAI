import shutil
from unittest.mock import MagicMock, patch

from agent.config import AgentConfig
from agent.runner import ImportAutoFixer, FailureInfo, MavenResult, MavenRunner
from tests.conftest import SAMPLE_TEST_SOURCE

COMPILE_STDOUT = """
[ERROR] /repo/src/test/java/com/example/demo/service/UserServiceTest.java:[45,9] cannot find symbol
[ERROR]   symbol:   method assertThrows(java.lang.Class<IllegalArgumentException>,org.junit.jupiter.api.function.Executable)
[ERROR] /repo/src/test/java/com/example/demo/service/UserServiceTest.java:[12,20] cannot find symbol
[ERROR]   symbol:   class Optional
[ERROR]   location: class UserServiceTest
"""


def test_parse_failures_groups_multiline_compile_errors():
    result = MavenResult(success=False, exit_code=1, stdout=COMPILE_STDOUT, stderr="", duration_seconds=1.0, goals=["test"])
    failures = MavenRunner.parse_failures(result)

    assert len(failures) == 2
    assert failures[0].line == 45
    assert "assertThrows" in failures[0].message
    assert failures[1].line == 12
    assert "symbol:   class Optional" in failures[1].message


def test_import_autofixer_adds_missing_import(tmp_path):
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    failures = [FailureInfo(file=str(test_path), line=45, message="cannot find symbol\nsymbol:   method assertThrows(...)", error_type="compilation")]
    applied = ImportAutoFixer.try_fix(test_path, failures)

    assert applied is True
    content = test_path.read_text(encoding="utf-8")
    assert "import static org.junit.jupiter.api.Assertions.assertThrows;" in content


def test_import_autofixer_noop_for_unknown_symbol(tmp_path):
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")
    original = test_path.read_text(encoding="utf-8")

    failures = [FailureInfo(file=str(test_path), line=1, message="cannot find symbol\nsymbol:   class SomeCompletelyUnknownType", error_type="compilation")]
    applied = ImportAutoFixer.try_fix(test_path, failures)

    assert applied is False
    assert test_path.read_text(encoding="utf-8") == original


def test_import_autofixer_resolves_project_specific_type_via_project_index(tmp_path):
    # A project type the LLM used but forgot to import entirely (not a
    # hallucinated wrong package — that's corrected earlier in generator.py
    # — just missing) isn't in the static COMMON_IMPORT_FIXES table, so it
    # needs the project index to be fixable at all.
    from agent.project_index import ProjectClassIndex

    main_dir = tmp_path / "src/main/java/com/example/demo/dto"
    main_dir.mkdir(parents=True)
    (main_dir / "TmsTimesheetDto.java").write_text(
        "package com.example.demo.dto;\npublic record TmsTimesheetDto() {}\n", encoding="utf-8"
    )
    index = ProjectClassIndex(tmp_path / "src/main/java")

    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    failures = [FailureInfo(file=str(test_path), line=1, message="cannot find symbol\nsymbol:   class TmsTimesheetDto", error_type="compilation")]
    applied = ImportAutoFixer.try_fix(test_path, failures, index)

    assert applied is True
    assert "import com.example.demo.dto.TmsTimesheetDto;" in test_path.read_text(encoding="utf-8")


def test_import_autofixer_still_noop_for_symbol_not_in_project_either(tmp_path):
    from agent.project_index import ProjectClassIndex

    index = ProjectClassIndex(tmp_path / "src/main/java")  # empty project
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")
    original = test_path.read_text(encoding="utf-8")

    failures = [FailureInfo(file=str(test_path), line=1, message="cannot find symbol\nsymbol:   class SomeCompletelyUnknownType", error_type="compilation")]
    applied = ImportAutoFixer.try_fix(test_path, failures, index)

    assert applied is False
    assert test_path.read_text(encoding="utf-8") == original


def test_import_autofixer_ignores_unrelated_files(tmp_path):
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    failures = [FailureInfo(file="/repo/src/test/java/OtherTest.java", line=1, message="symbol:   class Optional", error_type="compilation")]
    assert ImportAutoFixer.try_fix(test_path, failures) is False


def test_run_coverage_appends_failure_ignore_flag_by_default():
    runner = MavenRunner(AgentConfig.load())
    with patch.object(runner, "_run", return_value=MagicMock()) as mock_run:
        runner.run_coverage()
    goals = mock_run.call_args[0][0]
    assert "-Dmaven.test.failure.ignore=true" in goals


def test_run_tests_never_appends_failure_ignore_flag():
    # mvn test (Step 9) verifies the agent's own newly generated tests —
    # a real failure there must still fail the build so the retry loop sees it.
    runner = MavenRunner(AgentConfig.load())
    with patch.object(runner, "_run", return_value=MagicMock()) as mock_run:
        runner.run_tests()
    goals = mock_run.call_args[0][0]
    assert "-Dmaven.test.failure.ignore=true" not in goals


def test_run_coverage_respects_config_toggle_off():
    config = AgentConfig.load()
    config.raw["maven"]["ignore_preexisting_test_failures"] = False
    runner = MavenRunner(config)
    with patch.object(runner, "_run", return_value=MagicMock()) as mock_run:
        runner.run_coverage()
    goals = mock_run.call_args[0][0]
    assert "-Dmaven.test.failure.ignore=true" not in goals
