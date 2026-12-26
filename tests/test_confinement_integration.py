"""Integration tests for Trend2 #6 Item 2: gov_core seam, probe verification, workspace & blood-effects interplay, CLI & KG recipe."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from _compose import confinement as cf  # noqa: E402
from gov_core import (  # noqa: E402
    attach_confinement_to_workspace_receipt,
    inspect_gov_bundle,
    run_confinement_manifest,
)

_FIXTURE = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "confinement_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "confinement_kg_chain.json"
_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"


def test_fixture_cases_a_b_c_d_e_and_platform_matrix() -> None:
    for plat, expected_os in (("windows", "profile_only"), ("linux", "profile_only"), ("darwin", "profile_only"), ("other", "unknown")):
        report = run_confinement_manifest(_FIXTURE, platform_key=plat)
        assert report["case_id"] == "Case-Confinement-1"
        assert report["absence_claimable"] is False
        inspect_gov_bundle(report["bundle"], verify=True)

        by_id = {c["case_id"]: c for c in report["cases"]}
        # (a) tight profile + honest backend => probes pass, OS status NEVER upgraded to confined
        a = by_id["case-a-tight-honest"]
        assert a["probe_verdict"] == "passed_within_declared_scope"
        assert a["os_enforcement_status"] == expected_os
        assert a["overall_verdict"] == expected_os
        assert a["blood_effects_check"]["consistent"] is True

        # (b) leaky fixture backend => failed
        b = by_id["case-b-leaky-backend"]
        assert b["probe_verdict"] == "failed"
        assert b["overall_verdict"] == "failed"
        assert b["must_fail_breach_count"] == 2

        # (c) empty allowlists => deny_all, blood-effects exceeding profile caught
        c = by_id["case-c-empty-allowlists"]
        assert c["posture_from_shape"] == "deny_all"
        assert c["probe_verdict"] == "passed_within_declared_scope"
        assert c["blood_effects_check"]["consistent"] is False
        assert len(c["blood_effects_check"]["violations"]) == 2

        # (d) invalid profile => hard error, no fallback
        d = by_id["case-d-invalid-profile"]
        assert d["status"] == "refused_invalid_profile"
        assert d["error_code"] == "unknown_key"
        assert d["fallback_used"] is False

        # (e) profile labelled read_only granting write => shape overrides label
        e = by_id["case-e-readonly-label-grants-write"]
        assert "fs_write" in e["effective_capabilities"]
        assert e["label_contradicts_shape"] is True

        # KG export preserves verbatim status and derives counts from code
        kg = report["kg_triples"]
        assert kg["triple_count"] == len(kg["triples"])
        assert report["kg_triples_count"] == kg["triple_count"]
        objs = {t["object"] for t in kg["triples"] if t["predicate"] == "confinement_os_enforcement_status"}
        assert objs == {expected_os}
        assert "confined" not in objs


def test_workspace_receipt_attachment_never_upgrades_sandbox_claim(tmp_path: Path) -> None:
    prof = cf.build_confinement_profile({"profile_id": "prof-ws-1", "fs_read_roots": [str(tmp_path)]})
    verdict = cf.evaluate_confinement_profile(prof)
    probes = cf.run_confinement_probes(
        prof,
        [{"probe_id": "p1", "operation": "fs_read", "target": str(tmp_path / "ok.txt"), "expect": "allow"}],
    )
    ws_rec = {"receipt_seal": "wsrec:" + "0" * 64, "action": "create"}
    attached = attach_confinement_to_workspace_receipt(ws_rec, verdict, probes)
    att = attached["confinement_attachment"]
    assert att["workspace_is_not_sandbox"] is True
    assert att["absence_claimable"] is False
    assert att["os_enforcement_status"] in ("profile_only", "unknown")


def test_cli_recipe_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "confinement", str(_FIXTURE), "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-Confinement-1"
    assert out["absence_claimable"] is False

    run_dir = tmp_path / "cf_run"
    receipt_path = run_dir / "receipt.json"
    subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "run",
            str(_RECIPE),
            "--run-dir",
            str(run_dir),
            "-o",
            str(receipt_path),
            "--detail",
            "summary",
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    inspect_proc = subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "inspect-receipt",
            str(receipt_path),
            "--run-dir",
            str(run_dir),
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    inspected = json.loads(inspect_proc.stdout)
    assert inspected["verified"] is True
    assert inspected["recipe_id"] == "confinement_kg_chain"
    assert "conn:runtime-governor-confinement-manifest-json" in inspected["connections_used"]

    # CARD parity & de-scope assertions
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in ("profile_only", "workspace_is_not_sandbox", "SMB/UNC/WSL", "recipes/confinement_kg_chain.json"):
        assert phrase in c1

    # Sanity check: invalid backend return (None) grades ungraded, never denial
    prof = cf.build_confinement_profile({"profile_id": "prof-null-probe"})
    rep = cf.run_confinement_probes(
        prof,
        [{"probe_id": "pn", "operation": "fs_read", "target": "/a", "expect": "deny"}],
        backend=lambda _p, _q: None,
    )
    assert rep["ungraded_count"] == 1
    assert rep["overall_verdict"] == "unknown"
    with pytest.raises(cf.ConfinementFailure):
        cf.build_confinement_profile({"profile_id": "p", "fs_read_roots": ["relative/path"]})
