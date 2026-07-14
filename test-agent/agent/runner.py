"""Maven execution and simple automatic failure recovery (Step 4, Step 9).

``MavenRunner`` shells out to the real Maven build — coverage numbers and
test results are never simulated. ``ImportAutoFixer`` handles the class of
failures that are mechanical and safe to fix without another LLM call
(missing imports); anything else is surfaced to the caller so the
orchestration layer can decide whether to spend an LLM repair call or give
up after the configured retry budget.
"""
from __future__ import annotations

import logging
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from agent.config import AgentConfig
from agent.exceptions import MavenExecutionError
from agent.project_index import ProjectClassIndex

logger = logging.getLogger(__name__)


@dataclass
class MavenResult:
    success: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    goals: list[str] = field(default_factory=list)


@dataclass
class FailureInfo:
    file: str
    line: int
    message: str
    error_type: str  # "compilation" | "test_failure"


_COMPILE_ERROR_HEADER_RE = re.compile(r"^\[ERROR]\s+(?P<file>[^:\[]+\.java):\[(?P<line>\d+)[,\d]*]\s*(?P<message>.*)$")
_TEST_FAILURE_RE = re.compile(r"\[ERROR]\s+(?P<test>[\w.]+#?\w*)\s+Time elapsed.*?<<<\s*(?P<kind>FAILURE|ERROR)!?\s*\n(?P<message>.+)", re.MULTILINE)

# Deterministic fixes for the handful of symbols that account for most
# "cannot find symbol" errors in generated JUnit 5 + Mockito code.
COMMON_IMPORT_FIXES: dict[str, str] = {
    "Test": "org.junit.jupiter.api.Test",
    "BeforeEach": "org.junit.jupiter.api.BeforeEach",
    "AfterEach": "org.junit.jupiter.api.AfterEach",
    "ExtendWith": "org.junit.jupiter.api.extension.ExtendWith",
    "ParameterizedTest": "org.junit.jupiter.params.ParameterizedTest",
    "ValueSource": "org.junit.jupiter.params.provider.ValueSource",
    "MockitoExtension": "org.mockito.junit.jupiter.MockitoExtension",
    "Mock": "org.mockito.Mock",
    "InjectMocks": "org.mockito.InjectMocks",
    "Mockito": "org.mockito.Mockito",
    "ArgumentMatchers": "org.mockito.ArgumentMatchers",
    "ArgumentCaptor": "org.mockito.ArgumentCaptor",
    "assertEquals": "static org.junit.jupiter.api.Assertions.assertEquals",
    "assertTrue": "static org.junit.jupiter.api.Assertions.assertTrue",
    "assertFalse": "static org.junit.jupiter.api.Assertions.assertFalse",
    "assertNull": "static org.junit.jupiter.api.Assertions.assertNull",
    "assertNotNull": "static org.junit.jupiter.api.Assertions.assertNotNull",
    "assertThrows": "static org.junit.jupiter.api.Assertions.assertThrows",
    "assertAll": "static org.junit.jupiter.api.Assertions.assertAll",
    "assertIterableEquals": "static org.junit.jupiter.api.Assertions.assertIterableEquals",
    "when": "static org.mockito.Mockito.when",
    "verify": "static org.mockito.Mockito.verify",
    "times": "static org.mockito.Mockito.times",
    "never": "static org.mockito.Mockito.never",
    "any": "static org.mockito.ArgumentMatchers.any",
    "anyLong": "static org.mockito.ArgumentMatchers.anyLong",
    "anyString": "static org.mockito.ArgumentMatchers.anyString",
    "eq": "static org.mockito.ArgumentMatchers.eq",
    "doThrow": "static org.mockito.Mockito.doThrow",
    "doReturn": "static org.mockito.Mockito.doReturn",
    "List": "java.util.List",
    "ArrayList": "java.util.ArrayList",
    "Map": "java.util.Map",
    "Set": "java.util.Set",
    "Optional": "java.util.Optional",
    "Arrays": "java.util.Arrays",
    "Collections": "java.util.Collections",
    "Pageable": "org.springframework.data.domain.Pageable",
    "PageRequest": "org.springframework.data.domain.PageRequest",
    "Page": "org.springframework.data.domain.Page",
    "HttpStatus": "org.springframework.http.HttpStatus",
    "ResponseEntity": "org.springframework.http.ResponseEntity",
    "MockMvc": "org.springframework.test.web.servlet.MockMvc",
}

_CANNOT_FIND_SYMBOL_RE = re.compile(r"cannot find symbol.*?symbol:\s+\w+\s+(\w+)", re.DOTALL)


