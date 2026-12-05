"""Tests for pure-stdlib _tools/ctx_core and ctx_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from ctx_core import (
    TargetFailure,
    audit_context_budgets,
    compress_tool_observation,
    inspect_ctx_bundle,
    rank_repomap_symbols,
    run_ctx_pipeline,
)


def test_budget_audit_smart_crusher_and_repomap(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Clean\n- [Doc](README.md)\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Readme\n", encoding="utf-8")
    clean_ba = audit_context_budgets(tmp_path)
    assert clean_ba["facets"]["context_budget_audit"]["data"]["compliant"] is True

    ba = audit_context_budgets(HARNESS_ROOT)
    d = ba["facets"]["context_budget_audit"]["data"]
    assert d["agents_lines"] <= 80
    assert d["skill_count"] == 6

    raw = "\n".join(["repeat"] * 25 + ["tail"])
    comp = compress_tool_observation(raw, max_lines=6)
    cd = comp["facets"]["headroom_compression"]["data"]
    assert cd["compressed_lines"] < cd["raw_lines"]
    assert cd["savings_percent"] > 50.0

    rm = rank_repomap_symbols({"a.py": "def fn():\n    pass\n", "b.py": "from a import fn\nfn()\n"}, token_budget=50)
    assert rm["facets"]["repomap_packing"]["data"]["packed"][0]["path"] == "a.py"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_ctx_pipeline(HARNESS_ROOT / "fixtures" / "ctx_manifest.json")
    assert report["case_id"] == "CTX-DEMO-001"
    assert report["crusher_summary"]["savings_percent"] > 0.0
    assert report["kg_triples"]["schema"] == "ctx_core.kg_triples/1"

    info = inspect_ctx_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_ctx_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "token-economizer" / "scripts" / "ctx_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "ctx_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "CTX-DEMO-001"
