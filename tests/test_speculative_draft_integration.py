"""Integration tests for Strata #2 Item 2: triple-surface wiring, strict wrapper, CLI, KG recipe, fixture & CARD parity."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_GOV_TOOLS = _REPO_ROOT / "harness-runtime-governor" / "_tools"
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_GOV_TOOLS) not in sys.path:
    sys.path.insert(0, str(_GOV_TOOLS))

from _compose import speculative_draft as sd  # noqa: E402
from gov_core import evaluate_speculative_draft_manifest, run_speculative_draft_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-runtime-governor" / "fixtures" / "speculative_draft_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "speculative_draft_kg_chain.json"
_CLI = _REPO_ROOT / "harness-runtime-governor" / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"


def test_fixture_cases_triple_surface_wiring_and_kg_export() -> None:
    report = run_speculative_draft_manifest(_FIXTURE, as_of_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-SpecDraft-1"
    assert report["absence_claimable"] is False
    assert set(report["wired_surfaces"]) == {
        "step_budget_governor",
        "budget_ledger",
        "capability_scorecard",
    }
    assert set(report["de_scoped_surfaces"]) == {
        "live_model_gateway_drafter",
        "live_mtp_head",
        "live_tool_execution_sandbox",
        "auto_prompt_lookup_daemon",
    }

    by_id = {c["case_id"]: c for c in report["cases"]}

    # (a) high-acceptance class drafts + verifies + commits with positive measured savings
    a = by_id["case-a-high-acceptance-drafts-verifies"]
    assert a["verdict"] == "verified"
    assert a["total_draft_steps"] == 10
    assert a["total_committed_steps"] == 10
    assert a["class_acceptance"]["class-high-acc"]["drafting_enabled"] is True
    assert a["savings_claimable"] is True
    assert len(a["step_budget_steps"]) == 10
    assert a["budget_ledger_debits"][0]["spend_status"] == "known"
    assert a["budget_ledger_debits"][0]["tokens"] == 100
    assert a["scorecard_projection"]["scorecards"]["class-high-acc"]["promotion_eligible"] is True

    # (b) low-acceptance class drafting disabled
    b = by_id["case-b-low-acceptance-disabled"]
    assert b["verdict"] == "rejected"
    assert b["class_acceptance"]["class-low-acc"]["drafting_enabled"] is False
    assert b["total_committed_steps"] == 0
    assert b["scorecard_projection"]["scorecards"]["class-low-acc"]["promotion_eligible"] is False

    # (c) rejected draft labelled "verified" NOT executed/committed (shape over label)
    c = by_id["case-c-rejected-draft-not-executed"]
    assert c["verdict"] == "rejected"
    assert c["total_committed_steps"] == 0
    assert c["batches"][0]["partial_commit_blocked"] is True
    assert c["label_contradicts_shape"] is True

    # (d) steering at verify boundary halts batch commit
    d = by_id["case-d-steering-at-verify-boundary"]
    assert d["verdict"] == "halted"
    assert d["total_committed_steps"] == 0
    assert d["batches"][0]["steering_applied"] is True
    assert d["batches"][0]["steering_kinds"] == ["halt"]

    # (e) cost unknown blocks savings claim & budget_ledger debit stays partial/unknown (never 0)
    e = by_id["case-e-cost-unknown-blocks-savings"]
    assert e["verdict"] == "verified"
    assert e["cost_status"] == "unknown"
    assert e["savings_claimable"] is False
    assert e["batches"][0]["savings_status"] == "blocked_unknown_cost"
    assert e["budget_ledger_debits"][0]["spend_status"] == "partial"
    assert e["scorecard_projection"]["scorecards"]["class-cost-unk"]["promotion_eligible"] is False

    # (f) prompt-lookup gated on measured repetition + sha256 citation
    f = by_id["case-f-prompt-lookup-gated"]
    assert f["verdict"] == "verified"
    assert f["class_acceptance"]["class-lookup"]["prompt_lookup_allowed"] is True
    assert f["batches"][0]["source_citation_count"] == 1

    # KG export: code-derived counts, source_rederived, verbatim verdicts & absence_claimable=false
    kg = report["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    assert kg["absence_claimable"] is False
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "draft_verify_export_verification"} == {
        "source_rederived"
    }
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "draft_verify_verdict"} == {
        "verified",
        "rejected",
        "halted",
    }
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "draft_verify_absence_claimable"} == {"false"}
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "draft_class_drafting_enabled"} == {
        "true",
        "false",
    }


def test_wrapper_manifest_strictness_and_policy_floors() -> None:
    base = json.loads(_FIXTURE.read_text(encoding="utf-8"))

    # Duplicate case_id rejected
    dup = copy.deepcopy(base)
    dup["cases"].append(copy.deepcopy(dup["cases"][0]))
    with pytest.raises(sd.SpeculativeDraftFailure, match="duplicate_case_id"):
        evaluate_speculative_draft_manifest(dup, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown manifest key rejected
    uk_m = copy.deepcopy(base)
    uk_m["skip_verify"] = True
    with pytest.raises(sd.SpeculativeDraftFailure, match="unknown_key"):
        evaluate_speculative_draft_manifest(uk_m, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown case keys rejected
    for bad_key in ("skip_verify", "trust_draft", "auto_accept", "mystery_flag"):
        uk_c = copy.deepcopy(base)
        uk_c["cases"][0][bad_key] = True
        with pytest.raises(sd.SpeculativeDraftFailure, match="unknown_key"):
            evaluate_speculative_draft_manifest(uk_c, as_of_utc="2026-12-26T12:00:00Z")

    # Wrong types rejected (not coerced via str())
    bad_cid = copy.deepcopy(base)
    bad_cid["case_id"] = 999
    with pytest.raises(sd.SpeculativeDraftFailure, match="type_error"):
        evaluate_speculative_draft_manifest(bad_cid, as_of_utc="2026-12-26T12:00:00Z")

    bad_inner = copy.deepcopy(base)
    bad_inner["cases"][0]["case_id"] = False
    with pytest.raises(sd.SpeculativeDraftFailure, match="type_error"):
        evaluate_speculative_draft_manifest(bad_inner, as_of_utc="2026-12-26T12:00:00Z")


def test_cli_recipe_counts_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "speculative-draft", str(_FIXTURE), "--as-of", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-SpecDraft-1"
    assert out["absence_claimable"] is False

    # Validate & run KG recipe
    subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(_RECIPE)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    run_dir = tmp_path / "sd_run"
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
    insp = json.loads(
        subprocess.run(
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
        ).stdout
    )
    assert insp["verified"] is True
    assert insp["recipe_id"] == "speculative_draft_kg_chain"
    assert "conn:runtime-governor-speculative-draft-manifest-json" in insp["connections_used"]

    # CARD parity & wired/de-scoped limitation assertions
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "speculative-draft",
        "step_budget_governor",
        "budget_ledger",
        "capability_scorecard",
        "live_model_gateway_drafter",
        "live_mtp_head",
        "live_tool_execution_sandbox",
        "auto_prompt_lookup_daemon",
        "absence_claimable: false",
        "recipes/speculative_draft_kg_chain.json",
        "source_rederived",
    ):
        assert phrase in c1

    # Derived counts synced with repo reality
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    rec_count = len(list((_REPO_ROOT / "recipes").glob("*.json")))
    agents_txt = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    arch_txt = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{conns['connection_count']}` entries" in agents_txt
    assert f"`{conns['connection_count']}` `connections.json` bindings" in arch_txt
    assert f"`{rec_count}` multi-harness recipes" in arch_txt
