"""Orchestration and CLI entrypoint.

Implements the Step 1 → Step 10 workflow from the spec as a sequence of
small, independently testable steps on ``AgentPipeline``. When LangGraph is
installed, ``run()`` wires those same steps into a ``StateGraph`` so the
workflow is visualizable/resumable as a graph; otherwise it falls back to
calling the steps directly in order. Either path produces an identical
``PipelineResult`` — LangGraph is orchestration sugar here, not a load-bearing
dependency.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any, Optional, TypedDict

from agent.cache import AgentCache
from agent.config import AgentConfig
from agent.coverage import parse_jacoco_xml
from agent.dao_generator import DeterministicDaoTestGenerator
from agent.exceptions import CoverageDataMissingError, GitOperationError, LLMGenerationError, MavenExecutionError, ParsingError, PomModificationError, TestAgentError
from agent.generator import LLMClient, TestGenerator, estimate_cost_usd
from agent.git_manager import GitManager
from agent.logging_config import configure_logging
from agent.models import ClassInfo, ClassResult, CoverageReport, PipelineResult
from agent.parser import JavaParser, ProjectScanner
from agent.pom_manager import PomManager
from agent.project_index import ProjectClassIndex
from agent.report import write_report
from agent.runner import ImportAutoFixer, MavenRunner
from agent.updater import TestClassAnalyzer, TestClassUpdater, locate_test_file

logger = logging.getLogger(__name__)


class PipelineState(TypedDict, total=False):
    result: PipelineResult
    class_infos: list[ClassInfo]
    before_coverage: CoverageReport
    changed_test_files: set[Path]


class AgentPipeline:
    """Wires parser -> coverage -> generator -> updater -> runner -> report
    together. Each `_step_*` method is a self-contained unit so it can be
    used as a LangGraph node or called directly."""

    def __init__(self, config: AgentConfig, llm_client: Optional[LLMClient] = None):
        self.config = config
        self.cache = AgentCache(config.cache_dir, enabled=config.get("cache.enabled", True))
        self.scanner = ProjectScanner(config)
        self.parser = JavaParser(cache=self.cache)
        self.test_analyzer = TestClassAnalyzer(self.parser)
        self.generator = TestGenerator(config, client=llm_client)
        self.dao_generator = DeterministicDaoTestGenerator()
        self.updater = TestClassUpdater(config)
        self.maven = MavenRunner(config)
        self.pom_manager = PomManager(config.project_root)
        self.project_index = ProjectClassIndex(config.main_source_dir)
        self.git: Optional[GitManager] = None
        if config.get("git.enabled", True):
            try:
                self.git = GitManager(
                    config.project_root,
                    enabled=True,
                    backup_prefix=config.get("git.backup_branch_prefix", "test-agent-backup"),
                )
            except GitOperationError as exc:
                logger.warning("Git integration disabled: %s", exc)
                self.git = None

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    def _step_backup(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        if self.git:
            try:
                result.backup_branch = self.git.create_backup_branch()
            except GitOperationError as exc:
                logger.warning("Could not create backup branch: %s", exc)
                result.failures.append(f"git backup: {exc}")
        return state

    def _step_ensure_jacoco(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        if not self.config.get("maven.auto_add_jacoco_plugin", True):
            return state
        try:
            added = self.pom_manager.ensure_jacoco_plugin(version=self.config.get("maven.jacoco_plugin_version", "0.8.12"))
            if added:
                result.jacoco_plugin_added = True
        except PomModificationError as exc:
            logger.warning("Could not add jacoco-maven-plugin to pom.xml: %s", exc)
            result.failures.append(f"pom.xml: {exc}")
        return state

    def _step_scan_and_parse(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        classified = self.scanner.scan()
        result.files_analyzed = len(classified)

        class_infos: list[ClassInfo] = []
        for path, class_type in classified:
            try:
                class_infos.append(self.parser.parse(path, class_type))
            except ParsingError as exc:
                logger.warning("Skipping unparseable file: %s", exc)
                result.failures.append(str(exc))
        state["class_infos"] = class_infos
        return state

    def _step_baseline_coverage(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        try:
            self.maven.run_coverage()
        except MavenExecutionError as exc:
            logger.warning("Baseline coverage run reported an error (continuing to check for a report anyway): %s", exc)

        try:
            before = parse_jacoco_xml(self.config.jacoco_report_path)
        except CoverageDataMissingError as exc:
            if not self.config.get("maven.bootstrap_when_no_coverage_data", True):
                raise
            # jacoco.xml is only ever written once some test JVM actually
            # runs and exits — a project with zero test classes at all
            # (e.g. a brand-new Spring Boot project) never produces one, no
            # matter how many times mvn is re-run. That isn't a real error:
            # true coverage in that state genuinely is 0%. Proceed with an
            # empty baseline rather than aborting — every scanned class
            # will correctly be treated as fully uncovered below, tests get
            # generated, and the *next* coverage run (after those tests
            # exist and can execute) produces real data.
            logger.warning(
                "No jacoco.xml yet (%s) — likely no test classes exist to produce coverage data. "
                "Proceeding with an empty baseline; every class will be treated as uncovered.",
                exc,
            )
            before = CoverageReport()

        result.coverage_before = before
        state["before_coverage"] = before
        return state

    def _step_generate_and_update(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        before_coverage = state["before_coverage"]
        changed_test_files: set[Path] = set()

        for class_info in state["class_infos"]:
            class_coverage = before_coverage.for_class(class_info.qualified_name)
            test_file_path = locate_test_file(class_info, self.config)

            if class_coverage is not None and not class_coverage.uncovered_methods:
                result.class_results.append(
                    ClassResult(
                        class_info=class_info,
                        test_class_path=str(test_file_path),
                        test_class_created=False,
                        skipped=True,
                        skip_reason="fully covered per jacoco.xml",
                    )
                )
                continue

            if class_coverage is not None:
                uncovered = list(class_coverage.uncovered_methods)
            else:
                # JaCoCo only reports classes it actually saw loaded during
                # the instrumented run. A class absent from jacoco.xml is
                # far more likely to mean "never exercised by any test"
                # than "already fully covered" (which JaCoCo would report
                # explicitly) — treat every testable method as uncovered
                # rather than skipping the class.
                uncovered = [m.name for m in class_info.methods if m.is_testable]

            if not uncovered:
                result.class_results.append(
                    ClassResult(
                        class_info=class_info,
                        test_class_path=str(test_file_path),
                        test_class_created=False,
                        skipped=True,
                        skip_reason="no testable methods",
                    )
                )
                continue

            test_class_info = self.test_analyzer.analyze(test_file_path)

            # Step 7 LLM-optimization routing: DAO/JdbcTemplate methods with
            # a recognized shape are templated deterministically (zero LLM
            # tokens); only whatever the deterministic generator can't
            # confidently handle is sent to the LLM.
            dao_methods: list = []
            dao_imports: list[str] = []
            remaining = uncovered
            if self.config.get("generation.enable_deterministic_dao", True) and self.dao_generator.applies_to(class_info):
                dao_methods, dao_imports, remaining = self.dao_generator.generate(class_info, test_class_info, uncovered)

            llm_methods: list = []
            llm_imports: list[str] = []
            tokens = 0
            if remaining:
                try:
                    llm_methods, llm_imports, tokens = self.generator.generate_missing_tests(class_info, test_class_info, remaining)
                except LLMGenerationError as exc:
                    logger.error("Generation failed for %s: %s", class_info.qualified_name, exc)
                    result.failures.append(f"{class_info.qualified_name}: {exc}")
                    if not dao_methods:
                        result.class_results.append(
                            ClassResult(class_info=class_info, test_class_path=str(test_file_path), test_class_created=False, skipped=True, skip_reason=str(exc))
                        )
                        continue
                    # else: fall through and still apply the deterministic
                    # DAO tests that succeeded, even though the LLM part failed.

            new_methods = dao_methods + llm_methods
            new_imports = sorted(set(dao_imports) | set(llm_imports))
            result.tokens_estimated += tokens
            if not new_methods:
                result.class_results.append(
                    ClassResult(
                        class_info=class_info,
                        test_class_path=str(test_file_path),
                        test_class_created=False,
                        tokens_estimated=tokens,
                        skipped=True,
                        skip_reason="no usable new test methods produced (deterministic and/or LLM generation)",
                    )
                )
                continue

            self.updater.apply(class_info, test_class_info, test_file_path, new_methods, new_imports)
            changed_test_files.add(test_file_path)
            result.tests_added += len(new_methods)
            result.class_results.append(
                ClassResult(
                    class_info=class_info,
                    test_class_path=str(test_file_path),
                    test_class_created=not test_class_info.exists,
                    methods_added=[m.name for m in new_methods],
                    tokens_estimated=tokens,
                )
            )

        result.files_modified = len(changed_test_files)
        state["changed_test_files"] = changed_test_files
        return state

    def _step_test_and_fix(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        changed_test_files = state.get("changed_test_files", set())
        if not changed_test_files:
            return state

        max_retries = self.config.get("generation.max_retries", 3)
        attempt = 0
        while True:
            test_result = self.maven.run_tests()
            if test_result.success:
                logger.info("mvn test passed after %d retr%s", attempt, "y" if attempt == 1 else "ies")
                break

            if attempt >= max_retries:
                result.failures.append(f"mvn test still failing after {attempt} retries; manual review needed")
                break

            failures = self.maven.parse_failures(test_result)
            fixed_any = any(ImportAutoFixer.try_fix(tf, failures, self.project_index) for tf in changed_test_files)
            if not fixed_any:
                result.failures.append(f"mvn test failed and no auto-fixable issue was found (attempt {attempt + 1}); manual review needed")
                break

            attempt += 1

        result.retry_count = attempt
        return state

    def _step_final_coverage(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        if not state.get("changed_test_files"):
            result.coverage_after = result.coverage_before
            return state
        try:
            self.maven.run_coverage()
            result.coverage_after = parse_jacoco_xml(self.config.jacoco_report_path)
        except (MavenExecutionError, CoverageDataMissingError) as exc:
            logger.error("Could not measure post-run coverage: %s", exc)
            result.failures.append(f"post-run coverage: {exc}")
        return state

    def _step_git_summary(self, state: PipelineState) -> PipelineState:
        result = state["result"]
        changed_test_files = state.get("changed_test_files", set())
        if self.git and changed_test_files:
            try:
                diff = self.git.diff_summary([str(p) for p in changed_test_files])
                logger.info("Added: %s", ", ".join(diff["added_tests"]) or "(none detected in diff)")
                logger.info("Modified: %s", ", ".join(diff["modified_files"]) or "(none)")
                if self.config.get("git.auto_commit", False):
                    self.git.stage_and_commit(
                        [str(p) for p in changed_test_files],
                        f"test-agent: add {result.tests_added} test method(s)",
                    )
            except GitOperationError as exc:
                logger.warning("git diff/commit step failed: %s", exc)
                result.failures.append(f"git summary: {exc}")
        return state

    # ------------------------------------------------------------------
    def run(self) -> PipelineResult:
        start = time.monotonic()
        result = PipelineResult(project_name=self.config.project_root.name)
        state: PipelineState = {"result": result}

        steps = [
            self._step_backup,
            self._step_ensure_jacoco,
            self._step_scan_and_parse,
            self._step_baseline_coverage,
            self._step_generate_and_update,
            self._step_test_and_fix,
            self._step_final_coverage,
            self._step_git_summary,
        ]

        graph_runner = self._try_build_langgraph(steps)
        try:
            if graph_runner is not None:
                state = graph_runner(state)
            else:
                for step in steps:
                    state = step(state)
        except CoverageDataMissingError as exc:
            logger.error("Aborting: %s", exc)
            result.failures.append(str(exc))
        except TestAgentError as exc:
            logger.error("Pipeline step failed: %s", exc)
            result.failures.append(str(exc))

        result.execution_seconds = time.monotonic() - start
        result.llm_calls_made = self.generator.llm_calls_made
        return result

    @staticmethod
    def _try_build_langgraph(steps: list):
        """Wires the same step functions into a LangGraph StateGraph when
        the optional `langgraph` package is available. Any failure here
        (missing package, API mismatch across langgraph versions) falls
        back to plain sequential execution — LangGraph is never required
        for the agent to run."""
        try:
            from langgraph.graph import END, StateGraph
        except ImportError:
            return None

        try:
            graph = StateGraph(PipelineState)
            names = [f"step_{i}_{fn.__name__}" for i, fn in enumerate(steps)]
            for name, fn in zip(names, steps):
                graph.add_node(name, fn)
            graph.set_entry_point(names[0])
            for a, b in zip(names, names[1:]):
                graph.add_edge(a, b)
            graph.add_edge(names[-1], END)
            compiled = graph.compile()
            return lambda state: compiled.invoke(state)
        except Exception as exc:  # pragma: no cover - defensive, version-dependent
            logger.warning("LangGraph wiring failed (%s); falling back to sequential execution", exc)
            return None


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Intelligent Test Case Agent for Java Spring Boot")
    parser.add_argument("--project-root", help="Path to the Spring Boot project root (overrides config)")
    parser.add_argument("--config", help="Path to a YAML config overriding config/default_config.yaml")
    parser.add_argument("--report-path", help="Where to write the Markdown report (overrides config)")
    parser.add_argument("--no-git", action="store_true", help="Disable git backup/diff integration for this run")
    parser.add_argument("--clear-cache", action="store_true", help="Clear the parsed-AST/coverage cache before running")
    args = parser.parse_args(argv)

    config = AgentConfig.load(args.config)
    if args.project_root:
        config.raw.setdefault("project", {})["root"] = args.project_root
    if args.no_git:
        config.raw.setdefault("git", {})["enabled"] = False

    configure_logging(config.get("logging.level", "INFO"), config.get("logging.file"))

    if args.clear_cache:
        AgentCache(config.cache_dir, enabled=True).clear()

    pipeline = AgentPipeline(config)
    result = pipeline.run()

    report_path = args.report_path or config.get("report.output_path", "test-agent-report.md")
    output = write_report(result, Path(config.project_root) / report_path if not Path(report_path).is_absolute() else report_path)

    logger.info("Report written to %s", output)
    logger.info(
        "Done: %d file(s) analyzed, %d modified, %d test(s) added, %d failure(s)",
        result.files_analyzed,
        result.files_modified,
        result.tests_added,
        len(result.failures),
    )

    provider = config.get("llm.provider", "copilot")
    model = config.get("llm.model", "gpt-5-mini" if provider == "copilot" else "claude-sonnet-5")
    if result.llm_calls_made == 0:
        logger.info("LLM usage: 0 calls made (all generated tests came from cache and/or the deterministic DAO generator)")
    elif provider == "anthropic":
        gen = pipeline.generator
        cost = estimate_cost_usd(model, gen.input_tokens_estimated, gen.output_tokens_estimated)
        cost_str = f"~${cost:.4f} USD (estimate, current pricing)" if cost is not None else "cost unavailable (unrecognized model)"
        logger.info(
            "LLM usage: %d call(s), ~%d tokens (in) / ~%d tokens (out), %s [%s/%s]",
            result.llm_calls_made,
            gen.input_tokens_estimated,
            gen.output_tokens_estimated,
            cost_str,
            provider,
            model,
        )
    else:
        # Copilot is a flat per-seat subscription, not metered per-token —
        # "credits" here means request count against your Copilot quota,
        # not a dollar figure.
        logger.info(
            "LLM usage: %d request(s) against your Copilot quota, ~%d tokens estimated [%s/%s]",
            result.llm_calls_made,
            result.tokens_estimated,
            provider,
            model,
        )

    return 1 if result.failures and result.tests_added == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
