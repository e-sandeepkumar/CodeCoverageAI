from agent.config import AgentConfig
from agent.models import ClassType, GeneratedTestMethod
from agent.parser import JavaParser
from agent.updater import TestClassAnalyzer, TestClassUpdater, find_matching_brace, locate_test_file
from tests.conftest import SAMPLE_CONTROLLER_SOURCE, SAMPLE_SERVICE_SOURCE, SAMPLE_TEST_SOURCE


def test_find_matching_brace_ignores_braces_in_strings_and_comments():
    src = 'class Foo { void bar() { String s = "{ not a brace }"; /* { } */ if (true) { } } }'
    open_idx = src.find("{")
    close_idx = find_matching_brace(src, open_idx)
    assert close_idx == len(src) - 1


def test_locate_test_file_finds_existing(demo_project):
    config = AgentConfig.load()
    config.raw["project"]["root"] = str(demo_project)
    class_info = JavaParser().parse(
        demo_project / "src/main/java/com/example/demo/service/UserService.java", ClassType.SERVICE
    )
    test_path = locate_test_file(class_info, config)
    assert test_path.name == "UserServiceTest.java"
    assert test_path.exists()


def test_analyze_existing_test_class(tmp_path):
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    info = TestClassAnalyzer().analyze(test_path)

    assert info.exists is True
    assert info.class_name == "UserServiceTest"
    assert info.existing_test_method_names == ("testFindActive_returnsAll",)
    assert info.mock_style == "mockito-standalone"


def test_analyze_missing_test_class(tmp_path):
    info = TestClassAnalyzer().analyze(tmp_path / "DoesNotExistTest.java")
    assert info.exists is False
    assert info.existing_test_method_names == ()


def test_apply_splices_new_method_without_touching_existing(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    test_path = tmp_path / "UserServiceTest.java"
    test_path.write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")

    class_info = JavaParser().parse(service_path, ClassType.SERVICE)
    test_class_info = TestClassAnalyzer().analyze(test_path)

    new_method = GeneratedTestMethod(
        name="testFindById_whenUserNotFound_throwsException",
        code=(
            "@Test\nvoid testFindById_whenUserNotFound_throwsException() {\n"
            "    when(userRepository.findById(1L)).thenReturn(Optional.empty());\n"
            "    assertThrows(IllegalArgumentException.class, () -> userService.findById(1L));\n}"
        ),
        target_method="findById",
    )

    updater = TestClassUpdater(AgentConfig.load())
    updated = updater.apply(class_info, test_class_info, test_path, [new_method], ["static org.junit.jupiter.api.Assertions.assertThrows"])

    assert "testFindActive_returnsAll" in updated  # existing test preserved
    assert "// existing happy-path test, do not touch" in updated  # comment preserved
    assert "testFindById_whenUserNotFound_throwsException" in updated  # new test inserted
    assert "import static org.junit.jupiter.api.Assertions.assertThrows;" in updated
    assert updated.count("testFindActive_returnsAll") == 1  # not duplicated
    assert test_path.read_text(encoding="utf-8") == updated  # persisted to disk


def test_apply_creates_skeleton_when_test_class_missing(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(service_path, ClassType.SERVICE)

    missing_test_path = tmp_path / "UserServiceTest.java"
    missing_test_path.unlink(missing_ok=True)
    test_class_info = TestClassAnalyzer().analyze(missing_test_path)

    new_method = GeneratedTestMethod(
        name="testFindById_returnsUser", code="@Test\nvoid testFindById_returnsUser() {\n    assertTrue(true);\n}", target_method="findById"
    )

    updater = TestClassUpdater(AgentConfig.load())
    updated = updater.apply(class_info, test_class_info, missing_test_path, [new_method], [])

    assert "class UserServiceTest" in updated
    assert "@InjectMocks" in updated
    assert "private UserRepository userRepository" in updated
    assert "testFindById_returnsUser" in updated
    assert missing_test_path.exists()


def test_apply_resolves_dependency_import_behind_a_wildcard_import(tmp_path):
    # Regression test: a source class that imports its dependency's package
    # via a wildcard ("import ...repository.*;") instead of a direct import
    # used to produce a skeleton with a @Mock field but no import for its
    # type at all, since the direct-import scan can't match a wildcard.
    repo_dir = tmp_path / "src/main/java/com/example/demo/repository"
    repo_dir.mkdir(parents=True)
    (repo_dir / "UserRepository.java").write_text(
        "package com.example.demo.repository;\npublic interface UserRepository {}\n", encoding="utf-8"
    )
    service_dir = tmp_path / "src/main/java/com/example/demo/service"
    service_dir.mkdir(parents=True)
    service_source = """package com.example.demo.service;

import com.example.demo.repository.*;
import lombok.RequiredArgsConstructor;

@RequiredArgsConstructor
public class UserService {
    private final UserRepository userRepository;

    public String findName() {
        return userRepository.toString();
    }
}
"""
    service_path = service_dir / "UserService.java"
    service_path.write_text(service_source, encoding="utf-8")

    class_info = JavaParser().parse(service_path, ClassType.SERVICE)
    missing_test_path = tmp_path / "UserServiceTest.java"
    test_class_info = TestClassAnalyzer().analyze(missing_test_path)
    new_method = GeneratedTestMethod(name="testX", code="@Test\nvoid testX() {\n    assertTrue(true);\n}", target_method="findName")

    config = AgentConfig.load()
    config.raw["project"]["root"] = str(tmp_path)
    updater = TestClassUpdater(config)
    updated = updater.apply(class_info, test_class_info, missing_test_path, [new_method], [])

    assert "import com.example.demo.repository.UserRepository;" in updated
    assert "private UserRepository userRepository;" in updated


def test_apply_creates_mockmvc_skeleton_for_controller(tmp_path):
    controller_path = tmp_path / "UserController.java"
    controller_path.write_text(SAMPLE_CONTROLLER_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(controller_path, ClassType.CONTROLLER)

    missing_test_path = tmp_path / "UserControllerTest.java"
    test_class_info = TestClassAnalyzer().analyze(missing_test_path)

    new_method = GeneratedTestMethod(
        name="testFindById_returnsUser",
        code="@Test\nvoid testFindById_returnsUser() throws Exception {\n    mockMvc.perform(get(\"/users/1\"));\n}",
        target_method="findById",
    )

    updater = TestClassUpdater(AgentConfig.load())
    updated = updater.apply(class_info, test_class_info, missing_test_path, [new_method], [])

    assert "private MockMvc mockMvc;" in updated
    assert "@BeforeEach" in updated
    assert "mockMvc = MockMvcBuilders.standaloneSetup(userController).build();" in updated
    assert "import org.springframework.test.web.servlet.MockMvc;" in updated
    assert "import org.springframework.test.web.servlet.setup.MockMvcBuilders;" in updated
    assert "testFindById_returnsUser" in updated


def test_apply_skeleton_for_non_controller_has_no_mockmvc(tmp_path):
    service_path = tmp_path / "UserService.java"
    service_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(service_path, ClassType.SERVICE)

    missing_test_path = tmp_path / "UserServiceTest.java"
    test_class_info = TestClassAnalyzer().analyze(missing_test_path)
    new_method = GeneratedTestMethod(name="testX", code="@Test\nvoid testX() {\n    assertTrue(true);\n}", target_method="findById")

    updater = TestClassUpdater(AgentConfig.load())
    updated = updater.apply(class_info, test_class_info, missing_test_path, [new_method], [])

    assert "MockMvc" not in updated
    assert "@BeforeEach" not in updated
