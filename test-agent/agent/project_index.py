"""A cheap, project-wide simple-class-name -> fully-qualified-name index,
built from file paths alone (no parsing) — used to correct LLM-hallucinated
import packages.

The LLM only ever sees one class's source plus the existing test file (by
design, for token budget). If a generated test needs to import some other
project type it wasn't shown, it has to guess the package from the class
name alone — and it sometimes guesses wrong (e.g. a class actually declared
under `...service` gets imported as `...report` because the name "sounds"
report-related). This index catches and corrects exactly that: it doesn't
change *what* class the generated code references, only makes sure the
import statement points at where that class actually lives.
"""
from __future__ import annotations

from pathlib import Path


class ProjectClassIndex:
    def __init__(self, main_source_dir: str | Path):
        self.main_source_dir = Path(main_source_dir)
        self._index: dict[str, str] = {}
        self._built = False

    def _ensure_built(self) -> None:
        if self._built:
            return
        self._built = True
        if not self.main_source_dir.exists():
            return
        for java_file in self.main_source_dir.rglob("*.java"):
            rel = java_file.relative_to(self.main_source_dir).with_suffix("")
            parts = rel.parts
            if not parts:
                continue
            simple_name = parts[-1]
            package = ".".join(parts[:-1])
            fqcn = f"{package}.{simple_name}" if package else simple_name
            # First match wins; duplicate simple names across packages are
            # rare enough that a stable, deterministic pick beats the added
            # complexity of trying to disambiguate which one is "right".
            self._index.setdefault(simple_name, fqcn)

    def resolve(self, simple_name: str) -> str | None:
        self._ensure_built()
        return self._index.get(simple_name)

    def correct_import(self, imp: str) -> str:
        """Returns `imp` unchanged unless it's a plain (non-static) class
        import whose simple name resolves to a different real package in
        this project, in which case the corrected import is returned."""
        if imp.startswith("static "):
            return imp
        simple_name = imp.rsplit(".", 1)[-1]
        resolved = self.resolve(simple_name)
        if resolved and resolved != imp:
            return resolved
        return imp
