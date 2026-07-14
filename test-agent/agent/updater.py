"""Surgical test-class updates (Step 3 and Step 6).

The one hard rule enforced end-to-end here: **never regenerate a whole test
file**. Existing imports, formatting, comments, and test methods are left
byte-for-byte untouched; only new methods (and any genuinely new imports)
are spliced in. If no test class exists yet, a minimal, idiomatic skeleton
is created instead.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from agent.config import AgentConfig
from agent.exceptions import TestUpdateError
from agent.models import ClassInfo, GeneratedTestMethod, TestClassInfo
from agent.parser import JavaParser
from agent.models import ClassType
from agent.project_index import ProjectClassIndex

logger = logging.getLogger(__name__)

_TEST_ANNOTATIONS = {"Test", "ParameterizedTest", "RepeatedTest"}
_SPRING_MOCKBEAN_IMPORT = "org.springframework.boot.test.mock.mockito.MockBean"
_MOCKITO_EXTENSION_IMPORT = "org.mockito.junit.jupiter.MockitoExtension"


def locate_test_file(class_info: ClassInfo, config: AgentConfig) -> Path:
    """Mirrors src/main/java/.../Foo.java -> src/test/java/.../FooTest.java."""
    source_path = Path(class_info.file_path)
    try:
        relative = source_path.relative_to(config.main_source_dir)
    except ValueError as exc:
        raise TestUpdateError(f"{source_path} is not under {config.main_source_dir}") from exc

    candidate = config.test_source_dir / relative.parent / f"{class_info.class_name}Test.java"
    if candidate.exists():
        return candidate

    alt = config.test_source_dir / relative.parent / f"{class_info.class_name}Tests.java"
    if alt.exists():
        return alt

    return candidate  # doesn't exist yet; caller creates it


class TestClassAnalyzer:
    """Parses an existing test class into a TestClassInfo, reusing the same
    JavaParser backend used for production code (no second parser to maintain)."""

    __test__ = False  # not a pytest test class, just named Test*

    def __init__(self, java_parser: Optional[JavaParser] = None):
        self._parser = java_parser or JavaParser(cache=None)

    def analyze(self, test_file_path: Path) -> TestClassInfo:
        if not test_file_path.exists():
            return TestClassInfo(file_path=str(test_file_path), exists=False)

        class_info = self._parser.parse(test_file_path, ClassType.IGNORED)
        test_method_names = tuple(
            m.name for m in class_info.methods if set(m.annotations) & _TEST_ANNOTATIONS
        )

        mock_style = "unknown"
        if _SPRING_MOCKBEAN_IMPORT in class_info.imports:
            mock_style = "mockito-spring"
        elif _MOCKITO_EXTENSION_IMPORT in class_info.imports or any(i.startswith("org.mockito") for i in class_info.imports):
            mock_style = "mockito-standalone"

        inject_mocks_field = next((f.name for f in class_info.fields if "InjectMocks" in f.annotations), "")

        return TestClassInfo(
            file_path=str(test_file_path),
            exists=True,
            package=class_info.package,
            class_name=class_info.class_name,
            imports=class_info.imports,
            existing_test_method_names=test_method_names,
            mock_style=mock_style,
            inject_mocks_field=inject_mocks_field,
            source=class_info.source,
        )


def find_matching_brace(source: str, open_idx: int) -> int:
    """Returns the index of the '}' matching the '{' at open_idx, skipping
    over string/char literals and comments so braces inside them (e.g. in
    assertion messages or JSON fixtures) don't throw off the count."""
    depth = 0
    i = open_idx
    n = len(source)
    while i < n:
        c = source[i]
        if c == '"':
            i += 1
            while i < n and source[i] != '"':
                i += 2 if source[i] == "\\" else 1
            i += 1
            continue
        if c == "'":
            i += 1
            while i < n and source[i] != "'":
                i += 2 if source[i] == "\\" else 1
            i += 1
            continue
        if c == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


