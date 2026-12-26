"""Integration tests for Trend2 #5 Item 2: mem_core seam, promotion gate, Patchbay handoff, fixture & KG recipe."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MEM_TOOLS = _REPO_ROOT / "harness-memory-graph" / "_tools"
if str(_MEM_TOOLS) not in sys.path:
    sys.path.insert(0, str(_MEM_TOOLS))

from _compose import session_recall as sr  # noqa: E402
from mem_core import (  # noqa: E402
    create_promotion_proposal,
    evaluate_promotion_gate,
    evaluate_session_recall_manifest,
    inspect_mem_bundle,
    run_session_recall_manifest,
)

_FIXTURE = _REPO_ROOT / "harness-memory-graph" / "fixtures" / "session_recall_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "session_recall_kg_chain.json"
_CLI = _REPO_ROOT / "harness-memory-graph" / ".agents" / "skills" / "ebbinghaus-memory-governor" / "scripts" / "mem_cli.py"


def test_fixture_end_to_end_cases_a_b_c_d() -> None:
    report = run_session_recall_manifest(_FIXTURE)
    assert report["schema"] == "mem_core.session_recall_pipeline_report/1"
    assert report["case_id"] == "CASE-A-SESSION-RECALL"
    assert report["summarized_at_ingest"] is False
    assert report["text_included_in_kg"] is False
    assert report["absence_claimable"] is False
    assert report["held_absence_claimable"] is False
    assert report["session_count"] == 2
    assert report["turn_count"] == 5

    # Bundle verifies cleanly.
    inspect_mem_bundle(report["bundle"], verify=True)

    # (a) Multi-executor verbatim recall & (b) planted secret held back whole
    qa = report["query_summaries"]["q_case_a_dissent"]
    assert qa["recall_status"] == "hits"
    assert qa["sessions_drawn_from"] == ["Case-A-S1", "Case-A-S2"]
    assert qa["internal_secret_flagged_count"] == 1
    assert qa["export_verdict"] == "partial_held"
    assert qa["held_count"] == 1
    assert qa["exported_count"] == qa["hit_count"] - 1
    assert qa["redacted_and_shipped"] is False
    assert qa["held_absence_claimable"] is False
    assert qa["absence_claimable"] is False
    assert qa["ranking_is_relevance_proof"] is False

    # (c) no_hits honesty
    qn = report["query_summaries"]["q_no_hits"]
    assert qn["recall_status"] == "no_hits"
    assert qn["hit_count"] == 0
    assert qn["absence_claimable"] is False

    # (d) post-index edit => STALE detected, old receipt still verifiable, refresh changes digest
    fc = report["freshness_check"]
    assert fc is not None
    assert fc["freshness_after_edit"] == "STALE"
    assert fc["stale_detected"] is True
    assert fc["old_receipt_still_verifiable"] is True
    assert fc["digest_changed"] is True
    assert fc["old_index_digest"] != fc["new_index_digest"]

    # KG export carries refs + digests ONLY — never passage text or secret token.
    kg = report["kg_triples"]
    assert kg["text_included"] is False
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    kg_blob = json.dumps(kg)
    assert "placeholder_synth_value_99" not in kg_blob
    assert "Dissenting observation" not in kg_blob


def test_promotion_evidence_requires_existing_grove_ab_gate() -> None:
    manifest = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    report = evaluate_session_recall_manifest(manifest)
    facet = report["bundle"]["envelopes"][0]["facets"]["session_recall"]["data"]
    promo_ev = facet["promotion_evidence"]
    assert promo_ev is not None
    assert promo_ev["auto_promoted"] is False
    assert promo_ev["requires_grove_ab_gate"] is True
    assert promo_ev["held_count"] == 1
    assert "placeholder_synth_value_99" not in json.dumps(promo_ev)

    # Pass recalled evidence candidate through existing mem_core.promotion + grove A/B CI gate.
    prior_asset = {
        "asset_id": "skill-case-a-review",
        "revision_id": "skill-case-a-review@r1",
        "version": 1,
        "content": "# Review Skill\n- Follow baseline checklist.",
    }
    proposal = create_promotion_proposal(
        promo_ev["memory"],
        prior_asset=prior_asset,
        target_kind="skill",
        as_of_utc="2026-12-26T14:00:00Z",
    )
    prop_data = proposal["facets"]["memory_promotion_proposal"]["data"]
    assert prop_data["auto_adopted"] is False
    assert prop_data["status"] == "proposed"

    # Inconclusive / flat A/B does NOT promote.
    flat_gate = evaluate_promotion_gate(
        proposal,
        [{"example_id": f"ex-{i}", "baseline_score": 0.5, "candidate_score": 0.5} for i in range(6)],
    )
    assert flat_gate["facets"]["memory_promotion_gate"]["data"]["promoted"] is False

    # Clear positive unseen A/B CI lower bound promotes.
    win_gate = evaluate_promotion_gate(
        proposal,
        [{"example_id": f"ex-win-{i}", "baseline_score": 0.4, "candidate_score": 0.8 + (i % 2) * 0.05} for i in range(8)],
    )
    assert win_gate["facets"]["memory_promotion_gate"]["data"]["promoted"] is True


def test_patchbay_handoff_is_data_only_and_gated() -> None:
    report = run_session_recall_manifest(_FIXTURE)
    handoff = report["bundle"]["envelopes"][0]["facets"]["session_recall"]["data"]["patchbay_handoffs"]["q_case_a_dissent"]
    assert handoff["schema"] == sr.PATCHBAY_HANDOFF_SCHEMA
    assert handoff["data_only"] is True
    assert handoff["executable"] is False
    assert handoff["text_included"] is False
    assert handoff["held_count"] == 1
    assert "placeholder_synth_value_99" not in json.dumps(handoff)
    assert "Dissenting observation" not in json.dumps(handoff)
    assert all(n["inputs_hash"].startswith(sr.DIGEST_PREFIX_PASSAGE) for n in handoff["nodes"])


def test_cli_and_kg_recipe_execution(tmp_path: Path) -> None:
    # CLI summary invocation.
    proc = subprocess.run(
        [sys.executable, str(_CLI), "session-recall", str(_FIXTURE), "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "CASE-A-SESSION-RECALL"
    assert out["summarized_at_ingest"] is False
    assert out["absence_claimable"] is False

    # Recipe execution end-to-end via compose_cli.py + receipt verification.
    run_dir = tmp_path / "sr_run"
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
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["receipt_id"].startswith("compb:")

    # Inspect receipt passes integrity verification and binds the fixture connection.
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
    assert inspected["recipe_id"] == "session_recall_kg_chain"
    assert "conn:memory-graph-session-recall-manifest-json" in inspected["connections_used"]


def test_card_parity_and_descope_declarations_pinned() -> None:
    c1 = (_REPO_ROOT / "harness-memory-graph" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-memory-graph.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "zero summarization at ingest",
        "absence_claimable: false",
        "held_absence_claimable: false",
        "De-scoped surfaces",
        "recipes/session_recall_kg_chain.json",
    ):
        assert phrase in c1
