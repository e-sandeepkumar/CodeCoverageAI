from unittest.mock import patch

from agent.main import AgentPipeline
from agent.runner import MavenResult
from tests.conftest import FakeLLMClient, SAMPLE_JACOCO_XML_FULLY_COVERED


def _fake_maven_result(goals):
    return MavenResult(success=True, exit_code=0, stdout="", stderr="", duration_seconds=0.1, goals=goals)


def test_pipeline_adds_only_missing_test_and_preserves_existing(agent_config, demo_project):
    fake_client = FakeLLMClient()
    pipeline = AgentPipeline(agent_config, llm_client=fake_client)

    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.files_analyzed == 1
    assert result.files_modified == 1
    assert result.tests_added == 1
    assert result.failures == []
    assert len(fake_client.calls) == 1  # exactly one LLM call for the one uncovered method

    updated = (demo_project / "src/test/java/com/example/demo/service/UserServiceTest.java").read_text(encoding="utf-8")
    assert "testFindActive_returnsAll" in updated  # existing test untouched
    assert "testFindById_whenUserNotFound_throwsException" in updated  # new test added

    [class_result] = [cr for cr in result.class_results if not cr.skipped]
    assert class_result.methods_added == ["testFindById_whenUserNotFound_throwsException"]
    assert class_result.test_class_created is False


def test_pipeline_skips_class_when_no_llm_call_needed_for_fully_covered_methods(agent_config, demo_project):
    # Point uncovered-methods detection at a jacoco.xml with nothing uncovered.
    from tests.conftest import SAMPLE_JACOCO_XML_FULLY_COVERED

    (demo_project / "target/site/jacoco/jacoco.xml").write_text(SAMPLE_JACOCO_XML_FULLY_COVERED, encoding="utf-8")

    fake_client = FakeLLMClient()
    pipeline = AgentPipeline(agent_config, llm_client=fake_client)

    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.tests_added == 0
    assert fake_client.calls == []  # token budget: no LLM call when nothing is uncovered
    [class_result] = result.class_results
    assert class_result.skipped is True


def test_pipeline_generates_dao_tests_deterministically_with_zero_llm_calls(dao_agent_config, demo_dao_project):
    class _FailingLLMClient:
        def complete(self, *args, **kwargs):
            raise AssertionError("LLM must not be called for a pure JdbcTemplate DAO class")

    pipeline = AgentPipeline(dao_agent_config, llm_client=_FailingLLMClient())

    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.failures == []
    assert result.tokens_estimated == 0
    assert result.tests_added == 6  # 3 scenarios each for the 2 uncovered methods: findAll (list), findById (object)
    assert result.files_modified == 1

    updated = (demo_dao_project / "src/test/java/com/example/demo/dao/UserDaoImplTest.java").read_text(encoding="utf-8")
    assert "@Mock" in updated and "JdbcTemplate jdbcTemplate" in updated
    assert "testFindAll_returnsList_whenRowsFound" in updated
    assert "testFindById_returnsResult_whenFound" in updated
    assert "mock(" in updated  # deterministic template, not LLM prose

    [class_result] = [cr for cr in result.class_results if not cr.skipped]
    assert set(class_result.methods_added) == {
        "testFindAll_returnsList_whenRowsFound",
        "testFindAll_returnsEmptyList_whenNoRowsFound",
        "testFindAll_throwsDataAccessException_whenQueryFails",
        "testFindById_returnsResult_whenFound",
        "testFindById_whenNotFound",
        "testFindById_throwsDataAccessException_whenQueryFails",
    }


def test_pipeline_adds_missing_jacoco_plugin_before_running_maven(agent_config, demo_project):
    (demo_project / "pom.xml").write_text(
        """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <artifactId>demo</artifactId>
</project>
""",
        encoding="utf-8",
    )

    pipeline = AgentPipeline(agent_config, llm_client=FakeLLMClient())

    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.jacoco_plugin_added is True
    assert "jacoco-maven-plugin" in (demo_project / "pom.xml").read_text(encoding="utf-8")


def test_pipeline_does_not_touch_pom_when_jacoco_already_present(agent_config, demo_project):
    pom_content = """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <artifactId>demo</artifactId>
    <build>
        <plugins>
            <plugin>
                <groupId>org.jacoco</groupId>
                <artifactId>jacoco-maven-plugin</artifactId>
            </plugin>
        </plugins>
    </build>
</project>
"""
    (demo_project / "pom.xml").write_text(pom_content, encoding="utf-8")

    pipeline = AgentPipeline(agent_config, llm_client=FakeLLMClient())

    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.jacoco_plugin_added is False
    assert (demo_project / "pom.xml").read_text(encoding="utf-8") == pom_content


def test_pipeline_bootstraps_when_no_coverage_data_exists(agent_config, demo_project):
    # Simulates a project with zero test classes: jacoco.xml is never
    # produced no matter how many times mvn runs, since JaCoCo only writes
    # execution data once some instrumented test JVM actually runs. Once the
    # agent's own generated tests exist and run, a *later* coverage run
    # legitimately produces real data — simulate that realistically rather
    # than a single static mock, since that's the actual bug this guards.
    jacoco_path = demo_project / "target/site/jacoco/jacoco.xml"
    jacoco_path.unlink()
    call_count = {"n": 0}

    def fake_run_coverage():
        call_count["n"] += 1
        if call_count["n"] > 1:
            jacoco_path.write_text(SAMPLE_JACOCO_XML_FULLY_COVERED, encoding="utf-8")
        return _fake_maven_result(["clean", "test", "jacoco:report"])

    fake_client = FakeLLMClient()
    pipeline = AgentPipeline(agent_config, llm_client=fake_client)

    with patch.object(pipeline.maven, "run_coverage", side_effect=fake_run_coverage), \
         patch.object(pipeline.maven, "run_tests", side_effect=lambda: _fake_maven_result(["test"])):
        result = pipeline.run()

    assert result.failures == []
    assert result.coverage_before.classes == {}  # bootstrapped from an empty baseline, not aborted
    assert result.coverage_after is not None and result.coverage_after.classes  # real data on the later run
    [class_result] = [cr for cr in result.class_results if not cr.skipped]
    assert len(fake_client.calls) == 1
    prompt_sent = fake_client.calls[0]
    assert "findById" in prompt_sent and "findActive" in prompt_sent  # every testable method treated as uncovered


def test_pipeline_aborts_when_bootstrap_disabled_and_no_coverage_data(agent_config, demo_project):
    (demo_project / "target/site/jacoco/jacoco.xml").unlink()
    agent_config.raw["maven"]["bootstrap_when_no_coverage_data"] = False

    pipeline = AgentPipeline(agent_config, llm_client=FakeLLMClient())
    with patch.object(pipeline.maven, "run_coverage", side_effect=lambda: _fake_maven_result(["clean", "test", "jacoco:report"])):
        result = pipeline.run()

    assert result.tests_added == 0
    assert any("jacoco.xml not found" in f for f in result.failures)
