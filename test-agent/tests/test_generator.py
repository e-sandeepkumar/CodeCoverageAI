import pytest

from agent.config import AgentConfig
from agent.exceptions import LLMGenerationError
from agent.generator import CopilotBridgeLLMClient, TestGenerator
from agent.models import ClassType
from agent.parser import JavaParser
from agent.updater import TestClassAnalyzer
from tests.conftest import FakeLLMClient, SAMPLE_SERVICE_SOURCE, SAMPLE_TEST_SOURCE


def _build(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    class_info = JavaParser().parse(service_path, ClassType.SERVICE)
    test_class_info = TestClassAnalyzer().analyze(test_path)
    return class_info, test_class_info


def test_generate_missing_tests_returns_deduped_methods(tmp_path):
    class_info, test_class_info = _build(tmp_path)
    fake_client = FakeLLMClient()
    generator = TestGenerator(AgentConfig.load(), client=fake_client)

    methods, imports, tokens = generator.generate_missing_tests(class_info, test_class_info, ["findById"])

    assert len(methods) == 1
    assert methods[0].name == "testFindById_whenUserNotFound_throwsException"
    assert imports == ["static org.junit.jupiter.api.Assertions.assertThrows"]
    assert tokens > 0
    assert len(fake_client.calls) == 1
    assert "findById" in fake_client.calls[0]


def test_generate_missing_tests_skips_names_already_present(tmp_path):
    class_info, test_class_info = _build(tmp_path)
    response = (
        "// === TEST METHOD START: testFindActive_returnsAll ===\n"
        "@Test\nvoid testFindActive_returnsAll() {}\n"
        "// === TEST METHOD END ===\n"
    )
    generator = TestGenerator(AgentConfig.load(), client=FakeLLMClient(response=response))

    methods, _, _ = generator.generate_missing_tests(class_info, test_class_info, ["findActive"])

    assert methods == []


def test_generate_missing_tests_returns_early_when_nothing_uncovered(tmp_path):
    class_info, test_class_info = _build(tmp_path)
    fake_client = FakeLLMClient()
    generator = TestGenerator(AgentConfig.load(), client=fake_client)

    methods, imports, tokens = generator.generate_missing_tests(class_info, test_class_info, [])

    assert methods == [] and imports == [] and tokens == 0
    assert fake_client.calls == []  # no LLM call spent when there's nothing to generate


def test_default_provider_is_copilot_bridge(tmp_path, fake_bridge):
    class_info, test_class_info = _build(tmp_path)
    config = AgentConfig.load()
    config.raw["llm"]["copilot_bridge_url"] = fake_bridge
    generator = TestGenerator(config)  # no client injected: exercises the real factory

    methods, _, _ = generator.generate_missing_tests(class_info, test_class_info, ["findById"])

    assert isinstance(generator._get_client(), CopilotBridgeLLMClient)
    assert len(methods) == 1


def test_generate_missing_tests_corrects_hallucinated_import_package(tmp_path):
    # Real project layout: InvoiceGenerationReport actually lives in
    # .../service/, but the fake LLM response below (mirroring a real
    # observed failure) guesses it lives in .../report/ instead.
    main_dir = tmp_path / "src/main/java/com/example/demo/service"
    main_dir.mkdir(parents=True)
    (main_dir / "UserService.java").write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    (main_dir / "InvoiceGenerationReport.java").write_text(
        "package com.example.demo.service;\npublic class InvoiceGenerationReport {}\n", encoding="utf-8"
    )
    test_path = tmp_path / "src/test/java/com/example/demo/service/UserServiceTest.java"
    test_path.parent.mkdir(parents=True)
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    class_info = JavaParser().parse(main_dir / "UserService.java", ClassType.SERVICE)
    test_class_info = TestClassAnalyzer().analyze(test_path)

    response = (
        "// === IMPORTS START ===\n"
        "import com.example.demo.report.InvoiceGenerationReport;\n"
        "// === IMPORTS END ===\n\n"
        "// === TEST METHOD START: testFindById_returnsReport ===\n"
        "@Test\nvoid testFindById_returnsReport() { InvoiceGenerationReport r = mock(InvoiceGenerationReport.class); }\n"
        "// === TEST METHOD END ===\n"
    )
    config = AgentConfig.load()
    config.raw["project"]["root"] = str(tmp_path)
    generator = TestGenerator(config, client=FakeLLMClient(response=response))

    _, imports, _ = generator.generate_missing_tests(class_info, test_class_info, ["findById"])

    assert imports == ["com.example.demo.service.InvoiceGenerationReport"]


def test_unknown_provider_raises(tmp_path):
    class_info, test_class_info = _build(tmp_path)
    config = AgentConfig.load()
    config.raw["llm"]["provider"] = "bogus"
    generator = TestGenerator(config)

    with pytest.raises(LLMGenerationError, match="Unknown llm.provider 'bogus'"):
        generator.generate_missing_tests(class_info, test_class_info, ["findById"])
