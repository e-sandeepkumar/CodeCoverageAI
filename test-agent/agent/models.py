"""Shared data model for the Intelligent Test Case Agent.

Every module communicates through these dataclasses instead of raw
dicts/strings so the pipeline stays type-safe and backend-agnostic
(tree-sitter vs. javalang, LLM provider, etc.).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class ClassType(str, Enum):
    CONTROLLER = "CONTROLLER"
    SERVICE = "SERVICE"
    REPOSITORY = "REPOSITORY"
    UTIL = "UTIL"
    CONFIGURATION = "CONFIGURATION"
    IGNORED = "IGNORED"  # DTO / Entity / Model / Constants / unknown


@dataclass(frozen=True)
class ParameterInfo:
    name: str
    type: str


@dataclass(frozen=True)
class FieldInfo:
    name: str
    type: str
    annotations: tuple[str, ...] = field(default_factory=tuple)
    is_constructor_injected: bool = False


@dataclass(frozen=True)
class MethodInfo:
    name: str
    return_type: str
    parameters: tuple[ParameterInfo, ...] = field(default_factory=tuple)
    modifiers: tuple[str, ...] = field(default_factory=tuple)
    annotations: tuple[str, ...] = field(default_factory=tuple)
    throws: tuple[str, ...] = field(default_factory=tuple)
    start_line: int = 0
    end_line: int = 0
    branch_count: int = 0
    source: str = ""

    @property
    def signature(self) -> str:
        params = ",".join(p.type for p in self.parameters)
        return f"{self.name}({params})"

    @property
    def is_public(self) -> bool:
        return "public" in self.modifiers

    @property
    def is_testable(self) -> bool:
        skip = {"toString", "hashCode", "equals", "getClass"}
        return (
            self.is_public
            and self.name not in skip
            and "abstract" not in self.modifiers
        )


@dataclass
class ClassInfo:
    file_path: str
    file_hash: str
    package: str
    class_name: str
    class_type: ClassType
    imports: tuple[str, ...] = field(default_factory=tuple)
    annotations: tuple[str, ...] = field(default_factory=tuple)
    superclass: Optional[str] = None
    interfaces: tuple[str, ...] = field(default_factory=tuple)
    fields: tuple[FieldInfo, ...] = field(default_factory=tuple)
    methods: tuple[MethodInfo, ...] = field(default_factory=tuple)
    source: str = ""

    @property
    def qualified_name(self) -> str:
        return f"{self.package}.{self.class_name}" if self.package else self.class_name

    @property
    def constructor_dependencies(self) -> tuple[FieldInfo, ...]:
        return tuple(f for f in self.fields if f.is_constructor_injected)

    @property
    def dependency_fields(self) -> tuple[FieldInfo, ...]:
        """Fields that are realistic @Mock candidates: constructor-injected,
        or field-injected via @Autowired/@Resource. DAOImpl classes in
        particular are commonly written with field injection rather than
        constructor injection, so constructor_dependencies alone would miss
        their JdbcTemplate/NamedParameterJdbcTemplate fields."""
        injectable_annotations = {"Autowired", "Resource"}
        return tuple(
            f for f in self.fields if f.is_constructor_injected or (set(f.annotations) & injectable_annotations)
        )

    def method_by_signature(self, signature: str) -> Optional[MethodInfo]:
        for m in self.methods:
            if m.signature == signature or m.name == signature:
                return m
        return None


@dataclass
class TestClassInfo:
    __test__ = False  # not a pytest test class, just named Test*

    file_path: str
    exists: bool
    package: str = ""
    class_name: str = ""
    imports: tuple[str, ...] = field(default_factory=tuple)
    existing_test_method_names: tuple[str, ...] = field(default_factory=tuple)
    mock_style: str = "mockito-standalone"  # or "mockito-spring", "unknown"
    inject_mocks_field: str = ""
    source: str = ""


@dataclass(frozen=True)
class CoverageMetrics:
    line_covered: int = 0
    line_missed: int = 0
    branch_covered: int = 0
    branch_missed: int = 0
    method_covered: int = 0
    method_missed: int = 0

    @staticmethod
    def _pct(covered: int, missed: int) -> float:
        total = covered + missed
        return round(100.0 * covered / total, 2) if total else 100.0

    @property
    def line_pct(self) -> float:
        return self._pct(self.line_covered, self.line_missed)

    @property
    def branch_pct(self) -> float:
        return self._pct(self.branch_covered, self.branch_missed)

    @property
    def method_pct(self) -> float:
        return self._pct(self.method_covered, self.method_missed)


@dataclass
class ClassCoverage:
    class_qualified_name: str
    metrics: CoverageMetrics
    uncovered_methods: tuple[str, ...] = field(default_factory=tuple)
    covered_methods: tuple[str, ...] = field(default_factory=tuple)
    uncovered_lines: tuple[int, ...] = field(default_factory=tuple)


@dataclass
class CoverageReport:
    classes: dict[str, ClassCoverage] = field(default_factory=dict)
    overall: CoverageMetrics = field(default_factory=CoverageMetrics)

    def for_class(self, qualified_name: str) -> Optional[ClassCoverage]:
        return self.classes.get(qualified_name)


@dataclass
class GeneratedTestMethod:
    name: str
    code: str
    target_method: str
    category: str = "generated"  # e.g. "edge-case", "exception", "happy-path"


@dataclass
class ClassResult:
    class_info: ClassInfo
    test_class_path: str
    test_class_created: bool
    methods_added: list[str] = field(default_factory=list)
    tokens_estimated: int = 0
    skipped: bool = False
    skip_reason: str = ""


@dataclass
class PipelineResult:
    project_name: str
    files_analyzed: int = 0
    files_modified: int = 0
    tests_added: int = 0
    coverage_before: Optional[CoverageReport] = None
    coverage_after: Optional[CoverageReport] = None
    execution_seconds: float = 0.0
    tokens_estimated: int = 0
    llm_calls_made: int = 0
    retry_count: int = 0
    failures: list[str] = field(default_factory=list)
    class_results: list[ClassResult] = field(default_factory=list)
    backup_branch: Optional[str] = None
    jacoco_plugin_added: bool = False
