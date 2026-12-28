"""Synthetic generic-label fixture generator for Medallion #3 trust-tier promotion contract."""

from __future__ import annotations

from typing import Any

from _compose import trust_tier_promotion as ttp

AS_OF_UTC = "2026-12-28T12:00:00Z"
T_RAW = "2026-12-28T11:50:00Z"
T_VAL = "2026-12-28T11:55:00Z"
T_CON = "2026-12-28T11:58:00Z"

DIG_A_V1 = ttp.digest_text({"dataset": "ds-alpha", "version": 1})
DIG_A_V2 = ttp.digest_text({"dataset": "ds-alpha", "version": 2})
DIG_B_V1 = ttp.digest_text({"dataset": "ds-beta", "version": 1})
DIG_SCHEMA = ttp.digest_text({"columns": ["subject_id", "event_id", "state"]})
DIG_METRIC = ttp.digest_text({"metric": "subject_active_count", "expr": "count_distinct(subject_id)"})


def _raw(
    record_id: str,
    dataset_id: str,
    source_digest: str,
    *,
    rows_in: int = 100,
    rows_out: int = 100,
    source_file: str | None = "landing/case_a/batch_01.jsonl",
    ingested_at_utc: str | None = T_RAW,
    primitives_as_strings: bool | None = True,
    declared_tier: str = "raw",
    declared_label: str | None = None,
) -> dict[str, Any]:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier=declared_tier,
        source_digest=source_digest,
        batch_id="batch-001",
        transform_id="ingest-raw",
        transform_version="1.0.0",
        recorded_at_utc=T_RAW,
        parent_record_seal=None,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=0,
        rows_deduped=0,
        source_file=source_file,
        ingested_at_utc=ingested_at_utc,
        primitives_as_strings=primitives_as_strings,
        declared_label=declared_label,
    )


def _val(
    record_id: str,
    dataset_id: str,
    source_digest: str,
    parent_seal: str,
    *,
    rows_in: int = 100,
    rows_out: int = 90,
    rows_quarantined: int = 6,
    rows_deduped: int = 4,
    unique_key_count: int = 90,
) -> dict[str, Any]:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier="validated",
        source_digest=source_digest,
        batch_id="batch-001",
        transform_id="validate-silver",
        transform_version="1.0.0",
        recorded_at_utc=T_VAL,
        parent_record_seal=parent_seal,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=rows_quarantined,
        rows_deduped=rows_deduped,
        schema_typed=True,
        schema_digest=DIG_SCHEMA,
        dedupe_rule="subject_id+event_id",
        quarantine_accounted=True,
        unique_key_count=unique_key_count,
    )


def _con(
    record_id: str,
    dataset_id: str,
    source_digest: str,
    parent_seal: str,
    *,
    rows_in: int = 90,
    rows_out: int = 90,
    grain_keys: list[str] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier="consumption",
        source_digest=source_digest,
        batch_id="batch-001",
        transform_id="aggregate-gold",
        transform_version="1.0.0",
        recorded_at_utc=T_CON,
        parent_record_seal=parent_seal,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=0,
        rows_deduped=0,
        grain_keys=["subject_id"] if grain_keys is None else grain_keys,
        metric_definitions=[{"metric_id": "subject_active_count", "definition_digest": DIG_METRIC}],
        declared_label=declared_label,
    )


