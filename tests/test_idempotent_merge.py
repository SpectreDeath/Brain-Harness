"""Core unit tests & full negative-test matrix for Medallion #4 idempotent merge with change-hash."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import idempotent_merge as idm  # noqa: E402

AS_OF = "2026-12-28T12:30:00Z"
T_TGT = "2026-12-28T12:10:00Z"
T_BAT = "2026-12-28T12:20:00Z"
T_OLD = "2026-12-27T00:00:00Z"
KEYS = ["subject_id"]
HASH_COLS = ["state", "tier_band"]


def _target(
    rows: list[dict] | None = None,
    *,
    dataset_id: str = "ds-case-a",
    key_columns: list[str] | None = None,
    hash_columns: list[str] | None = None,
    hash_algorithm: str = "sha256",
    recorded_at_utc: str = T_TGT,
) -> dict:
    base_rows = (
        [
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-2"}, "values": {"state": "paused", "tier_band": "b2"}},
            {"key": {"subject_id": "Subject-3"}, "values": {"state": "active", "tier_band": "b1"}},
        ]
        if rows is None
        else rows
    )
    return idm.build_target_snapshot(
        dataset_id=dataset_id,
        key_columns=KEYS if key_columns is None else key_columns,
        hash_columns=HASH_COLS if hash_columns is None else hash_columns,
        rows=base_rows,
        recorded_at_utc=recorded_at_utc,
        hash_algorithm=hash_algorithm,
    )


def _batch(
    rows: list[dict],
    *,
    dataset_id: str = "ds-case-a",
    batch_id: str = "batch-001",
    key_columns: list[str] | None = None,
    hash_columns: list[str] | None = None,
    refresh_mode: str = "incremental",
    hash_algorithm: str = "sha256",
    recorded_at_utc: str = T_BAT,
    infer_deletes_from_absence: bool = False,
    declared_total_keys: int | None = None,
    declared_inserted: int | None = None,
    declared_updated: int | None = None,
    declared_unchanged: int | None = None,
    declared_deleted: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict:
    return idm.build_merge_batch(
        dataset_id=dataset_id,
        batch_id=batch_id,
        key_columns=KEYS if key_columns is None else key_columns,
        hash_columns=HASH_COLS if hash_columns is None else hash_columns,
        rows=rows,
        recorded_at_utc=recorded_at_utc,
        refresh_mode=refresh_mode,
        hash_algorithm=hash_algorithm,
        infer_deletes_from_absence=infer_deletes_from_absence,
        declared_total_keys=declared_total_keys,
        declared_inserted=declared_inserted,
        declared_updated=declared_updated,
        declared_unchanged=declared_unchanged,
        declared_deleted=declared_deleted,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )


def _upsert(sid: str, state: str = "active", tier_band: str = "b1", **extra_vals: object) -> dict:
    vals: dict[str, object] = {"state": state, "tier_band": tier_band}
    vals.update(extra_vals)
    return {"key": {"subject_id": sid}, "values": vals, "op": "upsert", "tombstone": False}


def _delete(sid: str, *, tombstone: bool = True) -> dict:
    return {"key": {"subject_id": sid}, "values": {}, "op": "delete", "tombstone": tombstone}


def test_benign_complete_merge_shuffled_determinism_and_floor_bounds() -> None:
    tgt = _target()
    rows = [
        _upsert("Subject-1", "active", "b1"),   # unchanged
        _upsert("Subject-2", "active", "b3"),   # updated
        _delete("Subject-3", tombstone=True),   # deleted
        _upsert("Subject-4", "active", "b1"),   # inserted
    ]
    bat = _batch(rows, declared_total_keys=4, declared_scope="full")
    rep = idm.evaluate_idempotent_merge(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        target=tgt,
        batch=bat,
        as_of_utc=AS_OF,
    )
    assert rep["verdict"] == "merge_applied_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["no_new_snapshot"] is False
    assert rep["absence_claimable"] is False
    assert rep["fleet_wide_verified"] is False
    assert rep["live_connectors_executed"] is False
    assert rep["hash_is_change_detection_not_identity_proof"] is True
    assert rep["target_digest_before"] != rep["target_digest_after"]
    d = rep["denominator"]
    assert d["target_before_count"] == 3
    assert d["target_after_count"] == 3
    assert d["inserted_count"] == 1
    assert d["updated_count"] == 1
    assert d["unchanged_count"] == 1
    assert d["deleted_count"] == 1
    assert d["tombstone_count"] == 1
    assert d["omitted_target_keys_preserved_count"] == 0

    # Shuffling input rows produces bit-for-bit identical digest and seal.
    shuf_rows = list(rows)
    random.Random(42).shuffle(shuf_rows)
    bat_shuf = _batch(shuf_rows, declared_total_keys=4, declared_scope="full")
    rep2 = idm.evaluate_idempotent_merge(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        target=tgt,
        batch=bat_shuf,
        as_of_utc=AS_OF,
    )
    assert rep2["evaluation_seal"] == rep["evaluation_seal"]
    assert bat_shuf["payload_digest"] == bat["payload_digest"]

    # Source-rederived verification succeeds.
    ver = idm.verify_idempotent_merge(
        rep, run_id="run-ok-1", surface="portal_hub", node_id="node-a1", target=tgt, batch=bat, as_of_utc=AS_OF
    )
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Exact replay on post-merge target -> no_op (inserted=updated=deleted=0, same digest).
    tgt_after = _target(
        rows=[
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-2"}, "values": {"state": "active", "tier_band": "b3"}},
            {"key": {"subject_id": "Subject-4"}, "values": {"state": "active", "tier_band": "b1"}},
        ]
    )
    prior = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-001",
        payload_digest=bat["payload_digest"],
        target_digest_before=rep["target_digest_before"],
        target_digest_after=rep["target_digest_after"],
        applied_at_utc=T_BAT,
    )
    rep_replay = idm.evaluate_idempotent_merge(
        run_id="run-replay-1",
        surface="portal_hub",
        node_id="node-a1",
        target=tgt_after,
        batch=bat,
        prior_batches=[prior],
        as_of_utc=AS_OF,
    )
    assert rep_replay["verdict"] == "merge_no_op_verified"
    assert rep_replay["replay_detected"] is True
    assert rep_replay["no_new_snapshot"] is True
    assert rep_replay["target_digest_before"] == rep_replay["target_digest_after"]
    assert rep_replay["denominator"]["inserted_count"] == 0
    assert rep_replay["denominator"]["updated_count"] == 0
    assert rep_replay["denominator"]["deleted_count"] == 0
    assert rep_replay["denominator"]["unchanged_count"] == 3
    assert rep_replay["denominator"]["tombstone_noop_count"] == 1

    # Boundary policy floors accepted.
    pol_floor = {
        "schema": idm.POLICY_SCHEMA,
        "max_target_rows": 4,
        "max_batch_rows": 4,
        "max_prior_batches": 1,
        "max_columns": 2,
        "max_record_age_seconds": 600,
    }
    rep_fl = idm.evaluate_idempotent_merge(
        run_id="run-fl",
        surface="policy_compile",
        node_id="node-a1",
        target=tgt,
        batch=bat,
        as_of_utc="2026-12-28T12:20:00Z",
        policy=pol_floor,
    )
    assert rep_fl["verdict"] == "merge_applied_verified"
    assert idm.validate_policy(None) == idm.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale_never_fabricate_pass() -> None:
    rep_none = idm.evaluate_idempotent_merge()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    tgt = _target()
    bat_empty = _batch([])
    rep_emp = idm.evaluate_idempotent_merge(
        run_id="r-emp", surface="portal_hub", node_id="n1", target=tgt, batch=bat_empty, as_of_utc=AS_OF
    )
    assert rep_emp["verdict"] == "unknown_incomplete"
    assert "empty_batch_rows" in rep_emp["reasons"]

    # Missing hash scope -> unknown_incomplete.
    tgt_noh = _target(hash_columns=[])
    bat_noh = _batch([_upsert("Subject-1")], hash_columns=[])
    rep_nh = idm.evaluate_idempotent_merge(
        run_id="r-nh", surface="portal_hub", node_id="n1", target=tgt_noh, batch=bat_noh, as_of_utc=AS_OF
    )
    assert rep_nh["verdict"] == "unknown_incomplete"
    assert "missing_hash_scope" in rep_nh["reasons"]

    # Unsealed target/batch/prior -> unknown_incomplete.
    bat = _batch([_upsert("Subject-1")])
    tgt_u = copy.deepcopy(tgt)
    tgt_u["target_seal"] = None
    rep_ut = idm.evaluate_idempotent_merge(
        run_id="r-ut", surface="portal_hub", node_id="n1", target=tgt_u, batch=bat, as_of_utc=AS_OF
    )
    assert rep_ut["verdict"] == "unknown_incomplete"
    assert rep_ut["denominator"]["unsealed_record_count"] == 1

    bat_u = copy.deepcopy(bat)
    bat_u["batch_seal"] = None
    rep_ub = idm.evaluate_idempotent_merge(
        run_id="r-ub", surface="portal_hub", node_id="n1", target=tgt, batch=bat_u, as_of_utc=AS_OF
    )
    assert rep_ub["verdict"] == "unknown_incomplete"
    assert rep_ub["denominator"]["unsealed_record_count"] == 1

    # Stale target presented "fresh" -> unknown_incomplete + contradiction.
    tgt_old = _target(recorded_at_utc=T_OLD)
    rep_st = idm.evaluate_idempotent_merge(
        run_id="r-st",
        surface="model_gateway",
        node_id="n1",
        target=tgt_old,
        batch=bat,
        as_of_utc=AS_OF,
        declared_label="fresh",
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_type_coercion_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(idm.IdempotentMergeFailure):
            idm.validate_policy({"allow_implicit_delete": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -5, 10**400, "10"):
        with pytest.raises(idm.IdempotentMergeFailure):
            idm.validate_policy({"max_target_rows": bad})
    for bad in ("2026-12-28", "not-a-date", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(idm.IdempotentMergeFailure):
            idm.parse_iso_utc(bad, "ts")
    with pytest.raises(idm.IdempotentMergeFailure, match="non_finite_constant"):
        idm.strict_loads('{"x": NaN}')
    with pytest.raises(idm.IdempotentMergeFailure, match="duplicate_json_key"):
        idm.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(idm.IdempotentMergeFailure, match="future_timestamp"):
        idm.evaluate_idempotent_merge(
            run_id="r-fut", surface="portal_hub", node_id="n1", as_of_utc="2099-01-01T00:00:00Z"
        )
    with pytest.raises(idm.IdempotentMergeFailure, match="type_error"):
        _batch([{"key": {"subject_id": "S1"}, "values": {"state": "a", "tier_band": "b"}, "op": "upsert", "tombstone": "false"}])
    for flag in idm.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(idm.IdempotentMergeFailure, match="policy_floor_violation"):
            idm.validate_policy({flag: True})
        with pytest.raises(idm.IdempotentMergeFailure, match="null_policy_field"):
            idm.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "ignore_replay"):
        with pytest.raises(idm.IdempotentMergeFailure, match="unknown_key"):
            idm.validate_policy({uk: False})
    tgt = _target()
    bat = _batch([_upsert("Subject-1")])
    for surf in idm.DE_SCOPED_SURFACES:
        with pytest.raises(idm.IdempotentMergeFailure, match="unsupported_surface"):
            idm.evaluate_idempotent_merge(run_id="r", surface=surf, node_id="n", target=tgt, batch=bat, as_of_utc=AS_OF)
    with pytest.raises(idm.IdempotentMergeFailure, match="unknown_key"):
        idm.evaluate_idempotent_merge(
            run_id="r-uk", surface="portal_hub", node_id="n1", target=dict(tgt, trust_me=True), batch=bat, as_of_utc=AS_OF
        )


def test_tailored_abuse_replay_mutation_partial_tombstone_hash_scope_dups_and_weak_hash() -> None:
    tgt = _target()

    # 1. Mutated replay under same batch_id -> conflict blocked, never applied!
    bat_orig = _batch([_upsert("Subject-1", "active", "b1")], batch_id="batch-rep")
    bat_mut = _batch([_upsert("Subject-1", "closed", "b9")], batch_id="batch-rep")
    prior = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-rep",
        payload_digest=bat_orig["payload_digest"],
        target_digest_before=tgt["target_digest"],
        target_digest_after=tgt["target_digest"],
        applied_at_utc=T_TGT,
    )
    rep_mut = idm.evaluate_idempotent_merge(
        run_id="r-mut-rep",
        surface="policy_compile",
        node_id="n1",
        target=tgt,
        batch=bat_mut,
        prior_batches=[prior],
        as_of_utc=AS_OF,
    )
    assert rep_mut["verdict"] == "blocked_merge_violation"
    assert "mutated_replay_conflict_refused" in rep_mut["refusals"]
    assert rep_mut["target_digest_after"] == rep_mut["target_digest_before"]
    assert rep_mut["denominator"]["inserted_count"] == 0
    assert rep_mut["denominator"]["updated_count"] == 0
    assert rep_mut["no_new_snapshot"] is True

    # 2. Honest partial batch preserves omitted target keys without deleting — partial shape outranks no-op!
    bat_part = _batch([_upsert("Subject-1", "active", "b1")], refresh_mode="partial")
    rep_part = idm.evaluate_idempotent_merge(
        run_id="r-part", surface="portal_hub", node_id="n1", target=tgt, batch=bat_part, as_of_utc=AS_OF
    )
    assert rep_part["verdict"] == "merge_partial_incomplete"
    assert rep_part["claim_blocked"] is True
    assert rep_part["partial"] is True
    assert rep_part["partial_batch"] is True
    assert rep_part["no_new_snapshot"] is True
    assert rep_part["denominator"]["omitted_target_keys_preserved_count"] == 2
    assert rep_part["denominator"]["deleted_count"] == 0

    # 3. Subset batch presented as full refresh -> blocked!
    bat_sub_full = _batch([_upsert("Subject-1", "active", "b2")], refresh_mode="full", declared_scope="fleetwide")
    rep_sf = idm.evaluate_idempotent_merge(
        run_id="r-sf", surface="policy_compile", node_id="n1", target=tgt, batch=bat_sub_full, as_of_utc=AS_OF
    )
    assert rep_sf["verdict"] == "blocked_merge_violation"
    assert "subset_as_full_refresh_refused" in rep_sf["refusals"]

    # 4. Absent key delete flag refused!
    bat_imp_del = _batch([_upsert("Subject-1", "active", "b1")], infer_deletes_from_absence=True)
    rep_id = idm.evaluate_idempotent_merge(
        run_id="r-imp-del", surface="policy_compile", node_id="n1", target=tgt, batch=bat_imp_del, as_of_utc=AS_OF
    )
    assert rep_id["verdict"] == "blocked_merge_violation"
    assert "implicit_delete_from_absence_refused" in rep_id["refusals"]

    # 5. Delete without explicit tombstone refused!
    bat_notomb = _batch([_delete("Subject-1", tombstone=False)])
    rep_nt = idm.evaluate_idempotent_merge(
        run_id="r-nt", surface="policy_compile", node_id="n1", target=tgt, batch=bat_notomb, as_of_utc=AS_OF
    )
    assert rep_nt["verdict"] == "blocked_merge_violation"
    assert "invalid_tombstone_refused" in rep_nt["refusals"]

    # 6. Hash scope omits changed column -> NEVER read unchanged!
    tgt_om = _target(
        rows=[{"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1", "region": "us"}}],
        hash_columns=["state", "tier_band"],
    )
    bat_om = _batch([_upsert("Subject-1", "active", "b1", region="eu")], hash_columns=["state", "tier_band"])
    rep_om = idm.evaluate_idempotent_merge(
        run_id="r-om", surface="policy_compile", node_id="n1", target=tgt_om, batch=bat_om, as_of_utc=AS_OF
    )
    assert rep_om["verdict"] == "blocked_merge_violation"
    assert "hash_scope_omits_changed_column_refused" in rep_om["refusals"]
    assert rep_om["denominator"]["omitted_changed_column_count"] == 1
    assert rep_om["denominator"]["unchanged_count"] == 0

    # 7. Duplicate key in batch refused (never double-insert)!
    bat_dup = _batch([_upsert("Subject-9", "active", "b1"), _upsert("Subject-9", "paused", "b2")])
    rep_dup = idm.evaluate_idempotent_merge(
        run_id="r-dup", surface="policy_compile", node_id="n1", target=tgt, batch=bat_dup, as_of_utc=AS_OF
    )
    assert rep_dup["verdict"] == "blocked_merge_violation"
    assert "duplicate_batch_key_refused" in rep_dup["refusals"]
    assert rep_dup["denominator"]["duplicate_batch_key_count"] == 1
    assert rep_dup["denominator"]["inserted_count"] == 0

    # 8. Weak hash algorithm refused!
    tgt_wk = _target(hash_algorithm="md5")
    bat_wk = _batch([_upsert("Subject-1", "active", "b1")], hash_algorithm="md5")
    rep_wk = idm.evaluate_idempotent_merge(
        run_id="r-wk", surface="policy_compile", node_id="n1", target=tgt_wk, batch=bat_wk, as_of_utc=AS_OF
    )
    assert rep_wk["verdict"] == "blocked_merge_violation"
    assert "weak_hash_algorithm_refused" in rep_wk["refusals"]

    # 9. Hash-only match with different key NEVER treated as unchanged!
    bat_col = _batch(
        [
            _upsert("Subject-1", "active", "b1"),
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
            _upsert("Subject-99", "active", "b1"),  # exact same row_hash as Subject-1 & Subject-3, different key!
        ]
    )
    rep_col = idm.evaluate_idempotent_merge(
        run_id="r-col", surface="portal_hub", node_id="n1", target=tgt, batch=bat_col, as_of_utc=AS_OF
    )
    assert rep_col["verdict"] == "merge_applied_verified"
    assert rep_col["denominator"]["inserted_count"] == 1
    assert rep_col["denominator"]["hash_match_different_key_count"] >= 1
    assert "hash_match_different_key_not_unchanged" in rep_col["caveats"]

    # 10. Supplied counts disagree with derived -> blocked!
    bat_sup = _batch([_upsert("Subject-1", "active", "b1")], declared_inserted=5)
    rep_sup = idm.evaluate_idempotent_merge(
        run_id="r-sup", surface="policy_compile", node_id="n1", target=tgt, batch=bat_sup, as_of_utc=AS_OF
    )
    assert rep_sup["verdict"] == "blocked_merge_violation"
    assert "supplied_count_disagrees_with_derived" in rep_sup["refusals"]


def test_forgery_reseal_replay_label_trust_and_nosource_crosscheck() -> None:
    tgt = _target()
    bat_part = _batch([_upsert("Subject-1", "active", "b2")], refresh_mode="partial", declared_label="complete")
    rep_part = idm.evaluate_idempotent_merge(
        run_id="r-lbl", surface="portal_hub", node_id="n1", target=tgt, batch=bat_part, as_of_utc=AS_OF
    )
    assert rep_part["verdict"] == "merge_partial_incomplete"
    assert rep_part["claim_blocked"] is True
    assert rep_part["label_contradicts_shape"] is True

    # Missing seal -> IdempotentMergeFailure (never raw KeyError).
    noseal = copy.deepcopy(rep_part)
    del noseal["evaluation_seal"]
    with pytest.raises(idm.IdempotentMergeFailure):
        idm.export_idempotent_merge_kg_triples(noseal)

    # Cross-surface replay rejected.
    with pytest.raises(idm.IdempotentMergeFailure, match="replay_mismatch"):
        idm.verify_idempotent_merge(rep_part, surface="model_gateway")

    # Re-sealed verdict flip rejected with source re-derivation.
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "merge_applied_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["evaluation_seal"] = idm.compute_evaluation_seal(flip)
    with pytest.raises(idm.IdempotentMergeFailure, match="rederivation_mismatch"):
        idm.verify_idempotent_merge(
            flip, run_id="r-lbl", surface="portal_hub", node_id="n1", target=tgt, batch=bat_part, as_of_utc=AS_OF
        )
    with pytest.raises(idm.IdempotentMergeFailure, match="rederivation_mismatch"):
        idm.export_idempotent_merge_kg_triples(
            flip, verify_source={"run_id": "r-lbl", "surface": "portal_hub", "node_id": "n1", "target": tgt, "batch": bat_part, "as_of_utc": AS_OF}
        )

    # No-source KG export rejects re-sealed summary count inflation disagreeing with row_audits!
    flip_ns = copy.deepcopy(rep_part)
    flip_ns["denominator"]["inserted_count"] = 99
    flip_ns["evaluation_seal"] = idm.compute_evaluation_seal(flip_ns)
    with pytest.raises(idm.IdempotentMergeFailure, match="rederivation_mismatch"):
        idm.export_idempotent_merge_kg_triples(flip_ns)
    for fn in (idm.project_to_portal_hub, idm.project_to_model_gateway, idm.project_to_policy_compile):
        with pytest.raises(idm.IdempotentMergeFailure, match="rederivation_mismatch"):
            fn(flip_ns)

    # No-source verify & projections honestly labeled seal-and-shape-only.
    v_ns = idm.verify_idempotent_merge(rep_part)
    assert v_ns["verified"] is False
    assert v_ns["verification_mode"] == "unverifiable_no_source_records"
    for fn in (idm.project_to_portal_hub, idm.project_to_model_gateway, idm.project_to_policy_compile):
        p = fn(rep_part)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False
        assert p["absence_claimable"] is False

    # Favourable labels against partial/blocked/unknown shape are contradicted.
    for lbl in ("live", "gold", "exactly_once", "complete", "fresh"):
        bat_l = _batch([_upsert("Subject-1", "active", "b2")], refresh_mode="partial", declared_label=lbl)
        rep_l = idm.evaluate_idempotent_merge(
            run_id="r-l", surface="portal_hub", node_id="n1", target=tgt, batch=bat_l, as_of_utc=AS_OF
        )
        assert rep_l["label_contradicts_shape"] is True
        assert rep_l["verdict"] == "merge_partial_incomplete"

    # Whole-scope without denominator on empty-omission batch cannot complete.
    bat_wd = _batch(
        [
            _upsert("Subject-1", "active", "b2"),
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
        ],
        declared_scope="fleetwide",
        declared_total_keys=None,
    )
    rep_wd = idm.evaluate_idempotent_merge(
        run_id="r-wd", surface="portal_hub", node_id="n1", target=tgt, batch=bat_wd, as_of_utc=AS_OF
    )
    assert rep_wd["verdict"] == "unknown_incomplete"
    assert "whole_scope_missing_denominator" in rep_wd["reasons"]
    assert json.dumps(idm.DE_SCOPED_SURFACES)


def test_medallion4_item0_residuals_and_benign_controls() -> None:
    tgt = _target()

    # Residual 1: no-op must never outrank partial shape or denominator mismatch.
    # (a) unchanged-only subset batch (1 of 3 keys, 2 omitted preserved)
    bat_sub_nc = _batch([_upsert("Subject-1", "active", "b1")], refresh_mode="incremental")
    rep_sub_nc = idm.evaluate_idempotent_merge(
        run_id="r-r1a", surface="portal_hub", node_id="n1", target=tgt, batch=bat_sub_nc, as_of_utc=AS_OF
    )
    assert rep_sub_nc["verdict"] == "merge_partial_incomplete"
    assert rep_sub_nc["claim_blocked"] is True
    assert rep_sub_nc["partial"] is True
    assert rep_sub_nc["partial_batch"] is True
    assert rep_sub_nc["denominator"]["omitted_target_keys_preserved_count"] == 2

    # (b) tombstone-for-absent-key-only batch (3 omitted preserved)
    bat_tomb_abs = _batch([_delete("Subject-999", tombstone=True)], refresh_mode="incremental")
    rep_tomb_abs = idm.evaluate_idempotent_merge(
        run_id="r-r1b", surface="portal_hub", node_id="n1", target=tgt, batch=bat_tomb_abs, as_of_utc=AS_OF
    )
    assert rep_tomb_abs["verdict"] == "merge_partial_incomplete"
    assert rep_tomb_abs["claim_blocked"] is True
    assert rep_tomb_abs["partial"] is True
    assert rep_tomb_abs["denominator"]["tombstone_noop_count"] == 1
    assert rep_tomb_abs["denominator"]["omitted_target_keys_preserved_count"] == 3

    # (c) exact replay with declared_total_keys=99 mismatch
    full_rows = [
        _upsert("Subject-1", "active", "b1"),
        _upsert("Subject-2", "paused", "b2"),
        _upsert("Subject-3", "active", "b1"),
    ]
    bat_mism = _batch(full_rows, batch_id="batch-r1c", declared_total_keys=99)
    prior_mism = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-r1c",
        payload_digest=bat_mism["payload_digest"],
        target_digest_before=tgt["target_digest"],
        target_digest_after=tgt["target_digest"],
        applied_at_utc=T_TGT,
    )
    rep_mism = idm.evaluate_idempotent_merge(
        run_id="r-r1c", surface="portal_hub", node_id="n1", target=tgt, batch=bat_mism, prior_batches=[prior_mism], as_of_utc=AS_OF
    )
    assert rep_mism["verdict"] == "merge_partial_incomplete"
    assert rep_mism["claim_blocked"] is True
    assert rep_mism["partial"] is True
    assert "declared_total_keys_mismatch" in rep_mism["reasons"]

    # Forged re-sealed merge_no_op_verified with partial_batch=True is rejected by verifier.
    forged_noop = copy.deepcopy(rep_sub_nc)
    forged_noop["verdict"] = "merge_no_op_verified"
    forged_noop["claim_blocked"] = False
    forged_noop["partial"] = False
    forged_noop["evaluation_seal"] = idm.compute_evaluation_seal(forged_noop)
    with pytest.raises(idm.IdempotentMergeFailure, match="rederivation_mismatch"):
        idm.verify_idempotent_merge(forged_noop)

    # Benign control for Residual 1: full-coverage exact replay is still merge_no_op_verified.
    bat_ok_rep = _batch(full_rows, batch_id="batch-r1-ok", declared_total_keys=3)
    prior_ok_rep = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-r1-ok",
        payload_digest=bat_ok_rep["payload_digest"],
        target_digest_before=tgt["target_digest"],
        target_digest_after=tgt["target_digest"],
        applied_at_utc=T_TGT,
    )
    rep_ok_rep = idm.evaluate_idempotent_merge(
        run_id="r-r1-ok", surface="portal_hub", node_id="n1", target=tgt, batch=bat_ok_rep, prior_batches=[prior_ok_rep], as_of_utc=AS_OF
    )
    assert rep_ok_rep["verdict"] == "merge_no_op_verified"
    assert rep_ok_rep["claim_blocked"] is False
    assert rep_ok_rep["partial"] is False
    assert rep_ok_rep["no_new_snapshot"] is True

    # Residual 2: replay binding — wrong target_digest_after, future applied_at_utc, extra target row, metadata-mutated replay.
    prior_bad_dig = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-r1-ok",
        payload_digest=bat_ok_rep["payload_digest"],
        target_digest_before=tgt["target_digest"],
        target_digest_after="sha256:" + "0" * 64,
        applied_at_utc=T_TGT,
    )
    rep_r2a = idm.evaluate_idempotent_merge(
        run_id="r-r2a", surface="policy_compile", node_id="n1", target=tgt, batch=bat_ok_rep, prior_batches=[prior_bad_dig], as_of_utc=AS_OF
    )
    assert rep_r2a["verdict"] == "blocked_merge_violation"
    assert "replay_state_divergence_refused" in rep_r2a["refusals"]
    assert any("replay_target_digest_after_mismatch" in c for c in rep_r2a["contradictions"])

    prior_future = idm.build_prior_batch_record(
        dataset_id="ds-case-a",
        batch_id="batch-r1-ok",
        payload_digest=bat_ok_rep["payload_digest"],
        target_digest_before=tgt["target_digest"],
        target_digest_after=tgt["target_digest"],
        applied_at_utc="2099-01-01T00:00:00Z",
    )
    rep_r2b = idm.evaluate_idempotent_merge(
        run_id="r-r2b", surface="policy_compile", node_id="n1", target=tgt, batch=bat_ok_rep, prior_batches=[prior_future], as_of_utc=AS_OF
    )
    assert rep_r2b["verdict"] == "blocked_merge_violation"
    assert "replay_applied_at_future_refused" in rep_r2b["refusals"]
    assert any("prior_applied_at_future" in c for c in rep_r2b["contradictions"])

    tgt_extra = _target(
        rows=[
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-2"}, "values": {"state": "paused", "tier_band": "b2"}},
            {"key": {"subject_id": "Subject-3"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-EXTRA"}, "values": {"state": "active", "tier_band": "b1"}},
        ]
    )
    rep_r2c = idm.evaluate_idempotent_merge(
        run_id="r-r2c", surface="policy_compile", node_id="n1", target=tgt_extra, batch=bat_ok_rep, prior_batches=[prior_ok_rep], as_of_utc=AS_OF
    )
    assert rep_r2c["verdict"] == "blocked_merge_violation"
    assert "replay_state_divergence_refused" in rep_r2c["refusals"]

    # Metadata-mutated replay (declared_total_keys / declared_scope / declared_label changed).
    for kw in (
        {"declared_total_keys": 99},
        {"declared_scope": "fleetwide"},
        {"declared_label": "complete"},
    ):
        bat_meta = _batch(full_rows, batch_id="batch-r1-ok", **kw)
        assert bat_meta["payload_digest"] != bat_ok_rep["payload_digest"]
        rep_meta = idm.evaluate_idempotent_merge(
            run_id="r-r2d", surface="policy_compile", node_id="n1", target=tgt, batch=bat_meta, prior_batches=[prior_ok_rep], as_of_utc=AS_OF
        )
        assert rep_meta["verdict"] == "blocked_merge_violation"
        assert "mutated_replay_conflict_refused" in rep_meta["refusals"]

    # Residual 3: missing or null hash-column value must read unknown_incomplete, never merge_applied_verified.
    bat_miss_col = _batch(
        [
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active"}, "op": "upsert", "tombstone": False},
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
        ]
    )
    rep_mc = idm.evaluate_idempotent_merge(
        run_id="r-r3a", surface="portal_hub", node_id="n1", target=tgt, batch=bat_miss_col, as_of_utc=AS_OF
    )
    assert rep_mc["verdict"] == "unknown_incomplete"
    assert rep_mc["claim_blocked"] is True
    assert rep_mc["partial"] is True
    assert "missing_or_null_hash_column_value" in rep_mc["reasons"]
    assert any("missing_hash_column_value" in c for c in rep_mc["contradictions"])

    bat_null_col = _batch(
        [
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": None}, "op": "upsert", "tombstone": False},
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
        ]
    )
    rep_nc = idm.evaluate_idempotent_merge(
        run_id="r-r3b", surface="portal_hub", node_id="n1", target=tgt, batch=bat_null_col, as_of_utc=AS_OF
    )
    assert rep_nc["verdict"] == "unknown_incomplete"
    assert rep_nc["claim_blocked"] is True
    assert rep_nc["partial"] is True
    assert "missing_or_null_hash_column_value" in rep_nc["reasons"]
    assert any("null_hash_column_value" in c for c in rep_nc["contradictions"])

    # Benign control for Residual 3: all hash columns present applies cleanly.
    bat_all_h = _batch(
        [
            _upsert("Subject-1", "active", "b9"),
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
        ]
    )
    rep_all_h = idm.evaluate_idempotent_merge(
        run_id="r-r3-ok", surface="portal_hub", node_id="n1", target=tgt, batch=bat_all_h, as_of_utc=AS_OF
    )
    assert rep_all_h["verdict"] == "merge_applied_verified"
    assert rep_all_h["partial"] is False

    # Residual 4: refresh_mode=full with no denom and no scope -> unknown_incomplete; scope synonym "replace" on subset -> blocked & named.
    bat_full_nodenom = _batch(
        [
            _upsert("Subject-1", "active", "b2"),
            _upsert("Subject-2", "paused", "b2"),
            _upsert("Subject-3", "active", "b1"),
        ],
        refresh_mode="full",
        declared_scope=None,
        declared_total_keys=None,
    )
    rep_fnd = idm.evaluate_idempotent_merge(
        run_id="r-r4a", surface="portal_hub", node_id="n1", target=tgt, batch=bat_full_nodenom, as_of_utc=AS_OF
    )
    assert rep_fnd["verdict"] == "unknown_incomplete"
    assert "whole_scope_missing_denominator" in rep_fnd["reasons"]
    assert "whole_scope_missing_denominator" in rep_fnd["contradictions"]

    bat_replace_sub = _batch(
        [_upsert("Subject-1", "active", "b2")],
        refresh_mode="incremental",
        declared_scope="replace",
    )
    rep_rpl = idm.evaluate_idempotent_merge(
        run_id="r-r4b", surface="policy_compile", node_id="n1", target=tgt, batch=bat_replace_sub, as_of_utc=AS_OF
    )
    assert rep_rpl["verdict"] == "blocked_merge_violation"
    assert "subset_as_full_refresh_refused" in rep_rpl["refusals"]
    assert "subset_batch_presented_as_full_refresh" in rep_rpl["contradictions"]

    # Residual 5: identifier-shaped business keys refused and redacted across report, KG, and projections.
    for raw_key in ("user@srv01", "srv01.xyz", "/home/acct1/notes"):
        tgt_id = _target(rows=[{"key": {"subject_id": raw_key}, "values": {"state": "active", "tier_band": "b1"}}])
        bat_id = _batch([_upsert(raw_key, "active", "b2")])
        rep_id = idm.evaluate_idempotent_merge(
            run_id="r-r5", surface="portal_hub", node_id="n1", target=tgt_id, batch=bat_id, as_of_utc=AS_OF
        )
        assert rep_id["verdict"] == "blocked_merge_violation"
        assert "identifier_shaped_business_key_refused" in rep_id["refusals"]
        blob = json.dumps(rep_id)
        assert raw_key not in blob
        assert "MASKED_IDENTIFIER:" in rep_id["row_audits"][0]["key_token"]
        kg = idm.export_idempotent_merge_kg_triples(rep_id)
        assert raw_key not in json.dumps(kg)
        for fn in (idm.project_to_portal_hub, idm.project_to_model_gateway, idm.project_to_policy_compile):
            assert raw_key not in json.dumps(fn(rep_id))

    # Forged report with raw identifier surviving in row_audits.key_token fails verification.
    forged_id = copy.deepcopy(rep_all_h)
    forged_id["row_audits"][0]["key_token"] = '{"subject_id":"user@srv01"}'
    forged_id["evaluation_seal"] = idm.compute_evaluation_seal(forged_id)
    with pytest.raises(idm.IdempotentMergeFailure, match="unmasked_identifier_leak"):
        idm.verify_idempotent_merge(forged_id)
