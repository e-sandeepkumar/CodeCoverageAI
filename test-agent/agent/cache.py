"""Content-hash based cache for parsed ASTs and coverage results.

This is the backbone of the token-optimization requirement: a file whose
sha256 hash hasn't changed since the last run is never re-parsed and never
re-sent to the LLM.
"""
from __future__ import annotations

import hashlib
import logging
import pickle
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_PARSED_SUBDIR = "parsed"
_COVERAGE_SUBDIR = "coverage"


def hash_content(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def hash_file(path: str | Path) -> str:
    return hash_content(Path(path).read_text(encoding="utf-8"))


class AgentCache:
    """Two namespaces: parsed ClassInfo objects and coverage snapshots.

    Keys are content hashes, not file paths, so a file reverted to a
    previously-seen state is a free cache hit even across runs.
    """

    def __init__(self, cache_dir: str | Path, enabled: bool = True):
        self.enabled = enabled
        self.cache_dir = Path(cache_dir)
        if self.enabled:
            (self.cache_dir / _PARSED_SUBDIR).mkdir(parents=True, exist_ok=True)
            (self.cache_dir / _COVERAGE_SUBDIR).mkdir(parents=True, exist_ok=True)

    def _path(self, subdir: str, key: str) -> Path:
        return self.cache_dir / subdir / f"{key}.pkl"

    def get_parsed(self, file_hash: str) -> Optional[Any]:
        return self._read(_PARSED_SUBDIR, file_hash)

    def put_parsed(self, file_hash: str, class_info: Any) -> None:
        self._write(_PARSED_SUBDIR, file_hash, class_info)

    def get_coverage(self, key: str) -> Optional[Any]:
        return self._read(_COVERAGE_SUBDIR, key)

    def put_coverage(self, key: str, report: Any) -> None:
        self._write(_COVERAGE_SUBDIR, key, report)

    def is_unchanged(self, file_hash: str) -> bool:
        """True if a parsed result already exists for this exact content."""
        return self.enabled and self._path(_PARSED_SUBDIR, file_hash).exists()

    def _read(self, subdir: str, key: str) -> Optional[Any]:
        if not self.enabled:
            return None
        path = self._path(subdir, key)
        if not path.exists():
            return None
        try:
            with open(path, "rb") as fh:
                return pickle.load(fh)
        except (pickle.PickleError, EOFError, OSError) as exc:
            logger.warning("Cache read failed for %s: %s", path, exc)
            return None

    def _write(self, subdir: str, key: str, value: Any) -> None:
        if not self.enabled:
            return
        path = self._path(subdir, key)
        try:
            with open(path, "wb") as fh:
                pickle.dump(value, fh)
        except OSError as exc:
            logger.warning("Cache write failed for %s: %s", path, exc)

    def clear(self) -> None:
        import shutil

        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir)
        logger.info("Cache cleared: %s", self.cache_dir)
