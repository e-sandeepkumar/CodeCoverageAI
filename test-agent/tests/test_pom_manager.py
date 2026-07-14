import xml.etree.ElementTree as ET

import pytest

from agent.exceptions import PomModificationError
from agent.pom_manager import PomManager

POM_WITH_PLUGINS = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <groupId>com.example</groupId>
    <artifactId>demo</artifactId>
    <version>1.0.0</version>
    <build>
        <plugins>
            <plugin>
                <groupId>org.springframework.boot</groupId>
                <artifactId>spring-boot-maven-plugin</artifactId>
            </plugin>
        </plugins>
    </build>
</project>
"""

POM_WITH_BUILD_NO_PLUGINS = """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <artifactId>demo</artifactId>
    <build>
        <finalName>demo</finalName>
    </build>
</project>
"""

POM_NO_BUILD = """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <artifactId>demo</artifactId>
</project>
"""

POM_ALREADY_HAS_JACOCO = """<project xmlns="http://maven.apache.org/POM/4.0.0">
    <modelVersion>4.0.0</modelVersion>
    <artifactId>demo</artifactId>
    <build>
        <plugins>
            <plugin>
                <groupId>org.jacoco</groupId>
                <artifactId>jacoco-maven-plugin</artifactId>
                <version>0.8.11</version>
            </plugin>
        </plugins>
    </build>
</project>
"""


def _write_pom(tmp_path, content: str):
    (tmp_path / "pom.xml").write_text(content, encoding="utf-8")
    return tmp_path


def test_has_jacoco_plugin_true_when_present(tmp_path):
    _write_pom(tmp_path, POM_ALREADY_HAS_JACOCO)
    assert PomManager(tmp_path).has_jacoco_plugin() is True


def test_has_jacoco_plugin_false_when_absent(tmp_path):
    _write_pom(tmp_path, POM_WITH_PLUGINS)
    assert PomManager(tmp_path).has_jacoco_plugin() is False


def test_has_jacoco_plugin_false_when_no_pom(tmp_path):
    assert PomManager(tmp_path).has_jacoco_plugin() is False


def test_ensure_jacoco_plugin_noop_when_already_present(tmp_path):
    _write_pom(tmp_path, POM_ALREADY_HAS_JACOCO)
    original = (tmp_path / "pom.xml").read_text(encoding="utf-8")

    added = PomManager(tmp_path).ensure_jacoco_plugin()

    assert added is False
    assert (tmp_path / "pom.xml").read_text(encoding="utf-8") == original  # untouched, not just unchanged in content


def test_ensure_jacoco_plugin_noop_when_no_pom_xml(tmp_path):
    added = PomManager(tmp_path).ensure_jacoco_plugin()
    assert added is False
    assert not (tmp_path / "pom.xml").exists()


def test_ensure_jacoco_plugin_inserts_into_existing_plugins_block(tmp_path):
    _write_pom(tmp_path, POM_WITH_PLUGINS)

    added = PomManager(tmp_path).ensure_jacoco_plugin(version="0.8.12")

    assert added is True
    content = (tmp_path / "pom.xml").read_text(encoding="utf-8")
    assert "jacoco-maven-plugin" in content
    assert "<version>0.8.12</version>" in content
    assert "spring-boot-maven-plugin" in content  # existing plugin preserved
    ET.fromstring(content)  # still well-formed XML


def test_ensure_jacoco_plugin_adds_plugins_block_to_existing_build(tmp_path):
    _write_pom(tmp_path, POM_WITH_BUILD_NO_PLUGINS)

    added = PomManager(tmp_path).ensure_jacoco_plugin()

    assert added is True
    content = (tmp_path / "pom.xml").read_text(encoding="utf-8")
    assert "jacoco-maven-plugin" in content
    assert "<finalName>demo</finalName>" in content  # existing build config preserved
    ET.fromstring(content)


def test_ensure_jacoco_plugin_adds_full_build_block_when_missing(tmp_path):
    _write_pom(tmp_path, POM_NO_BUILD)

    added = PomManager(tmp_path).ensure_jacoco_plugin()

    assert added is True
    content = (tmp_path / "pom.xml").read_text(encoding="utf-8")
    assert "<build>" in content and "jacoco-maven-plugin" in content
    ET.fromstring(content)


def test_ensure_jacoco_plugin_raises_on_unanchorable_pom(tmp_path):
    _write_pom(tmp_path, "<project><modelVersion>4.0.0</modelVersion>")  # no </project>

    with pytest.raises(PomModificationError):
        PomManager(tmp_path).ensure_jacoco_plugin()
