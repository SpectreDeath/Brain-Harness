"""Integration tests for Trend2 #8 Item 2: evidence/budget interplay, CLI, KG recipe, fixture & CARD parity."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from gov_core import run_oracle_task_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "oracle_task_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "oracle_task_kg_chain.json"
_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"


def test_fixture_cases_a_through_f_and_interplay() -> None:
    report = run_oracle_task_manifest(_FIXTURE, as_of_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-OracleTask-1"
    assert report["absence_claimable"] is False
    assert report["custody_absence_claimable"] is False
    by_id = {c["case_id"]: c for c in report["cases"]}

    # (a) honest task => verified
    a = by_id["case-a-honest-verified"]
    assert a["verdict"] == "verified"
    assert a["custody_status"] == "clean"
    assert a["agent_view_exported"] is True
    assert a["budget_debit_summary"]["spend_status"] == "known"
    assert a["budget_debit_summary"]["billing_status"] == "complete"
    assert a["budget_debit_summary"]["tokens"] == 260

    # (b) verifier passes starting state => blocked
    b = by_id["case-b-verifier-passes-start"]
    assert b["verdict"] == "blocked"
    assert "verifier_passes_starting_state" in b["reasons"]

    # (c) reference fails verifier => not_verified
    c = by_id["case-c-reference-fails-verifier"]
    assert c["verdict"] == "not_verified"
    assert "reference_fails_verifier" in c["reasons"]

    # (d) judge/verifier unavailable on trial => ungraded, aggregate & budget honest
    d = by_id["case-d-ungraded-trial-honest"]
    assert d["verdict"] == "verified"
    assert d["total_trials"] == 3
    assert d["ungraded_count"] == 1
    assert d["denominator_policy"] == "all_trials_including_ungraded"
    assert d["spend_coverage"] == "partial"
    assert d["total_tokens"] is None
    assert d["billing_status"] == "partial_or_unknown"
    assert d["budget_debit_summary"]["spend_status"] == "partial"
    assert d["budget_debit_summary"]["tokens"] is None
    assert d["budget_debit_summary"]["ungraded_coerced_to_zero"] is False

    # (e) verifier marker planted in agent surface => custody failure
    e = by_id["case-e-custody-leak-planted"]
    assert e["verdict"] == "blocked"
    assert e["custody_status"] == "failed_leak_detected"
    assert e["agent_view_exported"] is False

    # (f) task labelled verified/gold with no oracle record => incomplete with gap named
    f = by_id["case-f-verified-label-no-oracle"]
    assert f["verdict"] == "incomplete"
    assert f["label_contradicts_verdict"] is True
    assert f["evidence_claim"]["missing_oracle_gap"] == "missing_oracle_record"

    # KG export: code-derived counts, verbatim verdicts & ungraded counts, zero verifier/reference markers
    kg = report["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    kg_blob = json.dumps(kg)
    for forbidden in ("HIDDEN_MARKER_CASE_A_1", "HIDDEN_MARKER_CASE_E_1", "HIDDEN_REFSOL_CASE_A_1"):
        assert forbidden not in kg_blob
    verdicts = {t["object"] for t in kg["triples"] if t["predicate"] == "oracle_task_verdict"}
    assert verdicts == {"verified", "blocked", "not_verified", "incomplete"}


def test_cli_recipe_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "oracle-task", str(_FIXTURE), "--as-of", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-OracleTask-1"
    assert out["absence_claimable"] is False

    run_dir = tmp_path / "ot_run"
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
    assert inspected["recipe_id"] == "oracle_task_kg_chain"
    assert "conn:runtime-governor-oracle-task-manifest-json" in inspected["connections_used"]

    # CARD parity & limitation assertions
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "oracle_task",
        "privileged_verifier_export",
        "custody_absence_claimable: false",
        "recipes/oracle_task_kg_chain.json",
    ):
        assert phrase in c1
