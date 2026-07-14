"""Ensures the target project's pom.xml has the JaCoCo Maven plugin before
the agent tries to run `mvn ... jacoco:report` against it.

Like the Java test-file splicing in agent/updater.py, this is a surgical
text insertion, not a parse-and-rewrite: XML round-tripped through
ElementTree loses comments, attribute ordering, and whitespace, which would
turn a one-line, reviewable diff into a noisy full-file rewrite. Instead
this finds the right insertion point with plain string search and inserts
only the new <plugin> block, leaving everything else in the file
byte-for-byte untouched.
"""
from __future__ import annotations

import logging
from pathlib import Path

from agent.exceptions import PomModificationError

logger = logging.getLogger(__name__)

_JACOCO_ARTIFACT_MARKER = "jacoco-maven-plugin"

_PLUGIN_BLOCK = """            <plugin>
                <groupId>org.jacoco</groupId>
                <artifactId>jacoco-maven-plugin</artifactId>
                <version>{version}</version>
                <executions>
                    <execution>
                        <goals>
                            <goal>prepare-agent</goal>
                        </goals>
                    </execution>
                    <execution>
                        <id>report</id>
                        <phase>test</phase>
                        <goals>
                            <goal>report</goal>
                        </goals>
                    </execution>
                </executions>
            </plugin>
"""


class PomManager:
    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root)
        self.pom_path = self.project_root / "pom.xml"

    def has_jacoco_plugin(self) -> bool:
        if not self.pom_path.exists():
            return False
        return _JACOCO_ARTIFACT_MARKER in self.pom_path.read_text(encoding="utf-8")

    def ensure_jacoco_plugin(self, version: str = "0.8.12") -> bool:
        """Returns True if the plugin was just added, False if it was
        already present or there's no pom.xml (e.g. a Gradle project) to
        modify. Raises PomModificationError if pom.xml exists but has no
        recognizable structure to anchor an insertion to."""
        if not self.pom_path.exists():
            logger.info("No pom.xml found at %s; skipping jacoco plugin check", self.pom_path)
            return False

        text = self.pom_path.read_text(encoding="utf-8")
        if _JACOCO_ARTIFACT_MARKER in text:
            logger.debug("jacoco-maven-plugin already present in %s", self.pom_path)
            return False

        new_text = self._insert_plugin(text, version)
        self.pom_path.write_text(new_text, encoding="utf-8")
        logger.info("Added jacoco-maven-plugin %s to %s", version, self.pom_path)
        return True

    @staticmethod
    def _insert_plugin(text: str, version: str) -> str:
        plugin_xml = _PLUGIN_BLOCK.format(version=version)

        build_open = text.find("<build>")
        build_close = text.find("</build>")
        plugins_open = text.find("<plugins>")
        plugins_close = text.find("</plugins>")

        has_build = build_open != -1 and build_close != -1
        has_plugins_inside_build = (
            has_build and plugins_open != -1 and plugins_close != -1 and build_open < plugins_open < plugins_close < build_close
        )

        if has_plugins_inside_build:
            # Insert as the first child of the existing <plugins> block.
            insert_at = plugins_open + len("<plugins>")
            return text[:insert_at] + "\n" + plugin_xml + text[insert_at:]

        if has_build:
            # <build> exists but has no <plugins> block (or plugins live in
            # a <pluginManagement> section we shouldn't touch) — add one.
            insert_at = build_open + len("<build>")
            block = f"\n        <plugins>\n{plugin_xml}        </plugins>\n"
            return text[:insert_at] + block + text[insert_at:]

        project_close = text.rfind("</project>")
        if project_close == -1:
            raise PomModificationError("pom.xml has no <build> and no </project> closing tag to insert before")

        block = f"    <build>\n        <plugins>\n{plugin_xml}        </plugins>\n    </build>\n"
        return text[:project_close] + block + text[project_close:]
