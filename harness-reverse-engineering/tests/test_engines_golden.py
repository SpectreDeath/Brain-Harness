"""Offline golden-path behavioral tests for harness-reverse-engineering engines."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

from click.testing import CliRunner


HARNESS_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = HARNESS_ROOT / ".agents" / "skills"
FIXTURES_DIR = HARNESS_ROOT / "fixtures"
STAGES_DIR = HARNESS_ROOT / "stages"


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


def test_epistemic_isnad_audit_verify_and_brief(tmp_path: Path) -> None:
    isnad_mod = _load_script("epistemic-isnad-audit", "isnad_audit.py")
    runner = CliRunner()

    proof_path = STAGES_DIR / "03_delivery" / "output" / "isnad_proof.json"
    ok_res = runner.invoke(isnad_mod.cli, ["verify", str(proof_path), "--root", str(HARNESS_ROOT), "--strict", "--json-output"])
    assert ok_res.exit_code == 0, ok_res.output
    ok_json = json.loads(ok_res.output)
    assert ok_json["verified"] == 5
    assert ok_json["broken_nodes"] == 0

    # Brief HTML generation
    brief_out = tmp_path / "isnad_brief.html"
    brief_res = runner.invoke(isnad_mod.cli, ["brief", str(proof_path), "--root", str(HARNESS_ROOT), "--output", str(brief_out)])
    assert brief_res.exit_code == 0, brief_res.output
    brief_html = brief_out.read_text(encoding="utf-8")
    assert "flowchart LR" in brief_html
    assert "VERIFIED" in brief_html

    # Failure modes: missing file, out-of-range line slice, SHA mismatch, empty lineage
    bad_cases = [
        {"decision_id": "bad1", "claims": [{"id": "C1", "assertion": "Missing", "lineage": [{"path": "no_such_file.py"}]}]},
        {"decision_id": "bad2", "claims": [{"id": "C2", "assertion": "Lines", "lineage": [{"path": "fixtures/reconstructed_add.py", "line_range": [1, 9999]}]}]},
        {"decision_id": "bad3", "claims": [{"id": "C3", "assertion": "Hash", "lineage": [{"path": "fixtures/reconstructed_add.py", "sha256": "0" * 64}]}]},
        {"decision_id": "bad4", "claims": [{"id": "C4", "assertion": "Empty", "lineage": []}]},
    ]
    for idx, payload in enumerate(bad_cases):
        p = tmp_path / f"bad_{idx}.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        res = runner.invoke(isnad_mod.cli, ["verify", str(p), "--root", str(HARNESS_ROOT), "--strict"])
        assert res.exit_code != 0, f"Expected strict failure for case {idx}"


def test_pipeline_stage_artifacts_self_contained_and_verified() -> None:
    isnad_mod = _load_script("epistemic-isnad-audit", "isnad_audit.py")
    runner = CliRunner()

    for name in ("rea_inspect.json", "elf_forensics.json"):
        txt = (STAGES_DIR / "01_research" / "output" / name).read_text(encoding="utf-8")
        assert "Brain Harness" not in txt
        assert "D:\\" not in txt and "C:\\" not in txt

    rol_path = STAGES_DIR / "02_draft" / "output" / "rol_ledger.json"
    rol_data = json.loads(rol_path.read_text(encoding="utf-8"))
    ev_values = list(rol_data["evidence"].values())
    assert ev_values and all(ev["facet_availability"] for ev in ev_values)

    isnad_path = STAGES_DIR / "03_delivery" / "output" / "isnad_proof.json"
    assert runner.invoke(isnad_mod.cli, ["verify", str(isnad_path), "--root", str(HARNESS_ROOT), "--strict"]).exit_code == 0
