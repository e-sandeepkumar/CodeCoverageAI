"""Typed configuration loading for the Intelligent Test Case Agent.

Configuration is YAML-driven (see config/default_config.yaml) so behavior
can be tuned per-project without touching code.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agent.exceptions import ConfigurationError

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default_config.yaml"


def _deep_merge(base: dict, override: dict) -> dict:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@dataclass
class AgentConfig:
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "AgentConfig":
        if not _DEFAULT_CONFIG_PATH.exists():
            raise ConfigurationError(f"Default config not found at {_DEFAULT_CONFIG_PATH}")
        with open(_DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as fh:
            merged = yaml.safe_load(fh) or {}

        if path:
            override_path = Path(path)
            if not override_path.exists():
                raise ConfigurationError(f"Config override not found: {override_path}")
            with open(override_path, "r", encoding="utf-8") as fh:
                override = yaml.safe_load(fh) or {}
            merged = _deep_merge(merged, override)

        return cls(raw=merged)

    def get(self, dotted_key: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def project_root(self) -> Path:
        return Path(self.get("project.root", ".")).resolve()

    @property
    def main_source_dir(self) -> Path:
        return self.project_root / self.get("project.main_source_dir", "src/main/java")

    @property
    def test_source_dir(self) -> Path:
        return self.project_root / self.get("project.test_source_dir", "src/test/java")

    @property
    def jacoco_report_path(self) -> Path:
        return self.project_root / self.get("maven.jacoco_report_path", "target/site/jacoco/jacoco.xml")

    @property
    def cache_dir(self) -> Path:
        return self.project_root / self.get("cache.directory", ".test_agent_cache")
