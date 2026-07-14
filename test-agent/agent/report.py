"""Markdown summary report generation (Step 10)."""
from __future__ import annotations

import logging
from pathlib import Path

from agent.coverage import diff_reports
from agent.models import PipelineResult

logger = logging.getLogger(__name__)


def _fmt_pct(value: float) -> str:
    return f"{value:.2f}%"


def render_markdown(result: PipelineResult) -> str:
    lines: list[str] = []
    lines.append(f"# Test Coverage Agent Report — {result.project_name}")
    lines.append("")
    lines.append(f"- **Files analyzed:** {result.files_analyzed}")
    lines.append(f"- **Files modified:** {result.files_modified}")
    lines.append(f"- **Tests added:** {result.tests_added}")
    lines.append(f"- **Execution time:** {result.execution_seconds:.1f}s")
    lines.append(f"- **Estimated LLM tokens used:** {result.tokens_estimated:,}")
    lines.append(f"- **Retry count:** {result.retry_count}")
    if result.backup_branch:
        lines.append(f"- **Backup branch:** `{result.backup_branch}`")
    if result.jacoco_plugin_added:
        lines.append("- **pom.xml:** jacoco-maven-plugin was missing and has been added")
    lines.append("")

    if result.coverage_before and result.coverage_after:
        delta = diff_reports(result.coverage_before, result.coverage_after)
        lines.append("## Coverage Summary")
        lines.append("")
        lines.append("| Metric | Before | After | Delta |")
        lines.append("|---|---|---|---|")
        lines.append(f"| Line | {_fmt_pct(delta['line_before'])} | {_fmt_pct(delta['line_after'])} | {delta['line_delta']:+.2f} pts |")
        lines.append(f"| Branch | {_fmt_pct(delta['branch_before'])} | {_fmt_pct(delta['branch_after'])} | {delta['branch_delta']:+.2f} pts |")
        lines.append(f"| Method | {_fmt_pct(delta['method_before'])} | {_fmt_pct(delta['method_after'])} | {delta['method_delta']:+.2f} pts |")
        lines.append("")

    if result.class_results:
        lines.append("## Per-Class Changes")
        lines.append("")
        lines.append("| Class | Test File | Methods Added | Tokens |")
        lines.append("|---|---|---|---|")
        for cr in result.class_results:
            if cr.skipped:
                continue
            marker = "created" if cr.test_class_created else "updated"
            methods = ", ".join(cr.methods_added) if cr.methods_added else "—"
            lines.append(
                f"| {cr.class_info.qualified_name} | {Path(cr.test_class_path).name} ({marker}) | {methods} | {cr.tokens_estimated:,} |"
            )
        lines.append("")

        skipped = [cr for cr in result.class_results if cr.skipped]
        if skipped:
            lines.append("## Skipped Classes")
            lines.append("")
            for cr in skipped:
                lines.append(f"- {cr.class_info.qualified_name}: {cr.skip_reason}")
            lines.append("")

    if result.failures:
        lines.append("## Failures")
        lines.append("")
        for failure in result.failures:
            lines.append(f"- {failure}")
        lines.append("")

    return "\n".join(lines) + "\n"


def write_report(result: PipelineResult, output_path: str | Path) -> Path:
    output_path = Path(output_path)
    content = render_markdown(result)
    output_path.write_text(content, encoding="utf-8")
    logger.info("Report written to %s", output_path)
    return output_path
