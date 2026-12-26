"""Comprehensive tests for Trend2 #2 Item 2: minimum evidence set, opposition preservation, KG export, and negative matrix."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.knowledge_image import (  # noqa: E402
    KnowledgeImageFailure,
    compose_images,
    compute_receipt_seal,
    compute_state_root,
    export_knowledge_kg_triples,
    mount_image,
    select_minimum_evidence_set,
    verify_evidence_receipt,
)
from _compose.knowledge_image_synth import (  # noqa: E402
    DEFAULT_AS_OF,
    make_empty_image,
    make_fixture_bundle,
    make_image_a,
    make_image_b_conflict,
    make_tampered_image_a,
)

FIXTURE_PATH = REPO_ROOT / "harness-portal-hub" / "fixtures" / "knowledge_image_manifest.json"


def test_checked_in_fixture_matches_generator():
    if not FIXTURE_PATH.exists():
        pytest.skip("fixture file not yet generated")
    assert json.loads(FIXTURE_PATH.read_text(encoding="utf-8")) == make_fixture_bundle()


# --- Required fixture scenarios (a)-(e) ---


def test_scenario_a_mount_and_minimum_set_with_opposition_preserved():
    m = make_image_a()
    mounted = mount_image(m, expected_root=m["state_root"], as_of=DEFAULT_AS_OF)
    plan = {
        "schema": "knowledge_image.plan/1",
        "claim_id": "claim-1",
        "min_independent_support": 2,
        "require_opposition_surfaced": True,
        "as_of": DEFAULT_AS_OF,
    }
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "satisfied"
    assert rec["claim_proven"] is False
    assert rec["absence_claimable"] is False
    assert rec["integrity_not_truth"] is True
    assert rec["image_roots"] == [m["state_root"]]
    # Syndicated duplicate entry-a3 collapsed => exactly 2 independent supports counted and selected
    assert rec["independent_support_count"] == 2
    assert "syndicated_duplicates_collapsed" in rec["reasons"]
    # Opposition & qualification preserved in scope (never support-only!)
    assert rec["opposition_present_in_scope"] is True
    assert rec["opposition_entries_surfaced"] == ["entry-a4"]
    assert rec["qualification_entries_surfaced"] == ["entry-a5"]
    selected_ids = {e["entry_id"] for e in rec["selected_entries"]}
    assert "entry-a4" in selected_ids and "entry-a5" in selected_ids
    assert "entry-a3" not in selected_ids  # syndicated duplicate excluded
    assert len([e for e in rec["selected_entries"] if e["stance"] == "support"]) == 2
    # Verify re-derivation matches verbatim
    verify_evidence_receipt(rec, m, plan, expected_roots=[m["state_root"]], as_of=DEFAULT_AS_OF)


def test_scenario_b_tampered_entry_refused():
    tampered = make_tampered_image_a()
    mounted = mount_image(tampered, as_of=DEFAULT_AS_OF)
    assert mounted["knowledge_status"] == "refused"
    plan = {"claim_id": "claim-1", "min_independent_support": 1, "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "refused"
    assert rec["selected_entries"] == []


def test_scenario_c_two_images_conflict_surfaced_neither_wins():
    a = make_image_a()
    b = make_image_b_conflict()
    comp = compose_images(a, b, as_of=DEFAULT_AS_OF)
    plan = {"claim_id": "claim-1", "min_independent_support": 1, "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(comp, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "conflict"
    assert rec["claim_proven"] is False
    assert rec["conflicts"]
    assert sorted(rec["image_roots"]) == sorted([a["state_root"], b["state_root"]])
    verify_evidence_receipt(rec, [a, b], plan, as_of=DEFAULT_AS_OF)


def test_scenario_d_syndicated_duplicates_insufficient_never_padded():
    m = make_image_a()
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    plan = {"claim_id": "claim-2", "min_independent_support": 2, "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "insufficient"
    assert rec["independent_support_count"] == 1  # collapsed from 2 syndicated entries
    assert rec["required_support_count"] == 2
    assert "syndicated_duplicates_collapsed" in rec["reasons"]
    # Never pad with irrelevant entries from other claims
    assert all(e["claim_id"] == "claim-2" for e in rec["selected_entries"])


def test_scenario_e_expired_entries_excluded_from_minimum():
    m = make_image_a()
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    plan = {"claim_id": "claim-3", "min_independent_support": 1, "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "insufficient"
    assert rec["independent_support_count"] == 0
    assert "expired_entries_excluded" in rec["reasons"]


def test_minimality_selects_smallest_sufficient_support_set():
    m = make_image_a()
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    plan = {
        "claim_id": "claim-4",
        "min_independent_support": 1,
        "authority_labels": ["reviewed"],
        "as_of": DEFAULT_AS_OF,
    }
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "satisfied"
    assert rec["minimality_guarantee"] == "exact_unit_group_cover"
    assert len(rec["selected_entries"]) == 1  # exact minimum, not all 3 entries


# --- Policy floors & abuse tests ---


def test_plan_cannot_lower_min_support_to_zero_or_drop_opposition():
    mounted = mount_image(make_image_a(), as_of=DEFAULT_AS_OF)
    for bad_min in (0, -1, True, "1", 1.0, 10**400):
        with pytest.raises(KnowledgeImageFailure):
            select_minimum_evidence_set(mounted, {"claim_id": "claim-1", "min_independent_support": bad_min})
    with pytest.raises(KnowledgeImageFailure):
        select_minimum_evidence_set(mounted, {"claim_id": "claim-1", "min_independent_support": 1, "require_opposition_surfaced": False})
    for bad_key in ("ignore_opposition", "trust_image", "skip_digest", "resolve_conflicts"):
        with pytest.raises(KnowledgeImageFailure):
            select_minimum_evidence_set(mounted, {"claim_id": "claim-1", "min_independent_support": 1, bad_key: True})


def test_null_plan_and_empty_image_abstain():
    mounted = mount_image(make_image_a(), as_of=DEFAULT_AS_OF)
    assert select_minimum_evidence_set(mounted, None)["verdict"] == "unknown"
    assert select_minimum_evidence_set(mounted, {})["verdict"] == "unknown"
    empty_m = mount_image(make_empty_image(), as_of=DEFAULT_AS_OF)
    assert select_minimum_evidence_set(empty_m, {"claim_id": "claim-1", "min_independent_support": 1})["verdict"] == "unknown"


def test_authority_filter_excludes_lower_support_but_never_hides_opposition():
    m = make_image_a()
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    # Require authority label 'unmatched-tier' => support fails floor, opposition STILL surfaced!
    plan = {
        "claim_id": "claim-1",
        "min_independent_support": 1,
        "authority_labels": ["unmatched-tier"],
        "as_of": DEFAULT_AS_OF,
    }
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "insufficient"
    assert rec["opposition_present_in_scope"] is True
    assert rec["opposition_entries_surfaced"] == ["entry-a4"]


def test_image_authority_label_cannot_upgrade_entry_authority():
    m = make_image_a()
    m["authority_label"] = "verified"
    m["image_name"] = "verified-authoritative"
    m["state_root"] = compute_state_root(m)
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    plan = {"claim_id": "claim-4", "min_independent_support": 1, "authority_labels": ["verified"], "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(mounted, plan, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "insufficient"


def test_resealed_evidence_receipt_tampering_rejected():
    m = make_image_a()
    plan = {"claim_id": "claim-1", "min_independent_support": 2, "as_of": DEFAULT_AS_OF}
    rec = select_minimum_evidence_set(mount_image(m, as_of=DEFAULT_AS_OF), plan, as_of=DEFAULT_AS_OF)
    # Drop opposition entry and re-seal
    forged = copy.deepcopy(rec)
    forged["selected_entries"] = [e for e in forged["selected_entries"] if e["stance"] != "opposition"]
    forged["opposition_entries_surfaced"] = []
    forged["opposition_present_in_scope"] = False
    forged["receipt_seal"] = compute_receipt_seal(forged)
    with pytest.raises(KnowledgeImageFailure):
        verify_evidence_receipt(forged, m, plan, as_of=DEFAULT_AS_OF)
    # Force satisfied: true on insufficient claim-2 and re-seal
    plan2 = {"claim_id": "claim-2", "min_independent_support": 2, "as_of": DEFAULT_AS_OF}
    rec2 = select_minimum_evidence_set(mount_image(m, as_of=DEFAULT_AS_OF), plan2, as_of=DEFAULT_AS_OF)
    forged2 = copy.deepcopy(rec2)
    forged2["verdict"] = "satisfied"
    forged2["receipt_seal"] = compute_receipt_seal(forged2)
    with pytest.raises(KnowledgeImageFailure):
        verify_evidence_receipt(forged2, m, plan2, as_of=DEFAULT_AS_OF)


def test_as_of_manipulation_changes_temporal_verdict():
    m = make_image_a()
    # At 2025-03-01, claim-3 is valid in temporal window; manifest created_at is 2026-12-26 so mount at 2025 is refused as future-dated!
    assert mount_image(m, as_of="2025-03-01T00:00:00Z")["knowledge_status"] == "refused"
    # Even if mounted at DEFAULT_AS_OF, selecting with future as_of past valid_until excludes claim-1 entries
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    rec = select_minimum_evidence_set(mounted, {"claim_id": "claim-1", "min_independent_support": 1, "as_of": "2028-01-01T00:00:00Z"})
    assert rec["verdict"] == "insufficient"
    assert "expired_entries_excluded" in rec["reasons"]


# --- KG export verbatim checks ---


def test_kg_export_preserves_verdict_roots_conflicts_verbatim():
    a = make_image_a()
    b = make_image_b_conflict()
    ma = mount_image(a, as_of=DEFAULT_AS_OF)
    comp = compose_images(a, b, as_of=DEFAULT_AS_OF)

    r_sat = select_minimum_evidence_set(ma, {"claim_id": "claim-1", "min_independent_support": 2, "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)
    r_ins = select_minimum_evidence_set(ma, {"claim_id": "claim-2", "min_independent_support": 2, "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)
    r_cnf = select_minimum_evidence_set(comp, {"claim_id": "claim-1", "min_independent_support": 1, "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)

    kg = export_knowledge_kg_triples([r_sat, r_ins, r_cnf])
    assert kg["triple_count"] == len(kg["triples"])
    triples = kg["triples"]

    def objs(subj, pred):
        return [t["object"] for t in triples if t["subject"] == subj and t["predicate"] == pred]

    assert objs(f"knowledge_receipt:{r_sat['receipt_seal']}", "has_knowledge_verdict") == ["satisfied"]
    assert objs(f"knowledge_receipt:{r_sat['receipt_seal']}", "has_claim_proven") == ["false"]
    assert objs(f"knowledge_receipt:{r_sat['receipt_seal']}", "has_absence_claimable") == ["false"]
    assert objs(f"knowledge_receipt:{r_sat['receipt_seal']}", "has_opposition_in_scope") == ["true"]
    assert objs(f"knowledge_receipt:{r_ins['receipt_seal']}", "has_knowledge_verdict") == ["insufficient"]
    assert objs(f"knowledge_receipt:{r_cnf['receipt_seal']}", "has_knowledge_verdict") == ["conflict"]
    assert int(objs(f"knowledge_receipt:{r_cnf['receipt_seal']}", "has_conflict_count")[0]) == len(r_cnf["conflicts"])
    assert sorted(objs(f"knowledge_receipt:{r_cnf['receipt_seal']}", "has_image_root")) == sorted([a["state_root"], b["state_root"]])