class TestClassUpdater:
    __test__ = False  # not a pytest test class, just named Test*

    def __init__(self, config: AgentConfig):
        self.config = config
        self._project_index = ProjectClassIndex(config.main_source_dir)

    def apply(
        self,
        class_info: ClassInfo,
        test_class_info: TestClassInfo,
        test_file_path: Path,
        new_methods: list[GeneratedTestMethod],
        new_imports: list[str],
    ) -> str:
        if not new_methods:
            return test_class_info.source

        if not test_class_info.exists:
            content = self._render_skeleton(class_info, new_methods, new_imports)
        else:
            content = self._splice_into_existing(test_class_info, new_methods, new_imports)

        test_file_path.parent.mkdir(parents=True, exist_ok=True)
        test_file_path.write_text(content, encoding="utf-8")
        logger.info("Updated %s with %d new test method(s)", test_file_path, len(new_methods))
        return content

    # ------------------------------------------------------------------
    def _splice_into_existing(
        self, test_class_info: TestClassInfo, new_methods: list[GeneratedTestMethod], new_imports: list[str]
    ) -> str:
        source = test_class_info.source
        class_decl_idx = source.find(f"class {test_class_info.class_name}")
        if class_decl_idx == -1:
            raise TestUpdateError(f"Could not locate 'class {test_class_info.class_name}' in {test_class_info.file_path}")

        open_brace_idx = source.find("{", class_decl_idx)
        if open_brace_idx == -1:
            raise TestUpdateError(f"Could not locate class body in {test_class_info.file_path}")

        close_brace_idx = find_matching_brace(source, open_brace_idx)
        if close_brace_idx == -1:
            raise TestUpdateError(f"Unbalanced braces in {test_class_info.file_path}")

        existing_names = set(test_class_info.existing_test_method_names)
        methods_to_insert = [m for m in new_methods if m.name not in existing_names]
        if not methods_to_insert:
            return source

        indent = "    "
        block = "\n" + "\n\n".join(f"{indent}{self._indent_method(m.code, indent)}" for m in methods_to_insert) + "\n"

        # Insert right before the class's closing brace, preserving whatever
        # whitespace already precedes it.
        updated = source[:close_brace_idx] + block + source[close_brace_idx:]

        if new_imports:
            updated = self._insert_imports(updated, new_imports)

        return updated

    @staticmethod
    def _indent_method(code: str, indent: str) -> str:
        lines = code.strip("\n").splitlines()
        return ("\n" + indent).join(lines)

    @staticmethod
    def _insert_imports(source: str, new_imports: list[str]) -> str:
        existing_import_lines = {ln.strip() for ln in source.splitlines() if ln.strip().startswith("import ")}
        additions = [f"import {imp};" for imp in new_imports if f"import {imp};" not in existing_import_lines]
        if not additions:
            return source

        import_lines = [i for i, ln in enumerate(source.splitlines()) if ln.strip().startswith("import ")]
        lines = source.splitlines(keepends=True)
        if import_lines:
            insert_at = import_lines[-1] + 1
        else:
            # No imports yet: insert right after the package declaration, or at the top.
            pkg_lines = [i for i, ln in enumerate(lines) if ln.strip().startswith("package ")]
            insert_at = pkg_lines[-1] + 1 if pkg_lines else 0

        addition_text = "".join(f"{imp}\n" for imp in additions)
        lines.insert(insert_at, addition_text)
        return "".join(lines)

    # ------------------------------------------------------------------
    def _render_skeleton(
        self, class_info: ClassInfo, new_methods: list[GeneratedTestMethod], new_imports: list[str]
    ) -> str:
        test_class_name = f"{class_info.class_name}Test"
        field_name = class_info.class_name[0].lower() + class_info.class_name[1:]

        base_imports = {
            "org.junit.jupiter.api.Test",
            "org.junit.jupiter.api.extension.ExtendWith",
            "org.mockito.InjectMocks",
            "org.mockito.Mock",
            "org.mockito.junit.jupiter.MockitoExtension",
            "static org.junit.jupiter.api.Assertions.assertEquals",
            "static org.junit.jupiter.api.Assertions.assertThrows",
            "static org.junit.jupiter.api.Assertions.assertTrue",
            "static org.mockito.Mockito.mock",
            "static org.mockito.Mockito.verify",
            "static org.mockito.Mockito.when",
            class_info.qualified_name,
        }
        mock_field_lines = []
        for dep in class_info.dependency_fields:
            mock_field_lines.append(f"    @Mock\n    private {dep.type} {dep.name};")
            resolved_import = next((imp for imp in class_info.imports if imp.endswith(f".{dep.type}")), None)
            if not resolved_import:
                # A direct "import x.y.Type;" isn't always present — the
                # source class may import the type via a wildcard
                # ("import x.y.repository.*;"), which the scan above can't
                # match against. Fall back to the project-wide index, which
                # resolves by simple name regardless of how it was imported.
                resolved_import = self._project_index.resolve(dep.type)
            if resolved_import:
                base_imports.add(resolved_import)
        mock_fields = "\n".join(mock_field_lines)

        indent = "    "
        methods_block = "\n\n".join(f"{indent}{self._indent_method(m.code, indent)}" for m in new_methods)

        if class_info.class_type == ClassType.CONTROLLER:
            # Controller tests need MockMvc to actually exercise request
            # mappings. Standalone setup (MockMvcBuilders.standaloneSetup)
            # is used rather than @WebMvcTest: it needs no Spring context
            # slicing/security config wiring in the generated skeleton, and
            # still gives generated methods a real `mockMvc` field to call
            # mockMvc.perform(...) against — the prompt tells the LLM this
            # field exists (see prompts.py's _CONTROLLER_GUIDANCE_NEW).
            base_imports |= {
                "org.springframework.test.web.servlet.MockMvc",
                "org.springframework.test.web.servlet.setup.MockMvcBuilders",
                "org.junit.jupiter.api.BeforeEach",
            }
            all_imports = sorted(base_imports | set(new_imports))
            import_lines = "\n".join(f"import {imp};" for imp in all_imports)

            return f"""package {class_info.package};

{import_lines}

@ExtendWith(MockitoExtension.class)
class {test_class_name} {{

{mock_fields}

    @InjectMocks
    private {class_info.class_name} {field_name};

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {{
        mockMvc = MockMvcBuilders.standaloneSetup({field_name}).build();
    }}

{methods_block}
}}
"""

        all_imports = sorted(base_imports | set(new_imports))
        import_lines = "\n".join(f"import {imp};" for imp in all_imports)

        return f"""package {class_info.package};

{import_lines}

@ExtendWith(MockitoExtension.class)
class {test_class_name} {{

{mock_fields}

    @InjectMocks
    private {class_info.class_name} {field_name};

{methods_block}
}}
"""
