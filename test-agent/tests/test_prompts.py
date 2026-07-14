from agent.models import ClassType, TestClassInfo
from agent.parser import JavaParser
from agent.prompts import build_test_generation_prompt, parse_generated_response
from agent.updater import TestClassAnalyzer
from tests.conftest import SAMPLE_CONTROLLER_SOURCE, SAMPLE_SERVICE_SOURCE, SAMPLE_TEST_SOURCE


def test_build_prompt_includes_only_uncovered_method_source(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    class_info = JavaParser().parse(service_path, ClassType.SERVICE)
    test_class_info = TestClassAnalyzer().analyze(test_path)
    uncovered = [m for m in class_info.methods if m.name == "findById"]

    prompt = build_test_generation_prompt(class_info, test_class_info, uncovered, ["null_arguments", "exceptions"])

    assert "findById" in prompt
    assert "userRepository.findById(id)" in prompt
    # The covered method's body must NOT be sent — token budget discipline.
    assert "findAllByActiveTrue" not in prompt
    assert "testFindActive_returnsAll" in prompt  # existing test shown for style
    assert "null_arguments" in prompt


def test_parse_generated_response_extracts_methods_and_imports():
    response = (
        "// === IMPORTS START ===\n"
        "import static org.mockito.Mockito.verify;\n"
        "// === IMPORTS END ===\n\n"
        "// === TEST METHOD START: testFoo ===\n"
        "@Test\nvoid testFoo() {\n    assertTrue(true);\n}\n"
        "// === TEST METHOD END ===\n\n"
        "// === TEST METHOD START: testBar ===\n"
        "@Test\nvoid testBar() {\n    assertFalse(false);\n}\n"
        "// === TEST METHOD END ===\n"
    )
    methods, imports = parse_generated_response(response)

    assert [m.name for m in methods] == ["testFoo", "testBar"]
    assert "assertTrue(true);" in methods[0].code
    assert imports == ["static org.mockito.Mockito.verify"]


def test_parse_generated_response_handles_no_imports_block():
    response = "// === TEST METHOD START: testFoo ===\n@Test\nvoid testFoo() {}\n// === TEST METHOD END ===\n"
    methods, imports = parse_generated_response(response)
    assert len(methods) == 1
    assert imports == []


def test_controller_prompt_uses_new_guidance_when_no_existing_test_file(tmp_path):
    controller_path = tmp_path / "UserController.java"
    controller_path.write_text(SAMPLE_CONTROLLER_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(controller_path, ClassType.CONTROLLER)
    test_class_info = TestClassInfo(file_path="x", exists=False)

    prompt = build_test_generation_prompt(class_info, test_class_info, list(class_info.methods), [])

    assert "fresh skeleton has been created with a class-level `mockMvc` field" in prompt
    assert "already establishes its own convention" not in prompt


def test_controller_prompt_uses_existing_guidance_when_test_file_already_exists(tmp_path):
    controller_path = tmp_path / "UserController.java"
    controller_path.write_text(SAMPLE_CONTROLLER_SOURCE, encoding="utf-8")
    test_path = tmp_path / "UserControllerTest.java"
    test_path.write_text(
        "package com.example.demo.controller;\nclass UserControllerTest {\n"
        "    @Test\n    void existing() throws Exception {\n"
        "        MockMvc mockMvc = MockMvcBuilders.standaloneSetup(userController).build();\n    }\n}\n",
        encoding="utf-8",
    )
    class_info = JavaParser().parse(controller_path, ClassType.CONTROLLER)
    test_class_info = TestClassAnalyzer().analyze(test_path)

    prompt = build_test_generation_prompt(class_info, test_class_info, list(class_info.methods), [])

    assert "already establishes its own convention" in prompt
    assert "fresh skeleton has been created" not in prompt


def test_non_controller_prompt_has_no_controller_guidance(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(service_path, ClassType.SERVICE)
    test_class_info = TestClassInfo(file_path="x", exists=False)

    prompt = build_test_generation_prompt(class_info, test_class_info, list(class_info.methods), [])

    assert "MockMvc" not in prompt
    assert "mockMvc" not in prompt
