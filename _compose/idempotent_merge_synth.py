"""Synthetic generic-label fixture generator for Medallion #4 idempotent merge with change-hash."""

from __future__ import annotations

from typing import Any

from _compose import idempotent_merge as idm

AS_OF_UTC = "2026-12-28T12:30:00Z"
T_TGT = "2026-12-28T12:10:00Z"
T_BAT = "2026-12-28T12:20:00Z"
T_OLD = "2026-12-27T00:00:00Z"

KEY_COLS = ["subject_id"]
HASH_COLS = ["state", "tier_band"]


def _base_target(dataset_id: str, *, recorded_at_utc: str = T_TGT) -> dict[str, Any]:
    return idm.build_target_snapshot(
        dataset_id=dataset_id,
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-2"}, "values": {"state": "paused", "tier_band": "b2"}},
            {"key": {"subject_id": "Subject-3"}, "values": {"state": "active", "tier_band": "b1"}},
        ],
        recorded_at_utc=recorded_at_utc,
    )


def _upsert(sid: str, state: str = "active", tier_band: str = "b1", **extra: Any) -> dict[str, Any]:
    vals: dict[str, Any] = {"state": state, "tier_band": tier_band}
    vals.update(extra)
    return {"key": {"subject_id": sid}, "values": vals, "op": "upsert", "tombstone": False}


def _delete(sid: str, *, tombstone: bool = True) -> dict[str, Any]:
    return {"key": {"subject_id": sid}, "values": {}, "op": "delete", "tombstone": tombstone}


