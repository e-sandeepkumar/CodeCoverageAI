"""Deterministic (no-LLM) JUnit test generation for JDBC-backed DAO/DAOImpl
methods (Step 4 + the Step 7 LLM-optimization rule: DAO/CRUD/simple-mapping
tests are mechanical — mock the JdbcTemplate/NamedParameterJdbcTemplate call
the method makes, assert the return value, assert the empty/exception
handling — so they're templated directly instead of spending an LLM call).

Only a bounded set of well-known call shapes is recognized (see
``_detect_shape``): a single JdbcTemplate/NamedParameterJdbcTemplate call to
``query``, ``queryForObject``, or ``update`` with a return type this module
knows how to assert on. Anything else (batchUpdate, SimpleJdbcCall, multiple
JDBC calls in one method, custom ResultSetExtractor logic, unusual return
types) is left for the caller to route to the LLM generator instead of
guessing at a template that might not compile.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from agent.models import ClassInfo, GeneratedTestMethod, MethodInfo, TestClassInfo

JDBC_DEPENDENCY_TYPES = {"JdbcTemplate", "NamedParameterJdbcTemplate", "SimpleJdbcCall"}

_LIST_RETURN_RE = re.compile(r"^(?:java\.util\.)?List<\s*([\w.]+)\s*>$")
_INT_LIKE = {"int", "Integer", "long", "Long"}
_BOOL_LIKE = {"boolean", "Boolean"}

_PRIMITIVE_LITERALS = {
    "String": '"test-value"',
    "Long": "1L",
    "long": "1L",
    "Integer": "1",
    "int": "1",
    "Boolean": "true",
    "boolean": "true",
    "Double": "1.0",
    "double": "1.0",
    "Float": "1.0f",
    "float": "1.0f",
}

_BASE_IMPORTS = {
    "static org.mockito.Mockito.when",
    "static org.mockito.Mockito.verify",
    "static org.mockito.Mockito.mock",
    "static org.mockito.ArgumentMatchers.any",
    "static org.mockito.ArgumentMatchers.anyString",
    "static org.junit.jupiter.api.Assertions.assertEquals",
    "static org.junit.jupiter.api.Assertions.assertNotNull",
    "static org.junit.jupiter.api.Assertions.assertTrue",
    "static org.junit.jupiter.api.Assertions.assertFalse",
    "static org.junit.jupiter.api.Assertions.assertThrows",
    "org.springframework.dao.DataAccessException",
}


def _simple_name(type_name: str) -> str:
    return type_name.rstrip("[]").split("<")[0].split(".")[-1]


def _fake_value(type_name: str) -> str:
    simple = _simple_name(type_name)
    if simple in _PRIMITIVE_LITERALS:
        return _PRIMITIVE_LITERALS[simple]
    return f"mock({simple}.class)"


def _resolve_import(simple_type: str, class_info: ClassInfo) -> Optional[str]:
    return next((imp for imp in class_info.imports if imp.endswith(f".{simple_type}")), None)


def _find_matching_paren(source: str, open_idx: int) -> int:
    depth = 0
    i = open_idx
    n = len(source)
    while i < n:
        c = source[i]
        if c == '"':
            i += 1
            while i < n and source[i] != '"':
                i += 2 if source[i] == "\\" else 1
            i += 1
            continue
        if c == "'":
            i += 1
            while i < n and source[i] != "'":
                i += 2 if source[i] == "\\" else 1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            current.append(c)
            i += 1
            while i < n and text[i] != '"':
                current.append(text[i])
                if text[i] == "\\" and i + 1 < n:
                    i += 1
                    current.append(text[i])
                i += 1
            if i < n:
                current.append(text[i])
            i += 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(c)
        i += 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _call_args(source: str, field_name: str, call_name: str) -> Optional[list[str]]:
    match = re.search(rf"\b{re.escape(field_name)}\.{re.escape(call_name)}\s*\(", source)
    if not match:
        return None
    open_idx = match.end() - 1
    close_idx = _find_matching_paren(source, open_idx)
    if close_idx == -1:
        return None
    return _split_top_level(source[open_idx + 1 : close_idx])


def _method_call_args(method: MethodInfo) -> str:
    return ", ".join(_fake_value(p.type) for p in method.parameters)


def _cap(name: str) -> str:
    return name[0].upper() + name[1:] if name else name


@dataclass
class _Shape:
    kind: str  # "query_list" | "query_object" | "update"
    field_name: str
    field_type: str
    second_arg_is_class_literal: bool = False
    class_literal_text: str = ""
    param_source_is_map: bool = False


def _detect_shape(method: MethodInfo, jdbc_fields: dict[str, str]) -> Optional[_Shape]:
    source = method.source
    for field_type, field_name in jdbc_fields.items():
        if field_type == "SimpleJdbcCall":
            continue  # not templated — routed to the LLM generator instead

        prefix = rf"\b{re.escape(field_name)}\."
        if re.search(prefix + r"queryForObject\s*\(", source):
            args = _call_args(source, field_name, "queryForObject") or []
            second = args[1].strip() if len(args) > 1 else ""
            is_class_literal = second.endswith(".class")
            return _Shape(
                "query_object",
                field_name,
                field_type,
                second_arg_is_class_literal=is_class_literal,
                class_literal_text=second if is_class_literal else "",
            )

        if re.search(prefix + r"query\s*\(", source):
            return _Shape("query_list", field_name, field_type)

        if re.search(prefix + r"batchUpdate\s*\(", source):
            continue  # not templated — routed to the LLM generator instead

        if re.search(prefix + r"update\s*\(", source):
            if method.return_type not in (_INT_LIKE | _BOOL_LIKE | {"void"}):
                continue  # unusual return shape for an update() wrapper — let the LLM handle it
            args = _call_args(source, field_name, "update") or []
            second = args[1] if len(args) > 1 else ""
            is_map = field_type == "NamedParameterJdbcTemplate" and bool(re.search(r"\bMap\b|HashMap|Map\.of", second))
            return _Shape("update", field_name, field_type, param_source_is_map=is_map)

    return None


def _render_query_list(
    method: MethodInfo, shape: _Shape, class_info: ClassInfo, inject_mocks_field: str, existing_names: set[str]
) -> tuple[list[GeneratedTestMethod], set[str]]:
    match = _LIST_RETURN_RE.match(method.return_type)
    element_simple = _simple_name(match.group(1)) if match else "Object"

    imports = set(_BASE_IMPORTS) | {"java.util.List", "java.util.Collections", "org.springframework.jdbc.core.RowMapper"}
    resolved = _resolve_import(element_simple, class_info)
    if resolved:
        imports.add(resolved)

    args = _method_call_args(method)
    call_expr = f"{inject_mocks_field}.{method.name}({args})"
    query_args = _call_args(method.source, shape.field_name, "query") or []
    matcher_suffix = ", any(Object[].class)" if len(query_args) > 2 else ""
    stub_call = f"{shape.field_name}.query(anyString(), any(RowMapper.class){matcher_suffix})"

    methods: list[GeneratedTestMethod] = []

    name = f"test{_cap(method.name)}_returnsList_whenRowsFound"
    if name not in existing_names:
        methods.append(
            GeneratedTestMethod(
                name=name,
                code=(
                    f"@Test\n"
                    f"void {name}() {{\n"
                    f"    List<{element_simple}> expected = List.of(mock({element_simple}.class));\n"
                    f"    when({stub_call}).thenReturn(expected);\n\n"
                    f"    List<{element_simple}> result = {call_expr};\n\n"
                    f"    assertEquals(expected, result);\n"
                    f"    verify({shape.field_name}).query(anyString(), any(RowMapper.class){matcher_suffix});\n"
                    f"}}"
                ),
                target_method=method.name,
                category="happy-path",
            )
        )

    name = f"test{_cap(method.name)}_returnsEmptyList_whenNoRowsFound"
    if name not in existing_names:
        methods.append(
            GeneratedTestMethod(
                name=name,
                code=(
                    f"@Test\n"
                    f"void {name}() {{\n"
                    f"    when({stub_call}).thenReturn(Collections.emptyList());\n\n"
                    f"    List<{element_simple}> result = {call_expr};\n\n"
                    f"    assertNotNull(result);\n"
                    f"    assertTrue(result.isEmpty());\n"
                    f"}}"
                ),
                target_method=method.name,
                category="edge-case",
            )
        )

    name = f"test{_cap(method.name)}_throwsDataAccessException_whenQueryFails"
    if name not in existing_names:
        methods.append(
            GeneratedTestMethod(
                name=name,
                code=(
                    f"@Test\n"
                    f"void {name}() {{\n"
                    f"    when({stub_call}).thenThrow(new DataAccessException(\"query failed\") {{}});\n\n"
                    f"    assertThrows(DataAccessException.class, () -> {call_expr});\n"
                    f"}}"
                ),
                target_method=method.name,
                category="exception",
            )
        )

    return methods, imports


def _render_query_object(
    method: MethodInfo, shape: _Shape, class_info: ClassInfo, inject_mocks_field: str, existing_names: set[str]
) -> tuple[list[GeneratedTestMethod], set[str]]:
    return_type = method.return_type
    return_simple = _simple_name(return_type)
    fake_return = _fake_value(return_type)

    imports = set(_BASE_IMPORTS) | {"org.springframework.dao.EmptyResultDataAccessException"}
    resolved = _resolve_import(return_simple, class_info)
    if resolved:
        imports.add(resolved)

    query_args = _call_args(method.source, shape.field_name, "queryForObject") or []
    matcher_suffix = ", any(Object[].class)" if len(query_args) > 2 else ""
    if shape.second_arg_is_class_literal:
        # Use the literal text from the actual call site (e.g. "Integer.class"),
        # never derived from the method's own return type: a primitive return
        # type like `int` would otherwise produce `eq(int.class)`, which is a
        # different (and never-matching) Class object than `Integer.class`.
        second_matcher = f"eq({shape.class_literal_text})"
        imports.add("static org.mockito.ArgumentMatchers.eq")
    else:
        second_matcher = "any(RowMapper.class)"
        imports.add("org.springframework.jdbc.core.RowMapper")

    stub_call = f"{shape.field_name}.queryForObject(anyString(), {second_matcher}{matcher_suffix})"
    args = _method_call_args(method)
    call_expr = f"{inject_mocks_field}.{method.name}({args})"

    methods: list[GeneratedTestMethod] = []

    name = f"test{_cap(method.name)}_returnsResult_whenFound"
    if name not in existing_names:
        methods.append(
            GeneratedTestMethod(
                name=name,
                code=(
                    f"@Test\n"
                    f"void {name}() {{\n"
                    f"    {return_type} expected = {fake_return};\n"
                    f"    when({stub_call}).thenReturn(expected);\n\n"
                    f"    {return_type} result = {call_expr};\n\n"
                    f"    assertEquals(expected, result);\n"
                    f"    verify({shape.field_name}).queryForObject(anyString(), {second_matcher}{matcher_suffix});\n"
                    f"}}"
                ),
                target_method=method.name,
                category="happy-path",
            )
        )

    handles_empty_internally = "EmptyResultDataAccessException" in method.source and "catch" in method.source
    name = f"test{_cap(method.name)}_whenNotFound"
    if name not in existing_names:
        if handles_empty_internally:
            body = (
                f"    when({stub_call}).thenThrow(new EmptyResultDataAccessException(1));\n\n"
                f"    {return_type} result = {call_expr};\n\n"
                f"    assertNull(result);\n"
            )
            imports.add("static org.junit.jupiter.api.Assertions.assertNull")
        else:
            body = (
                f"    when({stub_call}).thenThrow(new EmptyResultDataAccessException(1));\n\n"
                f"    assertThrows(EmptyResultDataAccessException.class, () -> {call_expr});\n"
            )
        methods.append(
            GeneratedTestMethod(name=name, code=f"@Test\nvoid {name}() {{\n{body}}}", target_method=method.name, category="edge-case")
        )

    name = f"test{_cap(method.name)}_throwsDataAccessException_whenQueryFails"
    if name not in existing_names:
        methods.append(
            GeneratedTestMethod(
                name=name,
                code=(
                    f"@Test\n"
                    f"void {name}() {{\n"
                    f"    when({stub_call}).thenThrow(new DataAccessException(\"query failed\") {{}});\n\n"
                    f"    assertThrows(DataAccessException.class, () -> {call_expr});\n"
                    f"}}"
                ),
                target_method=method.name,
                category="exception",
            )
        )

    return methods, imports


def _render_update(
    method: MethodInfo, shape: _Shape, class_info: ClassInfo, inject_mocks_field: str, existing_names: set[str]
) -> tuple[list[GeneratedTestMethod], set[str]]:
    return_type = method.return_type
    imports = set(_BASE_IMPORTS)

    if shape.field_type == "NamedParameterJdbcTemplate":
        if shape.param_source_is_map:
            second_matcher = "any(Map.class)"
            imports.add("java.util.Map")
        else:
            second_matcher = "any(SqlParameterSource.class)"
            imports.add("org.springframework.jdbc.core.namedparam.SqlParameterSource")
    else:
        second_matcher = "any(Object[].class)"

    stub_call = f"{shape.field_name}.update(anyString(), {second_matcher})"
    args = _method_call_args(method)
    call_expr = f"{inject_mocks_field}.{method.name}({args})"

    methods: list[GeneratedTestMethod] = []

    name = f"test{_cap(method.name)}_updatesSuccessfully"
    if name not in existing_names:
        if return_type in _INT_LIKE:
            body = (
                f"    when({stub_call}).thenReturn(1);\n\n"
                f"    {return_type} result = {call_expr};\n\n"
                f"    assertEquals(1, result);\n"
                f"    verify({shape.field_name}).update(anyString(), {second_matcher});\n"
            )
        elif return_type in _BOOL_LIKE:
            body = (
                f"    when({stub_call}).thenReturn(1);\n\n"
                f"    {return_type} result = {call_expr};\n\n"
                f"    assertTrue(result);\n"
                f"    verify({shape.field_name}).update(anyString(), {second_matcher});\n"
            )
        else:  # void
            body = (
                f"    when({stub_call}).thenReturn(1);\n\n"
                f"    {call_expr};\n\n"
                f"    verify({shape.field_name}).update(anyString(), {second_matcher});\n"
            )
        methods.append(
            GeneratedTestMethod(name=name, code=f"@Test\nvoid {name}() {{\n{body}}}", target_method=method.name, category="happy-path")
        )

    if return_type != "void":
        name = f"test{_cap(method.name)}_noRowsAffected"
        if name not in existing_names:
            assertion = "assertEquals(0, result);" if return_type in _INT_LIKE else "assertFalse(result);"
            body = (
                f"    when({stub_call}).thenReturn(0);\n\n"
                f"    {return_type} result = {call_expr};\n\n"
                f"    {assertion}\n"
            )
            methods.append(
                GeneratedTestMethod(name=name, code=f"@Test\nvoid {name}() {{\n{body}}}", target_method=method.name, category="edge-case")
            )

    name = f"test{_cap(method.name)}_throwsDataAccessException_whenUpdateFails"
    if name not in existing_names:
        body = (
            f"    when({stub_call}).thenThrow(new DataAccessException(\"update failed\") {{}});\n\n"
            f"    assertThrows(DataAccessException.class, () -> {call_expr});\n"
        )
        methods.append(
            GeneratedTestMethod(name=name, code=f"@Test\nvoid {name}() {{\n{body}}}", target_method=method.name, category="exception")
        )

    return methods, imports


class DeterministicDaoTestGenerator:
    __test__ = False  # not a pytest test class, just named Test*

    def applies_to(self, class_info: ClassInfo) -> bool:
        return any(f.type in JDBC_DEPENDENCY_TYPES for f in class_info.dependency_fields)

    def generate(
        self, class_info: ClassInfo, test_class_info: TestClassInfo, uncovered_method_names: list[str]
    ) -> tuple[list[GeneratedTestMethod], list[str], list[str]]:
        """Returns (new_methods, new_imports, unhandled_method_names). Methods
        in unhandled_method_names should be routed to the LLM generator."""
        jdbc_fields = {f.type: f.name for f in class_info.dependency_fields if f.type in JDBC_DEPENDENCY_TYPES}
        if not jdbc_fields:
            return [], [], list(uncovered_method_names)

        inject_mocks_field = test_class_info.inject_mocks_field or (class_info.class_name[0].lower() + class_info.class_name[1:])
        seen_names: set[str] = set(test_class_info.existing_test_method_names)

        new_methods: list[GeneratedTestMethod] = []
        imports: set[str] = set()
        unhandled: list[str] = []

        for method in class_info.methods:
            if method.name not in uncovered_method_names or not method.is_testable:
                continue

            shape = _detect_shape(method, jdbc_fields)
            if shape is None:
                unhandled.append(method.name)
                continue

            if shape.kind == "query_list":
                generated, method_imports = _render_query_list(method, shape, class_info, inject_mocks_field, seen_names)
            elif shape.kind == "query_object":
                generated, method_imports = _render_query_object(method, shape, class_info, inject_mocks_field, seen_names)
            else:
                generated, method_imports = _render_update(method, shape, class_info, inject_mocks_field, seen_names)

            for m in generated:
                seen_names.add(m.name)
            new_methods.extend(generated)
            imports.update(method_imports)

        existing_imports = set(test_class_info.imports)
        filtered_imports = sorted(imp for imp in imports if imp not in existing_imports)
        return new_methods, filtered_imports, unhandled
