"""Git integration: backup branch before changes, diff summary after.

Every run that touches test files should be reversible with a single
`git checkout <backup-branch>`. This module never force-pushes, rewrites
history, or touches the user's working branch beyond the test files the
agent itself edited.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from agent.exceptions import GitOperationError

logger = logging.getLogger(__name__)

_ADDED_METHOD_RE = re.compile(r"^\+\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|private\s+)?void\s+(\w+)\s*\(", re.MULTILINE)


class GitManager:
    def __init__(self, repo_root: str | Path, enabled: bool = True, backup_prefix: str = "test-agent-backup"):
        self.repo_root = Path(repo_root)
        self.enabled = enabled
        self.backup_prefix = backup_prefix
        self._repo = None
        if self.enabled:
            self._repo = self._open_repo()

    def _open_repo(self):
        try:
            import git
        except ImportError as exc:
            raise GitOperationError(
                "GitPython is required for git integration. Install it with `pip install gitpython`, "
                "or disable git integration via config (git.enabled: false)."
            ) from exc
        try:
            return git.Repo(self.repo_root, search_parent_directories=True)
        except git.InvalidGitRepositoryError as exc:
            raise GitOperationError(f"{self.repo_root} is not inside a git repository") from exc

    def create_backup_branch(self) -> Optional[str]:
        if not self.enabled or self._repo is None:
            return None
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        branch_name = f"{self.backup_prefix}-{timestamp}"
        try:
            current = self._repo.active_branch.commit
            self._repo.create_head(branch_name, current)
            logger.info("Created backup branch %s", branch_name)
            return branch_name
        except Exception as exc:
            raise GitOperationError(f"Failed to create backup branch: {exc}") from exc

    def diff_summary(self, changed_files: list[str]) -> dict[str, list[str]]:
        """Returns {"added_tests": [...], "modified_files": [...]} by diffing
        the working tree against HEAD for the given files."""
        if not self.enabled or self._repo is None or not changed_files:
            return {"added_tests": [], "modified_files": []}

        added_tests: list[str] = []
        modified_files: list[str] = []
        for file_path in changed_files:
            rel = str(Path(file_path).resolve().relative_to(Path(self.repo_root).resolve()))
            try:
                diff_text = self._repo.git.diff("HEAD", "--", rel)
            except Exception as exc:
                logger.warning("git diff failed for %s: %s", rel, exc)
                continue
            if not diff_text:
                continue
            modified_files.append(rel)
            added_tests.extend(_ADDED_METHOD_RE.findall(diff_text))

        return {"added_tests": added_tests, "modified_files": modified_files}

    def stage_and_commit(self, changed_files: list[str], message: str) -> Optional[str]:
        if not self.enabled or self._repo is None:
            return None
        try:
            self._repo.index.add(changed_files)
            commit = self._repo.index.commit(message)
            logger.info("Committed %d file(s): %s", len(changed_files), commit.hexsha[:8])
            return commit.hexsha
        except Exception as exc:
            raise GitOperationError(f"Failed to commit changes: {exc}") from exc
