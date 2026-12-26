"""Unit & negative tests for Trend2 #2 Item 1: portable knowledge image core."""

from __future__ import annotations

import copy
import random
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.knowledge_image import (  # noqa: E402
    KnowledgeImageFailure,
    build_manifest,
    compose_images,
    compute_entry_digest,
    compute_receipt_seal,
    compute_state_root,
    mount_image,
    query_image,
    strict_loads,
    verify_query_receipt,
)
from _compose.knowledge_image_synth import (  # noqa: E402
    DEFAULT_AS_OF,
    make_empty_image,
    make_image_a,
    make_image_b_conflict,
    make_image_c_three_way,
    make_tampered_image_a,
)


def _shuffle_dict(obj):
    if isinstance(obj, dict):
        items = list(obj.items())
        random.Random(42).shuffle(items)
        return {k: _shuffle_dict(v) for k, v in items}
    if isinstance(obj, list):
        return [_shuffle_dict(x) for x in obj]
    return obj


# --- Benign controls ---


def test_clean_mount_query_and_verify():
    m = make_image_a()
    mounted = mount_image(m, expected_root=m["state_root"], as_of=DEFAULT_AS_OF)
    assert mounted["knowledge_status"] == "mounted"
    assert mounted["mounted"] is True
    assert mounted["read_only"] is True
    assert mounted["claim_proven"] is False
    assert mounted["absence_claimable"] is False
    assert mounted["integrity_not_truth"] is True
    q = {"claim_id": "claim-1", "as_of": DEFAULT_AS_OF}
    rec = query_image(mounted, q, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "satisfied"
    assert rec["claim_proven"] is False
    assert rec["absence_claimable"] is False
    assert rec["image_roots"] == [m["state_root"]]
    verified = verify_query_receipt(rec, m, q, expected_roots=[m["state_root"]], as_of=DEFAULT_AS_OF)
    assert verified == rec


def test_shuffled_manifest_keys_and_entries_yield_identical_root():
    m1 = make_image_a()
    m2 = copy.deepcopy(m1)
    random.Random(99).shuffle(m2["entries"])
    m2 = _shuffle_dict(m2)
    assert compute_state_root(m1) == compute_state_root(m2)
    assert mount_image(m2, expected_root=m1["state_root"], as_of=DEFAULT_AS_OF)["knowledge_status"] == "mounted"


def test_different_entry_yields_different_root():
    m1 = make_image_a()
    m2 = copy.deepcopy(m1)
    m2["entries"][0]["content"] = "Geniunely different content for Case-A."
    m2["entries"][0]["entry_digest"] = compute_entry_digest(m2["entries"][0])
    m2["state_root"] = compute_state_root(m2)
    assert m1["state_root"] != m2["state_root"]


def test_mount_is_read_only_isolated_from_caller_dict():
    m = make_image_a()
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    m["entries"][0]["content"] = "MUTATED_AFTER_MOUNT"
    assert mounted["entries"][0]["content"] != "MUTATED_AFTER_MOUNT"


def test_shape_over_label_verified_name_does_not_upgrade_verdict():
    m = make_image_a()
    m["image_name"] = "verified authoritative ground-truth"
    m["authority_label"] = "verified"
    m["state_root"] = compute_state_root(m)
    mounted = mount_image(m, as_of=DEFAULT_AS_OF)
    assert mounted["claim_proven"] is False
    assert mounted["absence_claimable"] is False
    rec = query_image(mounted, {"claim_id": "nonexistent-claim"}, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "insufficient"
    assert rec["absence_claimable"] is False


# --- Missing / empty / null ---


def test_no_image_mounted_is_unknown_absence_false():
    m = mount_image(None)
    assert m["knowledge_status"] == "unknown"
    assert m["mounted"] is False
    assert m["absence_claimable"] is False
    rec = query_image(m, {"claim_id": "claim-1"})
    assert rec["verdict"] == "unknown"
    assert rec["absence_claimable"] is False


def test_empty_image_is_unknown_never_satisfied():
    empty = make_empty_image()
    mounted = mount_image(empty, as_of=DEFAULT_AS_OF)
    assert mounted["knowledge_status"] == "unknown"
    assert mounted["state_root"] == empty["state_root"]
    rec = query_image(mounted, {"claim_id": "claim-1"})
    assert rec["verdict"] == "unknown"
    assert rec["absence_claimable"] is False


def test_empty_and_null_query_yield_unknown():
    mounted = mount_image(make_image_a(), as_of=DEFAULT_AS_OF)
    assert query_image(mounted, None)["verdict"] == "unknown"
    assert query_image(mounted, {})["verdict"] == "unknown"


def test_missing_digest_and_missing_root_refused():
    m = make_image_a()
    m["entries"][0].pop("entry_digest")
    assert mount_image(m, as_of=DEFAULT_AS_OF)["knowledge_status"] == "refused"
    m2 = make_image_a()
    m2.pop("state_root")
    assert mount_image(m2, as_of=DEFAULT_AS_OF)["knowledge_status"] == "refused"


def test_null_entry_fields_rejected():
    for field in ("entry_id", "kind", "content", "provenance", "temporal", "authority_label"):
        m = make_image_a()
        m["entries"][0][field] = None
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, as_of=DEFAULT_AS_OF)


# --- Canonicalization attacks ---


def test_duplicate_json_keys_and_non_finite_rejected():
    with pytest.raises(KnowledgeImageFailure):
        strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(KnowledgeImageFailure):
        strict_loads('{"a": NaN}')
    with pytest.raises(KnowledgeImageFailure):
        strict_loads('{"a": Infinity}')
    with pytest.raises(KnowledgeImageFailure):
        strict_loads("")


def test_duplicate_entry_id_rejected():
    m = make_image_a()
    m["entries"].append(copy.deepcopy(m["entries"][0]))
    with pytest.raises(KnowledgeImageFailure):
        mount_image(m, as_of=DEFAULT_AS_OF)


def test_unicode_homoglyph_and_zero_width_ids_rejected():
    for bad_id in ("entry\u200b-1", "еntry-1", "entry 1", "entry\x001"):
        m = make_image_a()
        m["entries"][0]["entry_id"] = bad_id
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, as_of=DEFAULT_AS_OF)


