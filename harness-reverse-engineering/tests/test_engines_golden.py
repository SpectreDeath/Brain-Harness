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
    assert ok_json["verification_scope"] == "lineage_integrity_only"
    assert ok_json["claim_truth_verified"] is False

    # Brief HTML generation
    brief_out = tmp_path / "isnad_brief.html"
    brief_res = runner.invoke(isnad_mod.cli, ["brief", str(proof_path), "--root", str(HARNESS_ROOT), "--output", str(brief_out)])
    assert brief_res.exit_code == 0, brief_res.output
    brief_html = brief_out.read_text(encoding="utf-8")
    assert "flowchart LR" in brief_html
    assert "VERIFIED" in brief_html

    # Failure modes: missing file, out-of-range line slice, SHA mismatch, empty lineage, missing sha256, missing excerpt
    import hashlib
    re_raw = (HARNESS_ROOT / "fixtures" / "reconstructed_add.py").read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    re_sha = hashlib.sha256(re_raw).hexdigest()
    bad_cases = [
        {"decision_id": "bad1", "claims": [{"id": "C1", "assertion": "Missing", "lineage": [{"path": "no_such_file.py"}]}]},
        {"decision_id": "bad2", "claims": [{"id": "C2", "assertion": "Lines", "lineage": [{"path": "fixtures/reconstructed_add.py", "line_range": [1, 9999]}]}]},
        {"decision_id": "bad3", "claims": [{"id": "C3", "assertion": "Hash", "lineage": [{"path": "fixtures/reconstructed_add.py", "sha256": "0" * 64}]}]},
        {"decision_id": "bad4", "claims": [{"id": "C4", "assertion": "Empty", "lineage": []}]},
        {"decision_id": "bad5", "claims": [{"id": "C5", "assertion": "False claim on existing file", "lineage": [{"path": "fixtures/reconstructed_add.py"}]}]},
        {"decision_id": "bad6", "claims": [{"id": "C6", "assertion": "Wrong excerpt", "lineage": [{"path": "fixtures/reconstructed_add.py", "sha256": re_sha, "contains": "NO_SUCH_SYMBOL"}]}]},
    ]
    for idx, payload in enumerate(bad_cases):
        p = tmp_path / f"bad_{idx}.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        res = runner.invoke(isnad_mod.cli, ["verify", str(p), "--root", str(HARNESS_ROOT), "--strict"])
        assert res.exit_code != 0, f"Expected strict failure for case {idx}"


def test_rol_v2_governance_refuses_empty_unowned_and_unverified(tmp_path: Path) -> None:
    tools_dir = HARNESS_ROOT / "_tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    from re_core.envelope import build_envelope, make_artifact, make_facet, make_signature
    from re_core.rol_v2 import evaluate_v2_governance
    import hashlib

    owner_file = HARNESS_ROOT / "fixtures" / "reconstructed_add.py"
    owner_sha = hashlib.sha256(owner_file.read_bytes()).hexdigest()
    sealed_env = build_envelope(
        artifact=make_artifact("fixtures/sample_minimal.wasm", "b" * 64, 36, "wasm", "WASM"),
        facets={"wasm_exports": make_facet("wasm_exports", [{"name": "add"}])},
        signatures=[make_signature("wasm_export", "add")],
        tool="test_rol_v2",
    )
    ev_id = sealed_env["evidence_id"]
    valid_cert = {
        "obligations": [{
            "id": "ob_good",
            "disposition": "verified",
            "owner_path": "fixtures/reconstructed_add.py",
            "owner_sha256": owner_sha,
            "evidence_ids": [ev_id],
        }],
        "evidence": {ev_id: {"provider_id": "re_core", "normalized_result": sealed_env}},
    }
    ok = evaluate_v2_governance(valid_cert, root=HARNESS_ROOT, check_owners=True)
    assert ok["v2_closed"] is True, ok

    # Legacy fixture with mismatched inner evidence_id is honestly refused instead of rubber-stamped
    rol_path = STAGES_DIR / "02_draft" / "output" / "rol_ledger.json"
    rol_data = json.loads(rol_path.read_text(encoding="utf-8"))
    legacy_res = evaluate_v2_governance(rol_data, root=HARNESS_ROOT, check_owners=True)
    assert legacy_res["v2_closed"] is False
    assert any("evidence_id_checksum_mismatch" in r["reason"] for r in legacy_res["incomplete_obligations"])

    # Empty, unowned, evidence-free, unresolved, and tampered-evidence ledgers must NOT close
    for bad_cert in (
        {"obligations": [], "evidence": {}},
        {"obligations": [{"id": "ob1", "disposition": "unowned"}], "evidence": {}},
        {"obligations": [{"id": "ob2", "disposition": "verified", "owner_path": "fixtures/reconstructed_add.py", "evidence_ids": []}], "evidence": {}},
        {"obligations": [{"id": "ob3", "disposition": "verified", "evidence_ids": ["ev:missing"]}], "evidence": {}},
        {"obligations": [{"id": "ob4", "disposition": "verified", "owner_path": "fixtures/reconstructed_add.py", "evidence_ids": ["ev:bad"]}], "evidence": {"ev:bad": {"normalized_result": {"artifact": {}, "facets": {}, "evidence_id": "ev:" + "0" * 64}}}},
    ):
        res = evaluate_v2_governance(bad_cert, root=HARNESS_ROOT, check_owners=False)
        assert res["v2_closed"] is False, f"Expected open ledger for {bad_cert}"
        assert res["incomplete_obligations"]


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
