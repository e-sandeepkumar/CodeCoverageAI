"""Java source scanning and parsing.

Two responsibilities live here, matching Step 1 and Step 2 of the workflow:

1. ``ProjectScanner`` walks ``src/main/java``, cheaply classifies each file
   (Controller / Service / Repository / Util / Configuration / Ignored)
   using a fast regex pre-pass, and *skips* DTOs/Entities/Models/Constants
   before any expensive full parse happens.
2. ``JavaParser`` fully parses the files that survive the scan into a
   :class:`agent.models.ClassInfo`: package, imports, class name, methods,
   dependencies, annotations, constructor injection, and a lexical branch
   count used later to gauge how much a method needs exercising.

Parsing backend: tree-sitter is preferred (fast, real grammar) and is used
automatically when the ``tree_sitter`` + a Java grammar package are
installed. Otherwise the parser transparently falls back to ``javalang``,
a pure-Python parser with no compiled dependency, so the agent still works
out of the box. Both backends produce the same ``ClassInfo`` shape, so
nothing downstream needs to know which one ran.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

import javalang
from javalang.tree import (
    BinaryOperation,
    CatchClause,
    DoStatement,
    ForStatement,
    IfStatement,
    SwitchStatementCase,
    TernaryExpression,
    WhileStatement,
)

from agent.cache import AgentCache, hash_content
from agent.config import AgentConfig
from agent.exceptions import ParsingError
from agent.models import ClassInfo, ClassType, FieldInfo, MethodInfo, ParameterInfo

logger = logging.getLogger(__name__)

try:
    import tree_sitter_java as _ts_java
    from tree_sitter import Language as _TSLanguage
    from tree_sitter import Parser as _TSParser

    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False

_BRANCH_NODE_TYPES = (IfStatement, ForStatement, WhileStatement, DoStatement, SwitchStatementCase, CatchClause, TernaryExpression)
_TYPE_DECL_RE = re.compile(r"\b(class|interface|enum|record)\s+(\w+)")
_ANNOTATION_RE = re.compile(r"@(\w+)")


class ProjectScanner:
    """Step 1: walk the source tree and classify every class, cheaply."""

    def __init__(self, config: AgentConfig):
        self.config = config

    def scan(self) -> list[tuple[Path, ClassType]]:
        source_dir = self.config.main_source_dir
        if not source_dir.exists():
            raise ParsingError(f"Main source directory not found: {source_dir}")

        results: list[tuple[Path, ClassType]] = []
        for java_file in sorted(source_dir.rglob("*.java")):
            posix = java_file.as_posix()
            if any(frag in posix for frag in self.config.get("scanning.ignore_path_fragments", [])):
                continue
            try:
                source = java_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                logger.warning("Skipping unreadable file %s: %s", java_file, exc)
                continue

            class_type = self.classify(source, java_file)
            if class_type is ClassType.IGNORED:
                continue
            results.append((java_file, class_type))

        logger.info("Scanned %s: %d classes selected for analysis", source_dir, len(results))
        return results

    def classify(self, source: str, file_path: Path) -> ClassType:
        class_name_match = _TYPE_DECL_RE.search(source)
        class_name = class_name_match.group(2) if class_name_match else file_path.stem

        header = source[: class_name_match.start()] if class_name_match else source
        annotations = set(_ANNOTATION_RE.findall(header))

        scanning_cfg = self.config.raw.get("scanning", {})
        if annotations & set(scanning_cfg.get("ignore_annotations", [])):
            return ClassType.IGNORED
        if any(class_name.endswith(suf) for suf in scanning_cfg.get("ignore_name_suffixes", [])):
            return ClassType.IGNORED

        for type_key, rule in scanning_cfg.get("include_types", {}).items():
            if annotations & set(rule.get("annotations", [])):
                return ClassType(type_key.upper())
            if any(class_name.endswith(suf) for suf in rule.get("name_suffixes", [])):
                return ClassType(type_key.upper())

        return ClassType.IGNORED


class JavaParser:
    """Step 2: full structural parse of a single Java file into ClassInfo."""

    def __init__(self, cache: Optional[AgentCache] = None):
        self.cache = cache
        self._ts_parser = self._build_tree_sitter_parser() if TREE_SITTER_AVAILABLE else None
        if self._ts_parser:
            logger.debug("Using tree-sitter backend for Java parsing")
        else:
            logger.debug("Using javalang backend for Java parsing (tree-sitter not installed)")

    @staticmethod
    def _build_tree_sitter_parser():
        try:
            language = _TSLanguage(_ts_java.language())
            parser = _TSParser(language)
            return parser
        except Exception as exc:  # pragma: no cover - defensive, environment-dependent
            logger.warning("tree-sitter Java grammar failed to load, falling back to javalang: %s", exc)
            return None

    def parse(self, file_path: Path, class_type: ClassType) -> ClassInfo:
        source = file_path.read_text(encoding="utf-8")
        file_hash = hash_content(source)

        if self.cache and self.cache.is_unchanged(file_hash):
            cached = self.cache.get_parsed(file_hash)
            if cached is not None:
                logger.debug("Cache hit for %s, skipping re-parse", file_path)
                return cached

        # tree-sitter path is best-effort; any failure transparently falls
        # back to javalang so a single grammar quirk never blocks a run.
        class_info = None
        if self._ts_parser:
            try:
                class_info = self._parse_with_tree_sitter(source, file_path, file_hash, class_type)
            except Exception as exc:
                logger.warning("tree-sitter parse failed for %s (%s); falling back to javalang", file_path, exc)

        if class_info is None:
            class_info = self._parse_with_javalang(source, file_path, file_hash, class_type)

        if self.cache:
            self.cache.put_parsed(file_hash, class_info)
        return class_info

    # ------------------------------------------------------------------
    # javalang backend (default, pure Python, no compiled grammar)
    # ------------------------------------------------------------------
    def _parse_with_javalang(self, source: str, file_path: Path, file_hash: str, class_type: ClassType) -> ClassInfo:
        try:
            tree = javalang.parse.parse(source)
        except (javalang.parser.JavaSyntaxError, javalang.tokenizer.LexerError) as exc:
            raise ParsingError(f"Failed to parse {file_path}: {exc}") from exc

        package = tree.package.name if tree.package else ""
        imports = tuple(("static " if imp.static else "") + imp.path + (".*" if imp.wildcard else "") for imp in tree.imports)

        type_decl = self._select_type_declaration(tree, file_path)
        if type_decl is None:
            raise ParsingError(f"No top-level type declaration found in {file_path}")

        lines = source.splitlines()
        annotations = tuple(self._annotation_name(a) for a in getattr(type_decl, "annotations", []) or [])
        superclass = self._type_name(getattr(type_decl, "extends", None))
        raw_implements = getattr(type_decl, "implements", None) or []
        interfaces = tuple(self._type_name(i) for i in raw_implements if i is not None)

        constructor_param_names: set[str] = set()
        for ctor in getattr(type_decl, "constructors", []) or []:
            constructor_param_names.update(p.name for p in ctor.parameters)
        has_lombok_ctor_annotation = bool(set(annotations) & {"RequiredArgsConstructor", "AllArgsConstructor"})

        fields: list[FieldInfo] = []
        for fd in getattr(type_decl, "fields", []) or []:
            field_annotations = tuple(self._annotation_name(a) for a in fd.annotations or [])
            is_final = "final" in (fd.modifiers or set())
            for decl in fd.declarators:
                is_ctor_injected = decl.name in constructor_param_names or (has_lombok_ctor_annotation and is_final)
                fields.append(
                    FieldInfo(
                        name=decl.name,
                        type=self._type_name(fd.type),
                        annotations=field_annotations,
                        is_constructor_injected=is_ctor_injected,
                    )
                )

        methods: list[MethodInfo] = []
        for md in getattr(type_decl, "methods", []) or []:
            start_line = md.position.line if md.position else 0
            method_source, end_line = self._extract_block_source(lines, start_line)
            branch_count = self._count_branches(md)
            parameters = tuple(ParameterInfo(name=p.name, type=self._type_name(p.type)) for p in md.parameters)
            methods.append(
                MethodInfo(
                    name=md.name,
                    return_type=self._type_name(md.return_type) or "void",
                    parameters=parameters,
                    modifiers=tuple(sorted(md.modifiers or [])),
                    annotations=tuple(self._annotation_name(a) for a in md.annotations or []),
                    throws=tuple(md.throws or []),
                    start_line=start_line,
                    end_line=end_line,
                    branch_count=branch_count,
                    source=method_source,
                )
            )

        return ClassInfo(
            file_path=str(file_path),
            file_hash=file_hash,
            package=package,
            class_name=type_decl.name,
            class_type=class_type,
            imports=imports,
            annotations=annotations,
            superclass=superclass,
            interfaces=interfaces,
            fields=tuple(fields),
            methods=tuple(methods),
            source=source,
        )

    # ------------------------------------------------------------------
    # tree-sitter backend (preferred when available)
    # ------------------------------------------------------------------
    def _parse_with_tree_sitter(self, source: str, file_path: Path, file_hash: str, class_type: ClassType) -> ClassInfo:
        tree = self._ts_parser.parse(bytes(source, "utf-8"))
        root = tree.root_node
        src_bytes = bytes(source, "utf-8")

        def text(node) -> str:
            return src_bytes[node.start_byte : node.end_byte].decode("utf-8")

        package = ""
        imports: list[str] = []
        class_node = None
        for child in root.children:
            if child.type == "package_declaration":
                package = text(child).replace("package", "").replace(";", "").strip()
            elif child.type == "import_declaration":
                imports.append(text(child).replace("import", "").replace(";", "").strip())
            elif child.type in ("class_declaration", "interface_declaration", "enum_declaration", "record_declaration") and class_node is None:
                class_node = child

        if class_node is None:
            raise ParsingError(f"No class/interface declaration found in {file_path} via tree-sitter")

        name_node = class_node.child_by_field_name("name")
        class_name = text(name_node) if name_node else file_path.stem

        annotations: list[str] = []
        modifiers_node = next((c for c in class_node.children if c.type == "modifiers"), None)
        if modifiers_node:
            for c in modifiers_node.children:
                if c.type in ("marker_annotation", "annotation"):
                    ann_name = text(c).lstrip("@").split("(")[0].strip()
                    annotations.append(ann_name)

        superclass = None
        superclass_node = class_node.child_by_field_name("superclass")
        if superclass_node:
            superclass = text(superclass_node).replace("extends", "").strip()

        interfaces: list[str] = []
        interfaces_node = class_node.child_by_field_name("interfaces")
        if interfaces_node:
            interfaces = [t.strip() for t in text(interfaces_node).replace("implements", "").split(",") if t.strip()]

        body = class_node.child_by_field_name("body")
        methods: list[MethodInfo] = []
        fields: list[FieldInfo] = []
        constructor_param_names: set[str] = set()
        has_lombok_ctor_annotation = bool(set(annotations) & {"RequiredArgsConstructor", "AllArgsConstructor"})

        if body:
            # Two passes: fields are conventionally declared *before* the
            # constructor in source order, so constructor_param_names must be
            # fully collected first, or field-vs-constructor-param matching
            # below would silently see an empty set for every field.
            for member in body.children:
                if member.type == "constructor_declaration":
                    params_node = member.child_by_field_name("parameters")
                    if params_node:
                        for p in params_node.children:
                            if p.type == "formal_parameter":
                                pname = p.child_by_field_name("name")
                                if pname:
                                    constructor_param_names.add(text(pname))

            for member in body.children:
                if member.type == "method_declaration":
                    methods.append(self._ts_method_info(member, text))
                elif member.type == "field_declaration":
                    fields.extend(self._ts_field_info(member, text, constructor_param_names, has_lombok_ctor_annotation))

        return ClassInfo(
            file_path=str(file_path),
            file_hash=file_hash,
            package=package,
            class_name=class_name,
            class_type=class_type,
            imports=tuple(imports),
            annotations=tuple(annotations),
            superclass=superclass,
            interfaces=tuple(interfaces),
            fields=tuple(fields),
            methods=tuple(methods),
            source=source,
        )

    def _ts_method_info(self, node, text) -> MethodInfo:
        name_node = node.child_by_field_name("name")
        return_type_node = node.child_by_field_name("type")
        params_node = node.child_by_field_name("parameters")

        modifiers: list[str] = []
        annotations: list[str] = []
        modifiers_node = next((c for c in node.children if c.type == "modifiers"), None)
        if modifiers_node:
            for c in modifiers_node.children:
                if c.type in ("marker_annotation", "annotation"):
                    annotations.append(text(c).lstrip("@").split("(")[0].strip())
                elif c.type not in ("marker_annotation", "annotation"):
                    tok = text(c).strip()
                    if tok:
                        modifiers.append(tok)

        parameters: list[ParameterInfo] = []
        if params_node:
            for p in params_node.children:
                if p.type == "formal_parameter":
                    p_type = p.child_by_field_name("type")
                    p_name = p.child_by_field_name("name")
                    if p_type and p_name:
                        parameters.append(ParameterInfo(name=text(p_name), type=text(p_type)))

        throws_node = next((c for c in node.children if c.type == "throws"), None)
        throws = tuple(t.strip() for t in text(throws_node).replace("throws", "").split(",")) if throws_node else tuple()

        branch_types = {"if_statement", "for_statement", "while_statement", "do_statement", "switch_label", "catch_clause", "ternary_expression"}
        branch_count = sum(1 for n in self._walk(node) if n.type in branch_types)
        for n in self._walk(node):
            if n.type == "binary_expression":
                op = next((c for c in n.children if c.type in ("&&", "||")), None)
                if op:
                    branch_count += 1

        start_line = node.start_point[0] + 1
        end_line = node.end_point[0] + 1

        return MethodInfo(
            name=text(name_node) if name_node else "",
            return_type=text(return_type_node) if return_type_node else "void",
            parameters=tuple(parameters),
            modifiers=tuple(modifiers),
            annotations=tuple(annotations),
            throws=throws,
            start_line=start_line,
            end_line=end_line,
            branch_count=branch_count,
            source=text(node),
        )

    def _ts_field_info(self, node, text, constructor_param_names: set[str], has_lombok_ctor_annotation: bool) -> list[FieldInfo]:
        type_node = node.child_by_field_name("type")
        field_type = text(type_node) if type_node else "Object"

        annotations: list[str] = []
        is_final = False
        modifiers_node = next((c for c in node.children if c.type == "modifiers"), None)
        if modifiers_node:
            for c in modifiers_node.children:
                if c.type in ("marker_annotation", "annotation"):
                    annotations.append(text(c).lstrip("@").split("(")[0].strip())
                elif text(c).strip() == "final":
                    is_final = True

        fields = []
        for declarator in node.children:
            if declarator.type == "variable_declarator":
                name_node = declarator.child_by_field_name("name")
                if name_node:
                    fname = text(name_node)
                    is_ctor_injected = fname in constructor_param_names or (has_lombok_ctor_annotation and is_final)
                    fields.append(FieldInfo(name=fname, type=field_type, annotations=tuple(annotations), is_constructor_injected=is_ctor_injected))
        return fields

    @staticmethod
    def _walk(node):
        stack = [node]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(n.children)

    # ------------------------------------------------------------------
    # shared helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _select_type_declaration(tree, file_path: Path):
        target_name = file_path.stem
        for type_decl in tree.types:
            if type_decl.name == target_name:
                return type_decl
        return tree.types[0] if tree.types else None

    @staticmethod
    def _annotation_name(annotation) -> str:
        return annotation.name

    @classmethod
    def _type_name(cls, type_node) -> Optional[str]:
        if type_node is None:
            return None
        name = getattr(type_node, "name", None)
        if name is None:
            return None
        args = getattr(type_node, "arguments", None)
        if args:
            arg_names = []
            for a in args:
                inner = getattr(a, "type", a)
                arg_names.append(cls._type_name(inner) or "?")
            name = f"{name}<{', '.join(arg_names)}>"
        dims = getattr(type_node, "dimensions", None)
        if dims:
            name += "[]" * len(dims)
        return name

    @staticmethod
    def _extract_block_source(lines: list[str], start_line: int) -> tuple[str, int]:
        """Brace-match from a method's declaration line to find its full
        source text, since javalang only reports the start position."""
        if start_line <= 0 or start_line > len(lines):
            return "", start_line

        depth = 0
        started = False
        end_idx = start_line - 1
        for idx in range(start_line - 1, len(lines)):
            line = lines[idx]
            for ch in line:
                if ch == "{":
                    depth += 1
                    started = True
                elif ch == "}":
                    depth -= 1
            if started and depth <= 0:
                end_idx = idx
                break
            end_idx = idx
        else:
            end_idx = len(lines) - 1

        # Abstract/interface methods have no body; stop at the semicolon line.
        if not started:
            for idx in range(start_line - 1, min(start_line + 2, len(lines))):
                if ";" in lines[idx]:
                    end_idx = idx
                    break

        snippet = "\n".join(lines[start_line - 1 : end_idx + 1])
        return snippet, end_idx + 1

    @staticmethod
    def _count_branches(method_node) -> int:
        count = 0
        for _, node in method_node:
            if isinstance(node, _BRANCH_NODE_TYPES):
                count += 1
            elif isinstance(node, BinaryOperation) and node.operator in ("&&", "||"):
                count += 1
        return count