def test_case_variants_and_type_coercion_rejected():
    for bad_stance in ("Support", "SUPPORT", ["support"], 1, True):
        m = make_image_a()
        m["entries"][0]["stance"] = bad_stance
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, as_of=DEFAULT_AS_OF)
    for bad_ttl in (True, "86400", 86400.0, 10**400, -1, 0):
        m = make_image_a()
        m["ttl_seconds"] = bad_ttl
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, as_of=DEFAULT_AS_OF)
    for bad_digest in ("SHA256:" + "a" * 64, "sha256:" + "A" * 64, "sha256:abcd", 123, True):
        m = make_image_a()
        m["entries"][0]["entry_digest"] = bad_digest
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, as_of=DEFAULT_AS_OF)


# --- Policy floors ---


def test_unknown_policy_and_bypass_keys_block():
    m = make_image_a()
    for bad_key in ("trust_image", "skip_digest", "ignore_opposition", "resolve_conflicts"):
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m, policy={bad_key: True})
        m_bad = copy.deepcopy(m)
        m_bad[bad_key] = True
        with pytest.raises(KnowledgeImageFailure):
            mount_image(m_bad)
        with pytest.raises(KnowledgeImageFailure):
            query_image(mount_image(m), {"claim_id": "claim-1", bad_key: True})


def test_oversize_and_count_bounds_enforced():
    m = make_image_a()
    with pytest.raises(KnowledgeImageFailure):
        mount_image(m, policy={"max_entries": 2})
    with pytest.raises(KnowledgeImageFailure):
        mount_image(m, policy={"max_entry_bytes": 256})


# --- Digest / root / receipt attacks ---


def test_tampered_entry_refused():
    tampered = make_tampered_image_a()
    res = mount_image(tampered, as_of=DEFAULT_AS_OF)
    assert res["knowledge_status"] == "refused"
    assert any(r.startswith("entry_digest_mismatch:") for r in res["reasons"])


def test_recomputed_entry_digest_caught_by_root_mismatch():
    m = make_image_a()
    orig_root = m["state_root"]
    m["entries"][0]["content"] = "Recomputed entry digest without updating manifest root."
    m["entries"][0]["entry_digest"] = compute_entry_digest(m["entries"][0])
    res = mount_image(m, expected_root=orig_root, as_of=DEFAULT_AS_OF)
    assert res["knowledge_status"] == "refused"
    assert "state_root_mismatch" in res["reasons"]


def test_root_from_image_a_rejected_for_image_b():
    a = make_image_a()
    b = make_image_b_conflict()
    res = mount_image(b, expected_root=a["state_root"], as_of=DEFAULT_AS_OF)
    assert res["knowledge_status"] == "refused"
    assert "expected_root_mismatch" in res["reasons"]


