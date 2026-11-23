"""Offline golden-path behavioral tests for harness-docs-architect engines."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"


def _load_script(skill: str, filename: str) -> ModuleType:
    script = SKILLS_DIR / skill / "scripts" / filename
    if str(script.parent) not in sys.path:
        sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location(script.stem, script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[script.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def test_documentation_linter_and_ast_inspector() -> None:
    dl_mod = _load_script("developer-docs-architect", "doc_linter.py")
    linter = dl_mod.DocumentationLinter(max_bolding_percentage=25.0)
    report = linter.lint_text("# Clean Heading\n\nConcise technical explanation.\n", file_identifier="sample.md")
    assert report.to_dict()["file_path"] == "sample.md"

    ast_mod = _load_script("repo-doc-synchronizer", "doc_ast_inspector.py")
    inspected = ast_mod.inspect_module_ast(Path(__file__).resolve())
    assert inspected is not None
    assert "test_documentation_linter_and_ast_inspector" in [f.name for f in inspected.functions]


def test_hf_doc_builder_and_python_diagrams_engine() -> None:
    db_mod = _load_script("hf-doc-builder-architect", "doc_builder_engine.py")
    svc = db_mod.DefaultHfDocBuilderService()
    assert svc is not None

    pda_mod = _load_script("python-diagrams-architect", "pda_diagram_engine.py")
    spec = pda_mod.DiagramSpec(
        title="Golden Arch",
        filename="golden_arch",
        direction="LR",
        outformat="png",
        nodes=(
            pda_mod.DiagramNode("aws", "compute", "EC2", "API", "api_node"),
            pda_mod.DiagramNode("aws", "database", "RDS", "DB", "db_node"),
        ),
        clusters=(),
        edges=(pda_mod.DiagramEdge("api_node", "db_node", ">>"),),
        show=False,
    )
    lint_report = pda_mod.PythonDiagramsEngine.lint_spec(spec)
    assert lint_report.node_count == 2
    code = pda_mod.PythonDiagramsEngine.generate_code(spec)
    assert "Diagram(" in code and "api_node >> db_node" in code
