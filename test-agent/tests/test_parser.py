from pathlib import Path

import pytest

from agent.models import ClassType
from agent.parser import TREE_SITTER_AVAILABLE, JavaParser, ProjectScanner
from tests.conftest import SAMPLE_SERVICE_SOURCE


class _FakeConfig:
    raw = {
        "scanning": {
            "ignore_annotations": ["Entity"],
            "ignore_name_suffixes": ["Dto", "Entity"],
            "ignore_path_fragments": ["/dto/"],
            "include_types": {
                "controller": {"annotations": ["RestController", "Controller"], "name_suffixes": ["Controller"]},
                "service": {"annotations": ["Service"], "name_suffixes": ["Service"]},
                "repository": {"annotations": ["Repository"], "name_suffixes": ["Repository"]},
                "util": {"annotations": [], "name_suffixes": ["Util", "Utils"]},
                "configuration": {"annotations": ["Configuration"], "name_suffixes": ["Config"]},
            },
        }
    }


def test_classify_service_by_annotation():
    scanner = ProjectScanner(_FakeConfig())
    assert scanner.classify(SAMPLE_SERVICE_SOURCE, Path("UserService.java")) == ClassType.SERVICE


def test_classify_ignores_entity():
    source = "package x;\n@Entity\npublic class User {}\n"
    scanner = ProjectScanner(_FakeConfig())
    assert scanner.classify(source, Path("User.java")) == ClassType.IGNORED


def test_classify_ignores_dto_by_suffix():
    source = "package x;\npublic class UserDto {}\n"
    scanner = ProjectScanner(_FakeConfig())
    assert scanner.classify(source, Path("UserDto.java")) == ClassType.IGNORED


def test_classify_controller_by_suffix():
    source = "package x;\npublic class OrderController {}\n"
    scanner = ProjectScanner(_FakeConfig())
    assert scanner.classify(source, Path("OrderController.java")) == ClassType.CONTROLLER


def test_parse_extracts_package_imports_fields_methods(tmp_path):
    file_path = tmp_path / "UserService.java"
    file_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")

    parser = JavaParser()
    info = parser.parse(file_path, ClassType.SERVICE)

    assert info.package == "com.example.demo.service"
    assert info.class_name == "UserService"
    assert "com.example.demo.repository.UserRepository" in info.imports
    assert len(info.fields) == 1
    assert info.fields[0].name == "userRepository"
    assert info.fields[0].is_constructor_injected is True

    method_names = {m.name for m in info.methods}
    assert method_names == {"findById", "findActive"}

    find_by_id = info.method_by_signature("findById(Long)")
    assert find_by_id is not None
    assert find_by_id.branch_count == 1
    assert "userRepository.findById" in find_by_id.source


def test_parse_with_javalang_backend_directly(tmp_path):
    """Forces the javalang path regardless of whether tree-sitter happens to
    be installed in the environment running this test, so backend selection
    at runtime can't silently skip coverage of either implementation."""
    file_path = tmp_path / "UserService.java"
    file_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")

    parser = JavaParser()
    info = parser._parse_with_javalang(SAMPLE_SERVICE_SOURCE, file_path, "hash", ClassType.SERVICE)

    assert info.class_name == "UserService"
    assert len(info.fields) == 1
    assert info.fields[0].name == "userRepository"
    assert info.fields[0].is_constructor_injected is True
    assert {m.name for m in info.methods} == {"findById", "findActive"}


@pytest.mark.skipif(not TREE_SITTER_AVAILABLE, reason="tree-sitter / tree-sitter-java not installed")
def test_parse_with_tree_sitter_backend_directly(tmp_path):
    """Regression test: constructor_param_names used to be collected in the
    same single pass that processes fields, so a field declared before the
    constructor (the normal Java convention) was always seen as NOT
    constructor-injected — silently producing skeletons missing @Mock
    fields. Only catches this when tree-sitter is actually installed."""
    file_path = tmp_path / "UserService.java"
    file_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")

    parser = JavaParser()
    info = parser._parse_with_tree_sitter(SAMPLE_SERVICE_SOURCE, file_path, "hash", ClassType.SERVICE)

    assert info.class_name == "UserService"
    assert len(info.fields) == 1
    assert info.fields[0].name == "userRepository"
    assert info.fields[0].is_constructor_injected is True
    assert {m.name for m in info.methods} == {"findById", "findActive"}


def test_parse_caches_unchanged_files(tmp_path):
    from agent.cache import AgentCache

    file_path = tmp_path / "UserService.java"
    file_path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")

    cache = AgentCache(tmp_path / ".cache", enabled=True)
    parser = JavaParser(cache=cache)

    first = parser.parse(file_path, ClassType.SERVICE)
    assert cache.is_unchanged(first.file_hash)

    second = parser.parse(file_path, ClassType.SERVICE)
    assert second.file_hash == first.file_hash
    assert second.class_name == first.class_name