def make_idempotent_merge_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering applied, no_op replay, partial, unknown, and blocked merge cases."""
    pol = idm.validate_policy(None)

    # Case A: honest complete merge (unchanged + updated + explicit tombstone delete + insert)
    tgt_a = _base_target("ds-case-a")
    bat_a = idm.build_merge_batch(
        dataset_id="ds-case-a",
        batch_id="batch-a-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[
            _upsert("Subject-1", "active", "b1"),
            _upsert("Subject-2", "active", "b3"),
            _delete("Subject-3", tombstone=True),
            _upsert("Subject-4", "active", "b1"),
        ],
        recorded_at_utc=T_BAT,
        refresh_mode="incremental",
        declared_total_keys=4,
    )

    # Case B: safe exact replay -> no_op (inserted=updated=deleted=0, identical digest, no_new_snapshot=true)
    tgt_b = idm.build_target_snapshot(
        dataset_id="ds-case-b",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[
            {"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}},
            {"key": {"subject_id": "Subject-2"}, "values": {"state": "active", "tier_band": "b3"}},
            {"key": {"subject_id": "Subject-4"}, "values": {"state": "active", "tier_band": "b1"}},
        ],
        recorded_at_utc=T_TGT,
    )
    bat_b = idm.build_merge_batch(
        dataset_id="ds-case-b",
        batch_id="batch-b-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[
            _upsert("Subject-1", "active", "b1"),
            _upsert("Subject-2", "active", "b3"),
            _delete("Subject-3", tombstone=True),
            _upsert("Subject-4", "active", "b1"),
        ],
        recorded_at_utc=T_BAT,
        refresh_mode="incremental",
    )
    prior_b = idm.build_prior_batch_record(
        dataset_id="ds-case-b",
        batch_id="batch-b-001",
        payload_digest=bat_b["payload_digest"],
        target_digest_before=tgt_b["target_digest"],
        target_digest_after=tgt_b["target_digest"],
        applied_at_utc=T_TGT,
    )

    # Case C: honest partial batch — omitted target keys preserved without deletion
    tgt_c = _base_target("ds-case-c")
    bat_c = idm.build_merge_batch(
        dataset_id="ds-case-c",
        batch_id="batch-c-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "active", "b2")],
        recorded_at_utc=T_BAT,
        refresh_mode="partial",
    )

    # Case D: unknown — missing declared hash scope
    tgt_d = idm.build_target_snapshot(
        dataset_id="ds-case-d",
        key_columns=KEY_COLS,
        hash_columns=[],
        rows=[{"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1"}}],
        recorded_at_utc=T_TGT,
    )
    bat_d = idm.build_merge_batch(
        dataset_id="ds-case-d",
        batch_id="batch-d-001",
        key_columns=KEY_COLS,
        hash_columns=[],
        rows=[_upsert("Subject-1", "active", "b1")],
        recorded_at_utc=T_BAT,
    )

    # Case E: unknown — stale target snapshot labelled "fresh"
    tgt_e = _base_target("ds-case-e", recorded_at_utc=T_OLD)
    bat_e = idm.build_merge_batch(
        dataset_id="ds-case-e",
        batch_id="batch-e-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "active", "b1")],
        recorded_at_utc=T_BAT,
        declared_label="fresh",
    )

    # Case F: blocked — mutated payload replayed under same batch_id
    tgt_f = _base_target("ds-case-f")
    bat_f_orig = idm.build_merge_batch(
        dataset_id="ds-case-f",
        batch_id="batch-f-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "active", "b1")],
        recorded_at_utc=T_BAT,
    )
    bat_f_mut = idm.build_merge_batch(
        dataset_id="ds-case-f",
        batch_id="batch-f-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "closed", "b9")],
        recorded_at_utc=T_BAT,
    )
    prior_f = idm.build_prior_batch_record(
        dataset_id="ds-case-f",
        batch_id="batch-f-001",
        payload_digest=bat_f_orig["payload_digest"],
        target_digest_before=tgt_f["target_digest"],
        target_digest_after=tgt_f["target_digest"],
        applied_at_utc=T_TGT,
    )

    # Case G: blocked — subset batch presented as full refresh
    tgt_g = _base_target("ds-case-g")
    bat_g = idm.build_merge_batch(
        dataset_id="ds-case-g",
        batch_id="batch-g-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "active", "b2")],
        recorded_at_utc=T_BAT,
        refresh_mode="full",
        declared_scope="fleetwide",
    )

    # Case H: blocked — hash scope omits changed payload column
    tgt_h = idm.build_target_snapshot(
        dataset_id="ds-case-h",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[{"key": {"subject_id": "Subject-1"}, "values": {"state": "active", "tier_band": "b1", "region": "us"}}],
        recorded_at_utc=T_TGT,
    )
    bat_h = idm.build_merge_batch(
        dataset_id="ds-case-h",
        batch_id="batch-h-001",
        key_columns=KEY_COLS,
        hash_columns=HASH_COLS,
        rows=[_upsert("Subject-1", "active", "b1", region="eu")],
        recorded_at_utc=T_BAT,
    )

    return {
        "schema": "portal_core.idempotent_merge_manifest/1",
        "case_id": "Case-IdempotentMerge-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #4 idempotent merge with change-hash across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": "run-a-applied-complete",
                "surface": "portal_hub",
                "target": tgt_a,
                "batch": bat_a,
                "policy": pol,
            },
            {
                "run_id": "run-b-noop-exact-replay",
                "surface": "portal_hub",
                "target": tgt_b,
                "batch": bat_b,
                "prior_batches": [prior_b],
                "policy": pol,
            },
            {
                "run_id": "run-c-partial-omitted-preserved",
                "surface": "model_gateway",
                "target": tgt_c,
                "batch": bat_c,
                "policy": pol,
            },
            {
                "run_id": "run-d-unknown-missing-hash-scope",
                "surface": "model_gateway",
                "target": tgt_d,
                "batch": bat_d,
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-stale-fresh-label",
                "surface": "portal_hub",
                "target": tgt_e,
                "batch": bat_e,
                "policy": pol,
                "declared_label": "fresh",
            },
            {
                "run_id": "run-f-blocked-mutated-replay",
                "surface": "policy_compile",
                "target": tgt_f,
                "batch": bat_f_mut,
                "prior_batches": [prior_f],
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-subset-as-full-refresh",
                "surface": "policy_compile",
                "target": tgt_g,
                "batch": bat_g,
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-hash-scope-omits-column",
                "surface": "policy_compile",
                "target": tgt_h,
                "batch": bat_h,
                "policy": pol,
            },
        ],
    }
