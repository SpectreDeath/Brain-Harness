"""Tests for Phase 13 ecosystem_bridges.py, integer-text budgets, Wave 3 triage auto-routing & CLI views."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from re_core.capability_deobf import analyze_capabilities
from re_core.ecosystem_bridges import (
    export_knowledge_graph_triples,
    export_sarif_security_findings,
    inspect_evidence_bundle,
    pack_evidence_bundle,
    project_retained_view,
)
from re_core.io_guard import BudgetExceededError, TargetFailure, enforce_integer_text_budget
from re_core.triage import triage_target

SCRIPT_PATH = HARNESS_ROOT / ".agents" / "skills" / "rea-reverse-engineering" / "scripts" / "re_triage.py"
_SPEC = importlib.util.spec_from_file_location("re_triage_cli_p13", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
cli = _MOD.cli


def test_integer_text_budget_and_sarif_kg_retained_view(tmp_path: Path) -> None:
    # 1. Integer text DoS budget defense
    with pytest.raises(BudgetExceededError) as exc:
        enforce_integer_text_budget({"nums": list(range(1000))}, max_integer_text_bytes=100)
    assert exc.value.parameter == "max_integer_text_bytes"

    # 2. SARIF + Knowledge Graph projection from CAPA/secret sample
    sample = tmp_path / "cap_sample.bin"
    sample.write_bytes(b"https://c2.example.invalid/cmd\x00VirtualAllocEx\x00WriteProcessMemory\x00")
    cap_env = analyze_capabilities(sample)
    sarif = export_sarif_security_findings(cap_env)
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"][0]["ruleId"] == "CAP_PROCESS_INJECTION"

    tri_env = triage_target(sample)
    kg = export_knowledge_graph_triples(cap_env)
    assert any(t["predicate"] == "exhibits_capability" and t["object"] == "CAP_PROCESS_INJECTION" for t in kg["triples"])
    kg_ioc = export_knowledge_graph_triples(tri_env)
    assert any(t["predicate"] == "references_url" for t in kg_ioc["triples"])

    # 3. Retained evidence view paging without reopening target
    page = project_retained_view(cap_env, collection="capabilities", offset=0, limit=1, fields=["id", "attack"])
    assert page["total"] == 1 and page["items"][0]["id"] == "CAP_PROCESS_INJECTION"

    # 4. Auto-routing Wave 3 SPIR-V shader through re_triage
    spv_p = tmp_path / "test.spv"
    spv_p.write_bytes(struct.pack("<5I", 0x07230203, 0x00010500, 1, 16, 0))
    t_spv = triage_target(spv_p)
    assert t_spv["facets"]["routed_inspector"]["data"] == "firmware_carve.gpu_shader"
    assert t_spv["artifact"]["detected_kind"] == "gpu-spirv"

    # 5. CLI sarif-export, kg-export, view
    ev_p = tmp_path / "cap.json"
    ev_p.write_text(json.dumps(cap_env), encoding="utf-8")
    runner = CliRunner()
    assert runner.invoke(cli, ["sarif-export", str(ev_p)]).exit_code == 0
    assert runner.invoke(cli, ["kg-export", str(ev_p)]).exit_code == 0
    vres = runner.invoke(cli, ["view", str(ev_p), "--collection", "capabilities", "--fields", "id"])
    assert vres.exit_code == 0 and json.loads(vres.output)["items"][0]["id"] == "CAP_PROCESS_INJECTION"


def test_evidence_bundle_pack_inspect_integrity_and_bridges(tmp_path: Path) -> None:
    sample1 = tmp_path / "cap_sample.bin"
    sample1.write_bytes(b"https://c2.example.invalid/cmd\x00VirtualAllocEx\x00WriteProcessMemory\x00")
    cap_env = analyze_capabilities(sample1)

    spv_p = tmp_path / "shader.spv"
    spv_p.write_bytes(struct.pack("<5I", 0x07230203, 0x00010500, 1, 16, 0))
    spv_env = triage_target(spv_p)

    bundle = pack_evidence_bundle([cap_env, spv_env], bundle_metadata={"case": "wave4-test"})
    assert bundle["evidence_format"] == 2
    assert bundle["schema"] == "re_core.evidence_bundle/2"
    assert bundle["bundle_id"].startswith("bnd:")
    assert bundle["entry_count"] == 2

    # Filtering by kind, sha256 prefix, and exact evidence_id
    by_kind = inspect_evidence_bundle(bundle, kind="gpu-spirv")
    assert by_kind["matched_count"] == 1
    assert by_kind["entries"][0]["evidence_id"] == spv_env["evidence_id"]

    by_sha = inspect_evidence_bundle(bundle, sha256=cap_env["artifact"]["sha256"][:12])
    assert by_sha["matched_count"] == 1
    assert by_sha["entries"][0]["evidence_id"] == cap_env["evidence_id"]

    by_id = inspect_evidence_bundle(bundle, evidence_id_filter=spv_env["evidence_id"])
    assert by_id["matched_count"] == 1

    # Missing evidence_id_filter raises TargetFailure("selection")
    with pytest.raises(TargetFailure) as sel_exc:
        inspect_evidence_bundle(bundle, evidence_id_filter="ev:0000")
    assert sel_exc.value.failure_kind == "selection"

    # Tampering envelope triggers TargetFailure("integrity")
    tampered_bundle = json.loads(json.dumps(bundle))
    tampered_bundle["entries"][0]["envelope"]["artifact"]["detected_kind"] = "tampered"
    with pytest.raises(TargetFailure) as int_exc:
        inspect_evidence_bundle(tampered_bundle)
    assert int_exc.value.failure_kind == "integrity"

    # Bundle-level SARIF and Knowledge Graph aggregation
    b_sarif = export_sarif_security_findings(bundle)
    assert any(r["ruleId"] == "CAP_PROCESS_INJECTION" for r in b_sarif["runs"][0]["results"])
    b_kg = export_knowledge_graph_triples(bundle)
    assert b_kg["subject"] == bundle["bundle_id"]
    assert any(t["predicate"] == "contains_artifact" for t in b_kg["triples"])
    assert any(t["predicate"] == "exhibits_capability" for t in b_kg["triples"])

    # CLI bundle-pack, bundle-inspect, sarif-export, kg-export on bundle
    env1_p = tmp_path / "env1.json"
    env2_p = tmp_path / "env2.json"
    bundle_p = tmp_path / "bundle.json"
    env1_p.write_text(json.dumps(cap_env), encoding="utf-8")
    env2_p.write_text(json.dumps(spv_env), encoding="utf-8")

    runner = CliRunner()
    pack_res = runner.invoke(cli, ["bundle-pack", str(env1_p), str(env2_p), "--note", "case-1", "-o", str(bundle_p)])
    assert pack_res.exit_code == 0, pack_res.output
    assert bundle_p.is_file()

    insp_res = runner.invoke(cli, ["bundle-inspect", str(bundle_p), "--filter-kind", "gpu-spirv", "--detail", "summary"])
    assert insp_res.exit_code == 0, insp_res.output
    insp_doc = json.loads(insp_res.output)
    assert insp_doc["matched_count"] == 1
    assert insp_doc["delivery_mode"] == "summary"
    assert insp_doc["entries"][0]["envelope_summary"]["parent_evidence_id"] == spv_env["evidence_id"]

    assert runner.invoke(cli, ["sarif-export", str(bundle_p)]).exit_code == 0
    assert runner.invoke(cli, ["kg-export", str(bundle_p)]).exit_code == 0

    # Forged/tampered envelopes and bundles must be rejected by both exporters
    forged_env = json.loads(json.dumps(cap_env))
    forged_env["artifact"]["path"] = "forged.bin"
    with pytest.raises(TargetFailure):
        export_sarif_security_findings(forged_env)
    with pytest.raises(TargetFailure):
        export_knowledge_graph_triples(forged_env)

    forged_bundle = json.loads(json.dumps(bundle))
    forged_bundle["entries"][0]["target"] = "forged.bin"
    with pytest.raises(TargetFailure):
        export_sarif_security_findings(forged_bundle)
    with pytest.raises(TargetFailure):
        export_knowledge_graph_triples(forged_bundle)


def test_standalone_copy_out_works_without_compose(tmp_path: Path) -> None:
    import os
    import shutil
    import subprocess

    dest = tmp_path / "isolated_re"
    shutil.copytree(
        HARNESS_ROOT,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
    )
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "root = Path.cwd()\n"
        "sys.path.insert(0, str(root / '_tools'))\n"
        "import re_core.ecosystem_bridges as eb\n"
        "from re_core.io_guard import TargetFailure\n"
        "from re_core.triage import triage_target\n"
        "assert '_compose' not in sys.modules, sys.modules.keys()\n"
        "assert eb._HAS_COMPOSE is False\n"
        "env = triage_target(root / 'fixtures' / 'sample_minimal.elf')\n"
        "eb.verify_envelope_integrity(env)\n"
        "bnd = eb.pack_evidence_bundle([env])\n"
        "assert eb.inspect_evidence_bundle(bnd)['matched_count'] == 1\n"
        "assert eb.export_sarif_security_findings(bnd)['version'] == '2.1.0'\n"
        "assert eb.export_knowledge_graph_triples(bnd)['schema'] == 're_core.kg_triples/1'\n"
        "tampered = json.loads(json.dumps(env))\n"
        "tampered['artifact']['detected_kind'] = 'tampered'\n"
        "try:\n"
        "    eb.verify_envelope_integrity(tampered)\n"
        "    raise AssertionError('tampered envelope must fail')\n"
        "except TargetFailure as exc:\n"
        "    assert exc.failure_kind == 'integrity'\n"
        "print('STANDALONE_RE_OK')\n"
    )
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(dest),
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "STANDALONE_RE_OK" in proc.stdout
