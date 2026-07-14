from agent.project_index import ProjectClassIndex


def _build_source_tree(tmp_path):
    service_dir = tmp_path / "com/example/demo/service"
    service_dir.mkdir(parents=True)
    (service_dir / "InvoiceGenerationReport.java").write_text(
        "package com.example.demo.service;\npublic class InvoiceGenerationReport {}\n", encoding="utf-8"
    )
    return tmp_path


def test_resolve_finds_class_by_simple_name(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    assert index.resolve("InvoiceGenerationReport") == "com.example.demo.service.InvoiceGenerationReport"


def test_resolve_returns_none_for_unknown_class(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    assert index.resolve("SomethingNotInTheProject") is None


def test_correct_import_fixes_wrong_package(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    corrected = index.correct_import("com.example.demo.report.InvoiceGenerationReport")
    assert corrected == "com.example.demo.service.InvoiceGenerationReport"


def test_correct_import_leaves_correct_import_unchanged(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    imp = "com.example.demo.service.InvoiceGenerationReport"
    assert index.correct_import(imp) == imp


def test_correct_import_leaves_static_imports_untouched(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    assert index.correct_import("static org.mockito.Mockito.when") == "static org.mockito.Mockito.when"


def test_correct_import_leaves_unknown_external_types_untouched(tmp_path):
    root = _build_source_tree(tmp_path)
    index = ProjectClassIndex(root)
    assert index.correct_import("java.util.List") == "java.util.List"


def test_handles_missing_source_dir_gracefully(tmp_path):
    index = ProjectClassIndex(tmp_path / "does-not-exist")
    assert index.resolve("Anything") is None
    assert index.correct_import("com.example.Anything") == "com.example.Anything"
