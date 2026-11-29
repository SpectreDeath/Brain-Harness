"""Hermetic execution trial for Rank #2 emergent macro-capability: cap_docs_as_code_ast_pipeline.

Trial Specification (2026-11-29 Plan Part I §1.5):
1. Step 1 (AST Audit, Drift Check & Scaffold): repo-doc-synchronizer (DocSynchronizerEngine)
2. Step 2 (Style & Bolding Lint): developer-docs-architect (DocumentationLinter)
3. Step 3 (Autodoc AST, ToC Audit & Style Verification): hf-doc-builder-architect
   (DocAstStaticAnalyzer, TocIntegrityAuditor, DefaultHfDocBuilderService)
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import pytest


def _load_script_module(module_name: str, rel_path: str):
    root = Path(__file__).resolve().parent.parent
    script_path = root / rel_path
    spec = importlib.util.spec_from_file_location(module_name, str(script_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.unit
def test_cap_docs_as_code_ast_pipeline_trial(tmp_path: Path) -> None:
    """Execute end-to-end hermetic trial for cap_docs_as_code_ast_pipeline in tmp_path."""
    repo_dir = tmp_path / "trial_docs_repo"
    pkg_dir = repo_dir / "src" / "sample_pkg"
    docs_dir = repo_dir / "docs"
    pkg_dir.mkdir(parents=True)
    docs_dir.mkdir(parents=True)

    # -------------------------------------------------------------------------
    # Fixture Setup: Seeded Python package + deliberately drifted docs
    # -------------------------------------------------------------------------
    (pkg_dir / "__init__.py").write_text('"""Sample package."""\n', encoding="utf-8")
    calc_source = (
        '"""Calculator utilities for AST docs trial."""\n\n\n'
        "class Calculator:\n"
        '    """Performs bounded arithmetic calculations."""\n\n'
        "    def add(self, a: float, b: float) -> float:\n"
        '        """Return the sum of two numbers."""\n'
        "        return a + b\n\n\n"
        "def compute_ratio(numerator: float, denominator: float = 1.0) -> float:\n"
        '    """Compute a safe ratio between numerator and denominator."""\n'
        "    return numerator / denominator if denominator else 0.0\n"
    )
    calc_py = pkg_dir / "calculator.py"
    calc_py.write_text(calc_source, encoding="utf-8")

    # Seed docs/calculator_api.md with stale symbol, broken link, heading skip, and >10% bolding
    api_doc = docs_dir / "calculator_api.md"
    api_doc.write_text(
        "# Calculator API\n\n"
        "### Skipped Heading\n\n"
        "**Critical** **Legacy** **Warning** **Reference** **Notice** **Alert**.\n\n"
        "Use `def compute_ratio_legacy()` from [calculator.py](../src/sample_pkg/calculator.py).\n"
        "See also [Missing Page](./missing_page.md).\n",
        encoding="utf-8",
    )

    # Seed docs/_toctree.yml with a valid page and a non-existent ghost_section
    toc_file = docs_dir / "_toctree.yml"
    toc_file.write_text(
        "- sections:\n"
        "  - local: calculator_api\n"
        "    title: Calculator API\n"
        "  - local: ghost_section\n"
        "    title: Ghost Section\n"
        "  title: API Reference\n",
        encoding="utf-8",
    )

    # Load all three skill script adapters
    sync_mod = _load_script_module(
        "trial_doc_synchronizer",
        ".agents/skills/repo-doc-synchronizer/scripts/doc_synchronizer.py",
    )
    linter_mod = _load_script_module(
        "trial_doc_linter",
        ".agents/skills/developer-docs-architect/scripts/doc_linter.py",
    )
    builder_mod = _load_script_module(
        "trial_doc_builder_engine",
        ".agents/skills/hf-doc-builder-architect/scripts/doc_builder_engine.py",
    )

    # =========================================================================
    # Pre-fix Gate: Each stage deterministically detects its planted defects
    # =========================================================================
    sync_engine = sync_mod.DocSynchronizerEngine(root_dir=repo_dir)
    pre_audit = sync_engine.audit(target_dir=pkg_dir, min_coverage=50.0)
    assert pre_audit.total_modules >= 1

    pre_drift = sync_engine.drift_check(docs_dir=docs_dir, check_symbols=True)
    assert pre_drift.has_drift is True
    assert len(pre_drift.broken_links) >= 1, "Expected broken link ./missing_page.md"
    assert len(pre_drift.stale_symbols) >= 1, "Expected stale symbol compute_ratio_legacy"

    doc_linter = linter_mod.DocumentationLinter(max_bolding_percentage=10.0)
    pre_lint = doc_linter.lint_directory(docs_dir)
    assert pre_lint.valid is False
    pre_rules = {f.rule for r in pre_lint.reports for f in r.findings}
    assert "BoldingRatio" in pre_rules
    assert "HeadingHierarchy" in pre_rules

    pre_diags, pre_orphans = builder_mod.TocIntegrityAuditor.audit_toc(docs_dir)
    assert any(not d.is_valid and d.entry == "ghost_section" for d in pre_diags)
    assert pre_orphans == ()

    # =========================================================================
    # Step 1 Remediation: Scaffold clean API docs from live AST
    # =========================================================================
    scaffolded = sync_engine.scaffold(calc_py, doc_type="api", output_path=api_doc)
    assert scaffolded == api_doc.resolve()

    post_drift = sync_engine.drift_check(docs_dir=docs_dir, check_symbols=True)
    assert post_drift.has_drift is False, f"Unexpected post-scaffold drift: {post_drift.to_dict()}"
    assert len(post_drift.broken_links) == 0
    assert len(post_drift.stale_symbols) == 0

    # =========================================================================
    # Step 2 Verification: developer-docs-architect style & bolding lint pass
    # =========================================================================
    post_lint = doc_linter.lint_directory(docs_dir)
    assert post_lint.valid is True, f"Post-scaffold lint failed: {post_lint.to_dict()}"
    assert post_lint.failed_files == 0

    # =========================================================================
    # Step 3 Verification: hf-doc-builder-architect AST, ToC, & style checks
    # =========================================================================
    toc_file.write_text(
        "- sections:\n"
        "  - local: calculator_api\n"
        "    title: Calculator API\n"
        "  title: API Reference\n",
        encoding="utf-8",
    )
    post_diags, post_orphans = builder_mod.TocIntegrityAuditor.audit_toc(docs_dir)
    assert post_diags and all(d.is_valid for d in post_diags)
    assert post_orphans == ()

    sigs = builder_mod.DocAstStaticAnalyzer.parse_source(calc_source)
    sig_names = {s.object_path for s in sigs}
    assert {"Calculator", "add", "compute_ratio"}.issubset(sig_names)

    hf_service = builder_mod.DefaultHfDocBuilderService()
    hf_style = hf_service.lint_style(api_doc)
    assert hf_style.issues_count == 0, f"HF style lint issues: {hf_style.diagnostics}"
