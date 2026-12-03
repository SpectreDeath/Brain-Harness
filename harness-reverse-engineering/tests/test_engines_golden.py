"""Offline golden-path behavioral tests for harness-reverse-engineering engines."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import py_compile
import struct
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


def _build_synthetic_pe32(clr_rva: int, clr_size: int) -> bytes:
    """Build a minimal 512-byte PE32 header with controllable Data Directory #14 (CLR RVA)."""
    buf = bytearray(512)
    buf[0:2] = b"MZ"
    e_lfanew = 0x80
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    opt_offset = e_lfanew + 24
    struct.pack_into("<H", buf, opt_offset, 0x010B)  # PE32 magic
    clr_offset = opt_offset + 96 + (14 * 8)
    struct.pack_into("<II", buf, clr_offset, clr_rva, clr_size)
    return bytes(buf)


def test_rea_toolkit_detect_inspect_signatures_and_sanitize(tmp_path: Path) -> None:
    rea_mod = _load_script("rea-reverse-engineering", "rea_toolkit_engine.py")
    runner = CliRunner()

    list_res = runner.invoke(rea_mod.cli, ["list"])
    assert list_res.exit_code == 0, list_res.output
    assert "wasm" in json.loads(list_res.output)

    prov_res = runner.invoke(rea_mod.cli, ["providers"])
    assert prov_res.exit_code == 0, prov_res.output
    assert isinstance(json.loads(prov_res.output), dict)

    # WASM detect, inspect --sanitize-paths, signatures
    wasm_path = FIXTURES_DIR / "sample_minimal.wasm"
    det_res = runner.invoke(rea_mod.cli, ["detect", str(wasm_path), "--sanitize-paths"])
    assert det_res.exit_code == 0, det_res.output
    det_json = json.loads(det_res.output)
    assert det_json["detected_kind"] == "wasm"
    assert ":" not in det_json["path"]
    assert "Brain Harness" not in det_json["path"]

    insp_out = tmp_path / "wasm_inspect.json"
    insp_res = runner.invoke(
        rea_mod.cli,
        ["inspect", str(wasm_path), "--sanitize-paths", "--output", str(insp_out)],
    )
    assert insp_res.exit_code == 0, insp_res.output
    insp_json = json.loads(insp_out.read_text(encoding="utf-8"))
    assert insp_json["artifact"]["detected_kind"] == "wasm"
    assert insp_json["facets"]["wasm_exports"]["availability"]["available"] is True
    assert ":" not in insp_json["artifact"]["path"]
    assert "Brain Harness" not in insp_json["artifact"]["path"]

    sig_res = runner.invoke(rea_mod.cli, ["signatures", str(wasm_path)])
    assert sig_res.exit_code == 0, sig_res.output
    sigs = json.loads(sig_res.output)
    assert any(s["name"] == "add" for s in sigs)

    # HAR inspect
    har_res = runner.invoke(rea_mod.cli, ["inspect", str(FIXTURES_DIR / "sample_capture.har"), "--sanitize-paths"])
    assert har_res.exit_code == 0, har_res.output
    har_json = json.loads(har_res.output)
    assert har_json["artifact"]["detected_kind"] == "har"
    assert har_json["facets"]["har_entries"]["availability"]["available"] is True

    # Fresh CPython .pyc inspect
    py_src = tmp_path / "demo_target.py"
    py_src.write_text("import json\ndef compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    pyc_file = tmp_path / "demo_target.pyc"
    py_compile.compile(str(py_src), cfile=str(pyc_file), doraise=True)
    pyc_res = runner.invoke(rea_mod.cli, ["inspect", str(pyc_file), "--sanitize-paths"])
    assert pyc_res.exit_code == 0, pyc_res.output
    pyc_json = json.loads(pyc_res.output)
    assert pyc_json["artifact"]["detected_kind"] == "cpython_pyc"
    assert pyc_json["facets"]["pyc_code"]["availability"]["available"] is True

    # Passive PE native vs managed CLR Data Directory #14 disambiguation
    pe_native = tmp_path / "native.exe"
    pe_native.write_bytes(_build_synthetic_pe32(0, 0))
    pe_managed = tmp_path / "managed.dll"
    pe_managed.write_bytes(_build_synthetic_pe32(0x2000, 0x48))

    nat_det = runner.invoke(rea_mod.cli, ["detect", str(pe_native), "--sanitize-paths"])
    assert nat_det.exit_code == 0, nat_det.output
    assert json.loads(nat_det.output)["detected_kind"] == "pe_native"

    man_det = runner.invoke(rea_mod.cli, ["detect", str(pe_managed), "--sanitize-paths"])
    assert man_det.exit_code == 0, man_det.output
    assert json.loads(man_det.output)["detected_kind"] == "pe_managed"


def test_rol_engine_full_fsm_facet_extraction_guards_and_brief(tmp_path: Path) -> None:
    rol_mod = _load_script("reconstruction-obligation-ledger", "rol_engine.py")
    runner = CliRunner()
    ledger = tmp_path / "rol_ledger.json"

    rea_artifact = STAGES_DIR / "01_research" / "output" / "rea_inspect.json"
    ing1 = runner.invoke(
        rol_mod.cli,
        ["ingest", str(rea_artifact), "--provider", "rea", "--format", "wasm", "--timestamp", "2026-12-01T00:00:00Z", "--ledger", str(ledger)],
    )
    assert ing1.exit_code == 0, ing1.output
    ev_id = ing1.output.strip()
    assert ev_id.startswith("ev:")

    # Deterministic re-ingestion produces identical ev:<sha256> and auto-populates facet_availability
    ing2 = runner.invoke(
        rol_mod.cli,
        ["ingest", str(rea_artifact), "--provider", "rea", "--format", "wasm", "--timestamp", "2026-12-01T00:00:00Z", "--ledger", str(ledger)],
    )
    assert ing2.exit_code == 0, ing2.output
    assert ing2.output.strip() == ev_id

    cert_data = json.loads(ledger.read_text(encoding="utf-8"))
    facets = cert_data["evidence"][ev_id]["facet_availability"]
    assert facets["wasm_sections"]["available"] is True
    assert facets["wasm_exports"]["available"] is True

    # Collision-safe auto-ID generation
    add1 = runner.invoke(rol_mod.cli, ["obligation", "add", "First runtime surface", "--layer", "runtime", "--ledger", str(ledger)])
    assert add1.exit_code == 0, add1.output
    assert "ob_runtime_0001" in add1.output

    add2 = runner.invoke(rol_mod.cli, ["obligation", "add", "Second runtime surface", "--layer", "runtime", "--ledger", str(ledger)])
    assert add2.exit_code == 0, add2.output
    assert "ob_runtime_0002" in add2.output

    # Negative guards
    bad_jump = runner.invoke(
        rol_mod.cli,
        ["obligation", "transition", "ob_runtime_0001", "--to", "implemented", "--owner-path", str(FIXTURES_DIR / "reconstructed_add.py"), "--ledger", str(ledger)],
    )
    assert bad_jump.exit_code != 0

    bad_char = runner.invoke(
        rol_mod.cli,
        ["obligation", "transition", "ob_runtime_0001", "--to", "characterized", "--ledger", str(ledger)],
    )
    assert bad_char.exit_code != 0

    strict_open = runner.invoke(rol_mod.cli, ["verify", str(ledger), "--strict", "--json-output"])
    assert strict_open.exit_code != 0

    # Valid closure of both obligations
    for oid in ("ob_runtime_0001", "ob_runtime_0002"):
        r1 = runner.invoke(rol_mod.cli, ["obligation", "transition", oid, "--to", "characterized", "--evidence", ev_id, "--ledger", str(ledger)])
        assert r1.exit_code == 0, r1.output

        # Must fail implemented without owner-path
        r_no_own = runner.invoke(rol_mod.cli, ["obligation", "transition", oid, "--to", "implemented", "--ledger", str(ledger)])
        assert r_no_own.exit_code != 0

        r2 = runner.invoke(
            rol_mod.cli,
            ["obligation", "transition", oid, "--to", "implemented", "--owner-path", str(FIXTURES_DIR / "reconstructed_add.py"), "--ledger", str(ledger)],
        )
        assert r2.exit_code == 0, r2.output
        r3 = runner.invoke(rol_mod.cli, ["obligation", "transition", oid, "--to", "verified", "--ledger", str(ledger)])
        assert r3.exit_code == 0, r3.output

    # Auto owner_sha256 populated
    closed_cert = json.loads(ledger.read_text(encoding="utf-8"))
    assert closed_cert["obligations"][0]["owner_sha256"]

    stat_res = runner.invoke(rol_mod.cli, ["status", str(ledger), "--json-output"])
    assert stat_res.exit_code == 0, stat_res.output
    stat_json = json.loads(stat_res.output)
    assert stat_json["is_closed"] is True
    assert stat_json["by_disposition"]["verified"] == 2

    ver_res = runner.invoke(rol_mod.cli, ["verify", str(ledger), "--strict", "--json-output"])
    assert ver_res.exit_code == 0, ver_res.output
    assert json.loads(ver_res.output)["is_closed"] is True

    # Brief HTML generation
    brief_path = tmp_path / "rol_brief.html"
    brief_res = runner.invoke(rol_mod.cli, ["brief", str(ledger), "--output", str(brief_path)])
    assert brief_res.exit_code == 0, brief_res.output
    html_text = brief_path.read_text(encoding="utf-8")
    assert "Obligation Disposition Breakdown" in html_text
    assert "10-Layer Distribution Matrix" in html_text
    assert "ob_runtime_0001" in html_text

    # Dangling evidence ID detection
    tampered_ledger = tmp_path / "tampered_rol.json"
    closed_cert["obligations"][0]["evidence_ids"].append("ev:0000000000000000000000000000000000000000000000000000000000000000")
    tampered_ledger.write_text(json.dumps(closed_cert), encoding="utf-8")
    dangling_res = runner.invoke(rol_mod.cli, ["verify", str(tampered_ledger), "--strict", "--json-output"])
    assert dangling_res.exit_code != 0


def test_differential_facet_verifier_3valued_absence_and_tamper_detection(tmp_path: Path) -> None:
    facet_mod = _load_script("differential-facet-verifier", "facet_engine.py")
    runner = CliRunner()

    left = FIXTURES_DIR / "dossier_ghidra.json"
    right = FIXTURES_DIR / "dossier_rizin.json"
    rep_out = tmp_path / "diff_rep.json"

    for flag in ("--providers-differ", "--provider-differ"):
        cmp_res = runner.invoke(
            facet_mod.cli,
            ["compare", str(left), str(right), flag, "--format", "json", "--output", str(rep_out)],
        )
        assert cmp_res.exit_code == 0, cmp_res.output

    rep = json.loads(rep_out.read_text(encoding="utf-8"))
    assert rep["overall_status"] == "unknown"
    assert any("providersDiffer" in lim for lim in rep["limitations"])
    by_dim = {d["dimension"]: d for d in rep["dimensions"]}
    assert by_dim["identity"]["status"] == "unchanged"
    assert by_dim["calls"]["status"] == "unchanged"
    assert by_dim["assembly"]["status"] == "changed"
    assert by_dim["pseudocode"]["status"] == "unknown"
    assert by_dim["pseudocode"]["left_count"] is None
    assert by_dim["pseudocode"]["left_digest"] is None
    assert by_dim["cfg"]["status"] == "unknown"

    # Compare two REA inspect envelopes directly
    rea_env = STAGES_DIR / "01_research" / "output" / "rea_inspect.json"
    rea_cmp = runner.invoke(facet_mod.cli, ["compare", str(rea_env), str(rea_env), "--format", "json"])
    assert rea_cmp.exit_code == 0, rea_cmp.output
    assert json.loads(rea_cmp.output)["overall_status"] == "unchanged"

    # Absence claimability truth table
    cov_ok = STAGES_DIR / "02_draft" / "output" / "cov_complete.json"
    cov_trunc = STAGES_DIR / "02_draft" / "output" / "cov_truncated.json"
    assert json.loads(runner.invoke(facet_mod.cli, ["claim-absence", str(cov_ok), "--strict"]).output)["absence_claimable"] is True
    assert runner.invoke(facet_mod.cli, ["claim-absence", str(cov_trunc), "--strict"]).exit_code != 0

    cov_omit = tmp_path / "cov_omit.json"
    cov_omit.write_text(json.dumps({"scope": "dossier", "status": "complete", "truncated": False, "omitted_count": 1}), encoding="utf-8")
    assert runner.invoke(facet_mod.cli, ["claim-absence", str(cov_omit), "--strict"]).exit_code != 0

    cov_partial = tmp_path / "cov_partial.json"
    cov_partial.write_text(json.dumps({"scope": "dossier", "status": "partial", "truncated": False, "omitted_count": 0}), encoding="utf-8")
    assert runner.invoke(facet_mod.cli, ["claim-absence", str(cov_partial), "--strict"]).exit_code != 0

    # Verify passes on authentic report, fails on tampered digest or violated invariants
    assert runner.invoke(facet_mod.cli, ["verify", str(rep_out), "--json-output"]).exit_code == 0
    assert runner.invoke(facet_mod.cli, ["verify", str(rep_out), "--strict"]).exit_code != 0

    tampered_digest = tmp_path / "tampered_digest.json"
    bad_rep_1 = json.loads(rep_out.read_text(encoding="utf-8"))
    bad_rep_1["summary_digest"] = "0" * 64
    tampered_digest.write_text(json.dumps(bad_rep_1), encoding="utf-8")
    assert runner.invoke(facet_mod.cli, ["verify", str(tampered_digest)]).exit_code != 0

    tampered_unknown = tmp_path / "tampered_unknown.json"
    bad_rep_2 = json.loads(rep_out.read_text(encoding="utf-8"))
    for d in bad_rep_2["dimensions"]:
        if d["status"] == "unknown":
            d["left_count"] = 0
            break
    tampered_unknown.write_text(json.dumps(bad_rep_2), encoding="utf-8")
    assert runner.invoke(facet_mod.cli, ["verify", str(tampered_unknown)]).exit_code != 0

    tampered_overall = tmp_path / "tampered_overall.json"
    bad_rep_3 = json.loads(rep_out.read_text(encoding="utf-8"))
    bad_rep_3["overall_status"] = "unchanged"
    tampered_overall.write_text(json.dumps(bad_rep_3), encoding="utf-8")
    assert runner.invoke(facet_mod.cli, ["verify", str(tampered_overall)]).exit_code != 0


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
    rol_mod = _load_script("reconstruction-obligation-ledger", "rol_engine.py")
    facet_mod = _load_script("differential-facet-verifier", "facet_engine.py")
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
    assert runner.invoke(rol_mod.cli, ["verify", str(rol_path), "--check-owners", "--root", str(HARNESS_ROOT), "--strict"]).exit_code == 0

    for rep_name in ("differential_report.json", "release_diff.json"):
        diff_path = STAGES_DIR / "02_draft" / "output" / rep_name
        assert runner.invoke(facet_mod.cli, ["verify", str(diff_path)]).exit_code == 0

    isnad_path = STAGES_DIR / "03_delivery" / "output" / "isnad_proof.json"
    assert runner.invoke(isnad_mod.cli, ["verify", str(isnad_path), "--root", str(HARNESS_ROOT), "--strict"]).exit_code == 0