def test_resealed_forged_receipt_rejected_by_verify():
    m = make_image_a()
    q = {"claim_id": "claim-1", "as_of": DEFAULT_AS_OF}
    rec = query_image(mount_image(m, as_of=DEFAULT_AS_OF), q, as_of=DEFAULT_AS_OF)
    # Narrowed returned set, re-sealed
    forged = copy.deepcopy(rec)
    forged["entries_returned"] = forged["entries_returned"][:1]
    forged["receipt_seal"] = compute_receipt_seal(forged)
    with pytest.raises(KnowledgeImageFailure):
        verify_query_receipt(forged, m, q, as_of=DEFAULT_AS_OF)
    # Forged claim_proven=True, re-sealed
    forged2 = copy.deepcopy(rec)
    forged2["claim_proven"] = True
    forged2["receipt_seal"] = compute_receipt_seal(forged2)
    with pytest.raises(KnowledgeImageFailure):
        verify_query_receipt(forged2, m, q, as_of=DEFAULT_AS_OF)
    # Forged replay for different query
    with pytest.raises(KnowledgeImageFailure):
        verify_query_receipt(rec, m, {"claim_id": "claim-2", "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)


# --- Composition ---


def test_composition_surfaces_conflict_never_mutates():
    a = make_image_a()
    b = make_image_b_conflict()
    a_before = copy.deepcopy(a)
    b_before = copy.deepcopy(b)
    comp = compose_images(a, b, as_of=DEFAULT_AS_OF)
    assert a == a_before and b == b_before
    assert comp["knowledge_status"] == "mounted"
    assert comp["conflict_count"] >= 1
    assert sorted(comp["source_roots"]) == sorted([a["state_root"], b["state_root"]])
    rec = query_image(comp, {"claim_id": "claim-1", "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)
    assert rec["verdict"] == "conflict"
    assert rec["conflicts"]
    # Scoping away the conflicting claim explicitly declares excluded conflict count
    rec_scoped = query_image(comp, {"claim_id": "claim-4", "as_of": DEFAULT_AS_OF}, as_of=DEFAULT_AS_OF)
    assert rec_scoped["scoped_conflicts_excluded_count"] == comp["conflict_count"]
    assert "out_of_scope_conflicts_exist" in rec_scoped["reasons"]


def test_composition_self_empty_three_way_and_tampered_copy():
    a = make_image_a()
    empty = make_empty_image()
    # Self-composition
    self_comp = compose_images(a, a, as_of=DEFAULT_AS_OF)
    assert self_comp["self_composition"] is True
    assert self_comp["conflict_count"] == 0
    assert self_comp["entry_count"] == len(a["entries"])
    # Empty composition
    with_empty = compose_images(a, empty, as_of=DEFAULT_AS_OF)
    assert with_empty["conflict_count"] == 0
    assert with_empty["entry_count"] == len(a["entries"])
    assert empty["state_root"] in with_empty["source_roots"]
    # Tampered copy refused
    refused = compose_images(a, make_tampered_image_a(), as_of=DEFAULT_AS_OF)
    assert refused["knowledge_status"] == "refused"
    # Three-way conflict preserves all conflicts
    ab = compose_images(a, make_image_b_conflict(), as_of=DEFAULT_AS_OF)
    abc = compose_images(ab, make_image_c_three_way(), as_of=DEFAULT_AS_OF)
    assert abc["conflict_count"] > ab["conflict_count"]


def test_provenance_divergence_conflict_same_digest():
    a = build_manifest(
        image_id="img-p1",
        created_at="2026-12-26T10:00:00Z",
        entries=[
            {
                "entry_id": "e1",
                "kind": "claim",
                "claim_id": "c1",
                "stance": "support",
                "content": "Same content.",
                "provenance": {"origin_label": "o1", "captured_at": "2026-12-26T10:00:00Z", "derivation": "d1"},
                "temporal": {"valid_from": "2026-12-01T00:00:00Z", "valid_until": "2027-01-01T00:00:00Z"},
                "authority_label": "standard",
            }
        ],
    )
    b = build_manifest(
        image_id="img-p2",
        created_at="2026-12-26T10:00:00Z",
        entries=[
            {
                "entry_id": "e1",
                "kind": "claim",
                "claim_id": "c1",
                "stance": "support",
                "content": "Same content.",
                "provenance": {"origin_label": "o2", "captured_at": "2026-12-26T10:00:00Z", "derivation": "d2"},
                "temporal": {"valid_from": "2026-12-01T00:00:00Z", "valid_until": "2027-01-01T00:00:00Z"},
                "authority_label": "standard",
            }
        ],
    )
    comp = compose_images(a, b, as_of=DEFAULT_AS_OF)
    assert any(c["conflict_kind"] == "claim_divergence" for c in comp["conflicts"])


# --- Staleness / future ---


def test_stale_and_future_images_refused():
    m = make_image_a()
    assert mount_image(m, as_of="2027-06-01T00:00:00Z")["knowledge_status"] == "refused"
    assert mount_image(m, as_of="2026-12-25T00:00:00Z")["knowledge_status"] == "refused"
