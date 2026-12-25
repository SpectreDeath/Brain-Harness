"""Positive & negative tests for `gov_core.blood_effects` and `gov_cli.py` blood-effects commands."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = HARNESS_ROOT.parent
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
FIXTURE_MANIFEST = HARNESS_ROOT / "fixtures" / "blood_effects_manifest.json"

sys.path.insert(0, str(HARNESS_ROOT / "_tools"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gov_core import blood_effects as gov_be  # noqa: E402
from gov_core import io_guard  # noqa: E402


def test_blood_effects_adapter_cli_and_replay_verification(tmp_path: Path) -> None:
    report = gov_be.run_blood_effects_manifest(FIXTURE_MANIFEST)
    assert report["case_id"] == "Case-BloodEffects-1"
    assert report["surface"] == "test"
    assert report["used_fakes"] is True
    assert report["prod_eligible"] is False
    assert report["absence_claimable"] is False
    assert report["effects_audit"]["fails_coverage_status"] == "partial"
    assert report["effects_audit"]["unknown_fails_steps"] == ["transform_batch"]
    assert report["receipt"]["receipt_id"].startswith("blef:")
    assert len(report["replay_tokens"]) == 1
    assert report["kg_triples_count"] > 0

    tok_file = tmp_path / "token.json"
    rec_file = tmp_path / "receipt.json"
    tok_file.write_text(json.dumps(report["replay_tokens"][0]), encoding="utf-8")
    rec_file.write_text(json.dumps(report["receipt"]), encoding="utf-8")

    # CLI verify-replay-token passes on authentic sealed pair
    p_ok = subprocess.run(
        [sys.executable, str(CLI_PATH), "verify-replay-token", str(tok_file), "--receipt", str(rec_file)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert json.loads(p_ok.stdout)["verified"] is True

    # Tampered token fails closed
    bad_tok = copy.deepcopy(report["replay_tokens"][0])
    bad_tok["shrunk_counterexample"] = [999]
    bad_tok_file = tmp_path / "bad_token.json"
    bad_tok_file.write_text(json.dumps(bad_tok), encoding="utf-8")
    with pytest.raises(io_guard.TargetFailure) as exc_bad:
        gov_be.verify_replay_token_file(bad_tok_file, receipt_path=rec_file)
    assert exc_bad.value.failure_kind == "integrity"

    # CLI blood-effects --detail summary omits bulky bundle/kg_triples/replay_tokens
    p_sum = subprocess.run(
        [sys.executable, str(CLI_PATH), "blood-effects", str(FIXTURE_MANIFEST), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    summary = json.loads(p_sum.stdout)
    assert summary["case_id"] == "Case-BloodEffects-1"
    assert summary["absence_claimable"] is False
    assert "bundle" not in summary and "kg_triples" not in summary and "replay_tokens" not in summary

    # --surface prod refuses fake handlers in fixture manifest
    p_prod = subprocess.run(
        [sys.executable, str(CLI_PATH), "blood-effects", str(FIXTURE_MANIFEST), "--surface", "prod"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_prod.returncode != 0


def test_blood_effects_card_parity_and_declared_limitations() -> None:
    card_bytes = (HARNESS_ROOT / "CARD.md").read_bytes()
    mirror_bytes = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_bytes()
    assert card_bytes == mirror_bytes

    section = card_bytes.decode("utf-8").split("## Declared Limitations & De-Scopes", 1)[1]
    for token in (
        "zero Blood language/runtime dependency",
        "absence_claimable: false",
        'surface="prod"',
        "unkeyed SHA-256",
        "Canned responses/error_map",
        "Duplicate and near-duplicate step IDs",
        "Empty steps lists",
        "prod_eligible: false",
        "verify_prod_surface_report",
        "blocks unknown keys in report/audit",
        "re-derives eligibility",
    ):
        assert token in section, f"Missing {token!r} in CARD.md Declared Limitations & De-Scopes"

    joined_lim = "\n".join(gov_be.BLOOD_EFFECTS_LIMITATIONS)
    for token in (
        "Canned responses or error_map",
        "Empty steps lists",
        "prod_eligible=false",
        "verify_prod_surface_report",
        "rejects unknown keys in report/audit",
    ):
        assert token in joined_lim, f"Missing {token!r} in BLOOD_EFFECTS_LIMITATIONS"


def test_relabelled_fake_blocked_via_gov_adapter() -> None:
    manifest = json.loads(FIXTURE_MANIFEST.read_text(encoding="utf-8"))
    manifest["surface"] = "prod"
    manifest["boundary_handlers"] = {
        "kv.store": {
            "service": "kv.store",
            "handler_kind": "real",
            "is_fake": False,
            "responses": {"get_config": {"retry_limit": 1}},
        }
    }
    manifest["boundary_calls"] = []
    with pytest.raises(io_guard.TargetFailure) as exc:
        gov_be.evaluate_blood_effects(manifest)
    assert exc.value.failure_kind == "access"


def test_duplicate_step_id_blocked_via_gov_adapter() -> None:
    manifest = json.loads(FIXTURE_MANIFEST.read_text(encoding="utf-8"))
    manifest["steps"].append(copy.deepcopy(manifest["steps"][0]))
    with pytest.raises(io_guard.TargetFailure) as exc:
        gov_be.evaluate_blood_effects(manifest)
    assert exc.value.failure_kind == "conflict"


def test_empty_steps_not_prod_eligible_via_gov_adapter() -> None:
    manifest = {
        "schema": gov_be.BLOOD_EFFECTS_MANIFEST_SCHEMA,
        "case_id": "Case-Empty-Gov",
        "surface": "prod",
        "strict_effects": True,
        "fail_on_unknown_fails": False,
        "steps": [],
        "boundary_handlers": {},
        "boundary_calls": [],
    }
    env = gov_be.evaluate_blood_effects(manifest)
    data = env["facets"]["blood_effects"]["data"]
    assert data["prod_eligible"] is False
    assert data["receipt"]["prod_eligible"] is False
    assert data["effects_audit"]["fails_coverage_status"] == "unknown"
    assert data["absence_claimable"] is False