class MavenRunner:
    def __init__(self, config: AgentConfig):
        self.config = config

    def run_coverage(self) -> MavenResult:
        goals = list(self.config.get("maven.coverage_goal", ["clean", "test", "jacoco:report"]))
        if self.config.get("maven.ignore_preexisting_test_failures", True):
            # By default Maven aborts the whole reactor build on the first
            # test failure, which stops it before jacoco:report ever runs —
            # even though JaCoCo only needs the JVM to run, not the tests to
            # pass. Without this, a project with ANY pre-existing failing
            # test could never get baseline coverage measured at all. This
            # only applies to the coverage run; run_tests() below (which
            # verifies the agent's own newly generated tests) deliberately
            # does NOT set this, so a newly generated test that actually
            # fails still fails the retry loop as intended.
            goals.append("-Dmaven.test.failure.ignore=true")
        return self._run(goals)

    def run_tests(self) -> MavenResult:
        return self._run(self.config.get("maven.test_goal", ["test"]))

    def _run(self, goals: list[str]) -> MavenResult:
        executable = self.config.get("maven.executable", "mvn")
        timeout = self.config.get("maven.timeout_seconds", 1800)
        cmd = [executable] + goals
        logger.info("Running: %s (cwd=%s)", " ".join(cmd), self.config.project_root)

        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.config.project_root,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise MavenExecutionError(f"Maven executable not found: {executable}") from exc
        except subprocess.TimeoutExpired as exc:
            raise MavenExecutionError(f"Maven run timed out after {timeout}s: {' '.join(cmd)}") from exc

        duration = time.monotonic() - start
        result = MavenResult(
            success=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_seconds=duration,
            goals=goals,
        )
        logger.info("Maven %s finished in %.1fs (exit=%d)", " ".join(goals), duration, proc.returncode)
        return result

    @staticmethod
    def parse_failures(result: MavenResult) -> list[FailureInfo]:
        failures: list[FailureInfo] = MavenRunner._parse_compilation_errors(result.stdout)
        for match in _TEST_FAILURE_RE.finditer(result.stdout):
            failures.append(
                FailureInfo(
                    file=match.group("test").strip(),
                    line=0,
                    message=match.group("message").strip().splitlines()[0],
                    error_type="test_failure",
                )
            )
        return failures

    @staticmethod
    def _parse_compilation_errors(stdout: str) -> list[FailureInfo]:
        """Groups a compile-error header line with its "symbol:"/"location:"
        continuation lines, since javac splits the useful detail (the
        missing symbol name) onto the following line(s)."""
        lines = stdout.splitlines()
        failures: list[FailureInfo] = []
        i = 0
        while i < len(lines):
            header = _COMPILE_ERROR_HEADER_RE.match(lines[i])
            if not header:
                i += 1
                continue

            message_lines = [header.group("message")]
            j = i + 1
            while j < len(lines):
                stripped = lines[j].strip()
                if _COMPILE_ERROR_HEADER_RE.match(lines[j]):
                    break
                if stripped.startswith("[ERROR]"):
                    message_lines.append(stripped[len("[ERROR]"):].strip())
                elif stripped.startswith("symbol:") or stripped.startswith("location:"):
                    message_lines.append(stripped)
                else:
                    break
                j += 1

            failures.append(
                FailureInfo(
                    file=header.group("file").strip(),
                    line=int(header.group("line")),
                    message="\n".join(message_lines),
                    error_type="compilation",
                )
            )
            i = j

        return failures


class ImportAutoFixer:
    """Deterministic fix for the most common class of failure: a missing
    import for a well-known JUnit/Mockito/JDK/Spring symbol."""

    @staticmethod
    def try_fix(test_file_path: Path, failures: list[FailureInfo], project_index: Optional[ProjectClassIndex] = None) -> bool:
        relevant = [f for f in failures if f.error_type == "compilation" and Path(f.file).name == test_file_path.name]
        if not relevant:
            return False

        missing_symbols: set[str] = set()
        for failure in relevant:
            match = _CANNOT_FIND_SYMBOL_RE.search(failure.message)
            if match:
                missing_symbols.add(match.group(1))

        fixable: dict[str, str] = {}
        for sym in missing_symbols:
            if sym in COMMON_IMPORT_FIXES:
                fixable[sym] = COMMON_IMPORT_FIXES[sym]
            elif project_index is not None:
                # Not a well-known JUnit/Mockito/JDK/Spring symbol — check
                # whether it's a project-specific type the generator simply
                # forgot to import (as opposed to hallucinating a wrong
                # package for it, which generator.py already corrects
                # before the import ever reaches the file).
                resolved = project_index.resolve(sym)
                if resolved:
                    fixable[sym] = resolved
        if not fixable:
            return False

        source = test_file_path.read_text(encoding="utf-8")
        existing_import_lines = {ln.strip() for ln in source.splitlines() if ln.strip().startswith("import ")}
        additions = [f"import {imp};" for imp in fixable.values() if f"import {imp};" not in existing_import_lines]
        if not additions:
            return False

        lines = source.splitlines(keepends=True)
        import_line_indices = [i for i, ln in enumerate(lines) if ln.strip().startswith("import ")]
        package_line_indices = [i for i, ln in enumerate(lines) if ln.strip().startswith("package ")]
        insert_at = (import_line_indices[-1] + 1) if import_line_indices else (package_line_indices[-1] + 1 if package_line_indices else 0)
        lines.insert(insert_at, "".join(f"{a}\n" for a in additions))

        test_file_path.write_text("".join(lines), encoding="utf-8")
        logger.info("Auto-fixed %d missing import(s) in %s: %s", len(additions), test_file_path, additions)
        return True