def make_trust_tier_promotion_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering complete, partial, unknown, and blocked trust-tier promotion cases."""
    pol = ttp.validate_policy(None)

    # Case A: honest complete raw -> validated -> consumption chain
    a_r = _raw("a-raw", "ds-case-a", DIG_A_V1)
    a_v = _val("a-val", "ds-case-a", DIG_A_V1, a_r["record_seal"])
    a_c = _con("a-con", "ds-case-a", DIG_A_V1, a_v["record_seal"])

    # Case B: partial — validated only (not yet promoted to consumption)
    b_r = _raw("b-raw", "ds-case-b", DIG_B_V1)
    b_v = _val("b-val", "ds-case-b", DIG_B_V1, b_r["record_seal"])

    # Case C: partial — complete chain but declared_total_datasets=3 with non-whole scope "catalog"
    c_r = _raw("c-raw", "ds-case-c", DIG_A_V1)
    c_v = _val("c-val", "ds-case-c", DIG_A_V1, c_r["record_seal"])
    c_c = _con("c-con", "ds-case-c", DIG_A_V1, c_v["record_seal"])

    # Case D: unknown — raw missing required lineage gates
    d_r = _raw("d-raw", "ds-case-d", DIG_A_V1, source_file=None, ingested_at_utc=None, primitives_as_strings=None)

    # Case E: unknown — upstream digest changed, invalidated to stale despite "gold" label
    e_r = _raw("e-raw", "ds-case-e", DIG_A_V1)
    e_v = _val("e-val", "ds-case-e", DIG_A_V1, e_r["record_seal"])
    e_c = _con("e-con", "ds-case-e", DIG_A_V1, e_v["record_seal"], declared_label="gold")

    # Case F: blocked — gold label on raw root lineage (tier skip refused)
    f_r = _raw("f-raw", "ds-case-f", DIG_A_V1, declared_tier="gold", declared_label="gold")

    # Case G: blocked — quarantined rows silently dropped from denominator
    g_r = _raw("g-raw", "ds-case-g", DIG_A_V1)
    g_v = _val("g-val", "ds-case-g", DIG_A_V1, g_r["record_seal"], rows_in=100, rows_out=90, rows_quarantined=0, rows_deduped=0)

    # Case H: blocked — consumption with undeclared grain_keys + fleet-wide subset claim
    h_r = _raw("h-raw", "ds-case-h", DIG_A_V1)
    h_v = _val("h-val", "ds-case-h", DIG_A_V1, h_r["record_seal"])
    h_c = _con("h-con", "ds-case-h", DIG_A_V1, h_v["record_seal"], grain_keys=[])

    return {
        "schema": "portal_core.trust_tier_promotion_manifest/1",
        "case_id": "Case-TrustTierPromotion-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for Medallion #3 trust-tier promotion contract (bronze/silver/gold) across portal_hub, model_gateway, and policy_compile.",
        "cases": [
            {
                "run_id": "run-a-complete-consumption",
                "surface": "portal_hub",
                "records": [a_r, a_v, a_c],
                "current_source_digests": {"ds-case-a": DIG_A_V1},
                "policy": pol,
                "declared_total_datasets": 1,
            },
            {
                "run_id": "run-b-partial-validated-only",
                "surface": "portal_hub",
                "records": [b_r, b_v],
                "current_source_digests": {"ds-case-b": DIG_B_V1},
                "policy": pol,
            },
            {
                "run_id": "run-c-partial-subset-catalog",
                "surface": "model_gateway",
                "records": [c_r, c_v, c_c],
                "current_source_digests": {"ds-case-c": DIG_A_V1},
                "policy": pol,
                "declared_total_datasets": 3,
                "declared_scope": "catalog",
            },
            {
                "run_id": "run-d-unknown-missing-gates",
                "surface": "model_gateway",
                "records": [d_r],
                "policy": pol,
            },
            {
                "run_id": "run-e-unknown-stale-upstream-gold-label",
                "surface": "portal_hub",
                "records": [e_r, e_v, e_c],
                "current_source_digests": {"ds-case-e": DIG_A_V2},
                "policy": pol,
                "declared_label": "gold",
            },
            {
                "run_id": "run-f-blocked-tier-skip-gold-on-raw",
                "surface": "policy_compile",
                "records": [f_r],
                "policy": pol,
            },
            {
                "run_id": "run-g-blocked-quarantine-dropped",
                "surface": "policy_compile",
                "records": [g_r, g_v],
                "policy": pol,
            },
            {
                "run_id": "run-h-blocked-missing-grain-subset-fleetwide",
                "surface": "policy_compile",
                "records": [h_r, h_v, h_c],
                "policy": pol,
                "declared_total_datasets": 3,
                "declared_scope": "fleet-wide",
            },
        ],
    }
