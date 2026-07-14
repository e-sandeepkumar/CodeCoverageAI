"""JaCoCo XML parsing (Step 4 / Step 10).

The agent never guesses which methods/branches/lines are uncovered — it
always reads ``target/site/jacoco/jacoco.xml`` produced by a real
``mvn ... jacoco:report`` run and reasons off that ground truth.

Note: JaCoCo method elements are matched to source by name, not full JVM
descriptor. This is a deliberate simplification — decoding bytecode type
descriptors back to source-level generics adds real complexity for a case
(overloaded methods with identical uncovered status) that's rare in typical
Spring service/controller/repository classes.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path

from agent.exceptions import CoverageDataMissingError
from agent.models import ClassCoverage, CoverageMetrics, CoverageReport

logger = logging.getLogger(__name__)

_COUNTER_TYPES = ("LINE", "BRANCH", "METHOD")


def _counters(elem: ET.Element) -> dict[str, tuple[int, int]]:
    """Direct-child <counter type="..." missed=".." covered=".."/> map."""
    out: dict[str, tuple[int, int]] = {}
    for counter in elem.findall("counter"):
        ctype = counter.get("type", "")
        out[ctype] = (int(counter.get("covered", 0)), int(counter.get("missed", 0)))
    return out


def _metrics_from_counters(counters: dict[str, tuple[int, int]]) -> CoverageMetrics:
    line_c, line_m = counters.get("LINE", (0, 0))
    branch_c, branch_m = counters.get("BRANCH", (0, 0))
    method_c, method_m = counters.get("METHOD", (0, 0))
    return CoverageMetrics(
        line_covered=line_c,
        line_missed=line_m,
        branch_covered=branch_c,
        branch_missed=branch_m,
        method_covered=method_c,
        method_missed=method_m,
    )


def parse_jacoco_xml(path: str | Path) -> CoverageReport:
    path = Path(path)
    if not path.exists():
        raise CoverageDataMissingError(
            f"jacoco.xml not found at {path}. Run `mvn clean test jacoco:report` first."
        )

    try:
        # JaCoCo's DTD declaration points at an external URL; suppress
        # network resolution by parsing without a DTD-aware parser.
        tree = ET.parse(path)
    except ET.ParseError as exc:
        raise CoverageDataMissingError(f"Could not parse {path}: {exc}") from exc

    root = tree.getroot()
    report = CoverageReport()

    for package in root.findall("package"):
        package_name = package.get("name", "").replace("/", ".")
        sourcefiles = {sf.get("name"): sf for sf in package.findall("sourcefile")}

        for class_elem in package.findall("class"):
            raw_name = class_elem.get("name", "")
            qualified_name = raw_name.replace("/", ".")
            simple_name = raw_name.rsplit("/", 1)[-1].split("$")[0]
            source_file = sourcefiles.get(f"{simple_name}.java")

            uncovered_methods = []
            covered_methods = []
            for method_elem in class_elem.findall("method"):
                mname = method_elem.get("name", "")
                if mname in ("<init>", "<clinit>"):
                    continue
                mcounters = _counters(method_elem)
                method_covered = mcounters.get("METHOD", (0, 0))[0] > 0
                # Fall back to LINE counter if METHOD counter is absent.
                if "METHOD" not in mcounters:
                    method_covered = mcounters.get("LINE", (0, 0))[0] > 0
                (covered_methods if method_covered else uncovered_methods).append(mname)

            uncovered_lines = []
            if source_file is not None:
                for line_elem in source_file.findall("line"):
                    covered_instructions = int(line_elem.get("ci", 0))
                    missed_instructions = int(line_elem.get("mi", 0))
                    if missed_instructions > 0 and covered_instructions == 0:
                        uncovered_lines.append(int(line_elem.get("nr", 0)))

            class_metrics = _metrics_from_counters(_counters(class_elem))
            report.classes[qualified_name] = ClassCoverage(
                class_qualified_name=qualified_name,
                metrics=class_metrics,
                uncovered_methods=tuple(uncovered_methods),
                covered_methods=tuple(covered_methods),
                uncovered_lines=tuple(uncovered_lines),
            )

    report.overall = _metrics_from_counters(_counters(root))
    logger.info(
        "Parsed coverage: %d classes, overall line=%.1f%% branch=%.1f%% method=%.1f%%",
        len(report.classes),
        report.overall.line_pct,
        report.overall.branch_pct,
        report.overall.method_pct,
    )
    return report


def diff_reports(before: CoverageReport, after: CoverageReport) -> dict[str, float]:
    """Overall percentage-point deltas, used for the summary report."""
    return {
        "line_before": before.overall.line_pct,
        "line_after": after.overall.line_pct,
        "line_delta": round(after.overall.line_pct - before.overall.line_pct, 2),
        "branch_before": before.overall.branch_pct,
        "branch_after": after.overall.branch_pct,
        "branch_delta": round(after.overall.branch_pct - before.overall.branch_pct, 2),
        "method_before": before.overall.method_pct,
        "method_after": after.overall.method_pct,
        "method_delta": round(after.overall.method_pct - before.overall.method_pct, 2),
    }
