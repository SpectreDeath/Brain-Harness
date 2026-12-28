"""Core unit tests & full negative-test matrix for Medallion #3 trust-tier promotion contract."""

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

from _compose import trust_tier_promotion as ttp  # noqa: E402

AS_OF = "2026-12-28T12:00:00Z"
T_RAW = "2026-12-28T11:50:00Z"
T_VAL = "2026-12-28T11:55:00Z"
T_CON = "2026-12-28T11:58:00Z"
T_OLD = "2026-12-27T00:00:00Z"

SRC_DIG_A = ttp.digest_text({"dataset": "ds-alpha", "version": 1})
SRC_DIG_A2 = ttp.digest_text({"dataset": "ds-alpha", "version": 2})
SCHEMA_DIG = ttp.digest_text({"columns": ["subject_id", "event_id", "state"]})
METRIC_DIG = ttp.digest_text({"metric": "active_count", "expr": "count_distinct(subject_id)"})


def _raw_rec(
    record_id: str = "rec-raw-1",
    dataset_id: str = "ds-alpha",
    *,
    source_digest: str | None = SRC_DIG_A,
    rows_in: int | None = 100,
    rows_out: int | None = 100,
    rows_quarantined: int | None = 0,
    rows_deduped: int | None = 0,
    source_file: str | None = "landing/case_a/batch_01.jsonl",
    ingested_at_utc: str | None = T_RAW,
    primitives_as_strings: bool | None = True,
    transform_version: str | None = "1.0.0",
    declared_tier: str | None = "raw",
    claimed_tier: str | None = None,
    declared_label: str | None = None,
    recorded_at_utc: str | None = T_RAW,
    batch_id: str | None = "batch-001",
    transform_id: str | None = "ingest-raw",
) -> dict:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier=declared_tier,
        source_digest=source_digest,
        batch_id=batch_id,
        transform_id=transform_id,
        transform_version=transform_version,
        recorded_at_utc=recorded_at_utc,
        parent_record_seal=None,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=rows_quarantined,
        rows_deduped=rows_deduped,
        source_file=source_file,
        ingested_at_utc=ingested_at_utc,
        primitives_as_strings=primitives_as_strings,
        claimed_tier=claimed_tier,
        declared_label=declared_label,
    )


def _val_rec(
    parent_seal: str | None,
    record_id: str = "rec-val-1",
    dataset_id: str = "ds-alpha",
    *,
    source_digest: str | None = SRC_DIG_A,
    rows_in: int | None = 100,
    rows_out: int | None = 90,
    rows_quarantined: int | None = 6,
    rows_deduped: int | None = 4,
    schema_typed: bool | None = True,
    schema_digest: str | None = SCHEMA_DIG,
    dedupe_rule: str | None = "subject_id+event_id",
    quarantine_accounted: bool | None = True,
    unique_key_count: int | None = 90,
    transform_version: str | None = "1.0.0",
    declared_tier: str | None = "validated",
    claimed_tier: str | None = None,
    declared_label: str | None = None,
    recorded_at_utc: str | None = T_VAL,
    quarantine_dropped: bool = False,
) -> dict:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier=declared_tier,
        source_digest=source_digest,
        batch_id="batch-001",
        transform_id="validate-silver",
        transform_version=transform_version,
        recorded_at_utc=recorded_at_utc,
        parent_record_seal=parent_seal,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=rows_quarantined,
        rows_deduped=rows_deduped,
        schema_typed=schema_typed,
        schema_digest=schema_digest,
        dedupe_rule=dedupe_rule,
        quarantine_accounted=quarantine_accounted,
        unique_key_count=unique_key_count,
        quarantine_dropped=quarantine_dropped,
        claimed_tier=claimed_tier,
        declared_label=declared_label,
    )


def _con_rec(
    parent_seal: str | None,
    record_id: str = "rec-con-1",
    dataset_id: str = "ds-alpha",
    *,
    source_digest: str | None = SRC_DIG_A,
    rows_in: int | None = 90,
    rows_out: int | None = 90,
    rows_quarantined: int | None = 0,
    rows_deduped: int | None = 0,
    grain_keys: list[str] | None = None,
    metric_definitions: list[dict] | None = None,
    transform_version: str | None = "1.0.0",
    declared_tier: str | None = "consumption",
    claimed_tier: str | None = None,
    declared_label: str | None = None,
    recorded_at_utc: str | None = T_CON,
    quarantine_dropped: bool = False,
    consumption_denominator_includes_quarantined: bool = False,
) -> dict:
    return ttp.build_tier_record(
        record_id=record_id,
        dataset_id=dataset_id,
        declared_tier=declared_tier,
        source_digest=source_digest,
        batch_id="batch-001",
        transform_id="aggregate-gold",
        transform_version=transform_version,
        recorded_at_utc=recorded_at_utc,
        parent_record_seal=parent_seal,
        rows_in=rows_in,
        rows_out=rows_out,
        rows_quarantined=rows_quarantined,
        rows_deduped=rows_deduped,
        grain_keys=["subject_id"] if grain_keys is None else grain_keys,
        metric_definitions=[{"metric_id": "active_count", "definition_digest": METRIC_DIG}]
        if metric_definitions is None
        else metric_definitions,
        quarantine_dropped=quarantine_dropped,
        consumption_denominator_includes_quarantined=consumption_denominator_includes_quarantined,
        claimed_tier=claimed_tier,
        declared_label=declared_label,
    )


def _full_chain():
    r = _raw_rec()
    v = _val_rec(r["record_seal"])
    c = _con_rec(v["record_seal"])
    return [r, v, c]


def test_benign_complete_chain_shuffled_determinism_and_floor_bounds() -> None:
    recs = _full_chain()
    rep = ttp.evaluate_trust_tier_promotion(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A},
        as_of_utc=AS_OF,
        declared_total_datasets=1,
    )
    assert rep["verdict"] == "tier_promotion_complete_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["absence_claimable"] is False
    assert rep["fleet_wide_verified"] is False
    assert rep["live_connectors_executed"] is False
    assert rep["dataset_audits"][0]["highest_derived_tier"] == "consumption"
    assert rep["dataset_audits"][0]["quarantined_in_consumption_denominator"] is False
    assert rep["denominator"]["total_rows_quarantined"] == 6
    assert rep["denominator"]["total_rows_deduped"] == 4
    # Cumulative quarantined rows remain visible on consumption record lineage.
    con_audit = next(ra for ra in rep["record_audits"] if ra["record_id"] == "rec-con-1")
    assert con_audit["lineage_quarantined_total"] == 6

    # Shuffling input records yields identical verdict and seal.
    rng = random.Random(23)
    shuf = list(recs)
    rng.shuffle(shuf)
    rep2 = ttp.evaluate_trust_tier_promotion(
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        records=shuf,
        current_source_digests={"ds-alpha": SRC_DIG_A},
        as_of_utc=AS_OF,
        declared_total_datasets=1,
    )
    assert rep2["evaluation_seal"] == rep["evaluation_seal"]

    # Source-rederived verification succeeds.
    ver = ttp.verify_trust_tier_promotion(
        rep,
        run_id="run-ok-1",
        surface="portal_hub",
        node_id="node-a1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A},
        as_of_utc=AS_OF,
        declared_total_datasets=1,
    )
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Boundary values at policy floors accepted.
    pol_floor = {
        "schema": ttp.POLICY_SCHEMA,
        "max_datasets": 1,
        "max_records": 3,
        "max_rows_per_record": 100,
        "max_chain_depth": 3,
        "max_record_age_seconds": 600,
    }
    rep_fl = ttp.evaluate_trust_tier_promotion(
        run_id="run-fl",
        surface="policy_compile",
        node_id="node-a1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A},
        as_of_utc=AS_OF,
        policy=pol_floor,
    )
    assert rep_fl["verdict"] == "tier_promotion_complete_verified"
    assert ttp.validate_policy(None) == ttp.DEFAULT_POLICY


def test_missing_empty_null_at_every_level_never_fabricates_pass() -> None:
    rep_none = ttp.evaluate_trust_tier_promotion()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    rep_empty = ttp.evaluate_trust_tier_promotion(
        run_id="r-empty", surface="portal_hub", node_id="n1", records=[], as_of_utc=AS_OF
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["claim_blocked"] is True

    # Missing raw lineage fields -> unknown (never raw).
    r_bad = _raw_rec(source_file=None, ingested_at_utc=None, primitives_as_strings=None)
    rep_mr = ttp.evaluate_trust_tier_promotion(
        run_id="r-mr", surface="portal_hub", node_id="n1", records=[r_bad], as_of_utc=AS_OF
    )
    assert rep_mr["verdict"] == "unknown_incomplete"
    assert rep_mr["record_audits"][0]["derived_tier"] == "unknown"

    # Empty rows_in=0 -> unknown.
    r_zero = _raw_rec(rows_in=0, rows_out=0, rows_quarantined=0, rows_deduped=0)
    rep_rz = ttp.evaluate_trust_tier_promotion(
        run_id="r-rz", surface="portal_hub", node_id="n1", records=[r_zero], as_of_utc=AS_OF
    )
    assert rep_rz["verdict"] == "unknown_incomplete"
    assert rep_rz["record_audits"][0]["derived_tier"] == "unknown"


def test_strict_type_coercion_and_policy_bounds_rejected() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(ttp.TrustTierPromotionFailure):
            ttp.validate_policy({"allow_tier_skip": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -5, 10**400, "10"):
        with pytest.raises(ttp.TrustTierPromotionFailure):
            ttp.validate_policy({"max_datasets": bad})
    for bad in ("2026-12-28", "not-a-date", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(ttp.TrustTierPromotionFailure):
            ttp.parse_iso_utc(bad, "ts")
    with pytest.raises(ttp.TrustTierPromotionFailure, match="non_finite_constant"):
        ttp.strict_loads('{"x": NaN}')
    with pytest.raises(ttp.TrustTierPromotionFailure, match="duplicate_json_key"):
        ttp.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(ttp.TrustTierPromotionFailure, match="future_timestamp"):
        ttp.evaluate_trust_tier_promotion(
            run_id="r-fut", surface="portal_hub", node_id="n1", records=[], as_of_utc="2099-01-01T00:00:00Z"
        )
    with pytest.raises(ttp.TrustTierPromotionFailure, match="type_error"):
        _raw_rec(primitives_as_strings="false")  # type: ignore[arg-type]
    with pytest.raises(ttp.TrustTierPromotionFailure, match="type_error"):
        _raw_rec(rows_in=True)  # type: ignore[arg-type]
    with pytest.raises(ttp.TrustTierPromotionFailure, match="out_of_bounds"):
        _raw_rec(rows_in=10**400)


def test_tailored_abuse_tier_skip_quarantine_grain_version_stale_duplicates() -> None:
    # 1. Gold label on raw lineage -> tier skip blocked!
    r_gold = _raw_rec(declared_tier="gold", declared_label="gold")
    rep_g = ttp.evaluate_trust_tier_promotion(
        run_id="r-gold-raw", surface="portal_hub", node_id="n1", records=[r_gold], as_of_utc=AS_OF
    )
    assert rep_g["verdict"] == "blocked_tier_promotion_violation"
    assert "tier_skip_refused" in rep_g["refusals"]
    assert rep_g["record_audits"][0]["derived_tier"] == "unknown"
    assert rep_g["label_contradicts_shape"] is True

    # 2. Consumption record pointing directly at raw parent (skipping validated) -> tier skip blocked!
    r = _raw_rec()
    c_skip = _con_rec(r["record_seal"], rows_in=100, rows_out=100)
    rep_skip = ttp.evaluate_trust_tier_promotion(
        run_id="r-skip", surface="policy_compile", node_id="n1", records=[r, c_skip], as_of_utc=AS_OF
    )
    assert rep_skip["verdict"] == "blocked_tier_promotion_violation"
    assert rep_skip["denominator"]["tier_skip_count"] >= 1

    # 3. Quarantined rows dropped from denominator (unreconciled + upstream drop + explicit flag).
    v_unrec = _val_rec(r["record_seal"], rows_in=100, rows_out=90, rows_quarantined=0, rows_deduped=0)
    rep_unrec = ttp.evaluate_trust_tier_promotion(
        run_id="r-unrec", surface="portal_hub", node_id="n1", records=[r, v_unrec], as_of_utc=AS_OF
    )
    assert rep_unrec["verdict"] == "blocked_tier_promotion_violation"
    assert "denominator_reconciliation_refused" in rep_unrec["refusals"]

    v_ok = _val_rec(r["record_seal"])
    c_qdrop = _con_rec(v_ok["record_seal"], quarantine_dropped=True)
    rep_qd = ttp.evaluate_trust_tier_promotion(
        run_id="r-qd", surface="portal_hub", node_id="n1", records=[r, v_ok, c_qdrop], as_of_utc=AS_OF
    )
    assert rep_qd["verdict"] == "blocked_tier_promotion_violation"
    assert "quarantine_dropped_refused" in rep_qd["refusals"]

    # 4. Grain undeclared on consumption claim -> blocked!
    c_nograin = _con_rec(v_ok["record_seal"], grain_keys=[])
    rep_ng = ttp.evaluate_trust_tier_promotion(
        run_id="r-ng", surface="portal_hub", node_id="n1", records=[r, v_ok, c_nograin], as_of_utc=AS_OF
    )
    assert rep_ng["verdict"] == "blocked_tier_promotion_violation"
    assert "missing_grain_refused" in rep_ng["refusals"]

    # 5. Transform version missing on validated/consumption -> blocked!
    v_nover = _val_rec(r["record_seal"], transform_version=None)
    rep_nv = ttp.evaluate_trust_tier_promotion(
        run_id="r-nv", surface="portal_hub", node_id="n1", records=[r, v_nover], as_of_utc=AS_OF
    )
    assert rep_nv["verdict"] == "blocked_tier_promotion_violation"
    assert "missing_transform_version_refused" in rep_nv["refusals"]

    # 6. Stale upstream digest still labelled gold -> invalidated to stale & contradicted!
    recs = _full_chain()
    rep_st = ttp.evaluate_trust_tier_promotion(
        run_id="r-stale",
        surface="model_gateway",
        node_id="n1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A2},
        as_of_utc=AS_OF,
        declared_label="gold",
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["claim_blocked"] is True
    assert rep_st["dataset_audits"][0]["status"] == "stale_needs_repromotion"
    assert "upstream_source_digest_changed" in rep_st["reasons"]
    assert "repromotion_required" in rep_st["reasons"]
    assert rep_st["label_contradicts_shape"] is True

    # 7. Duplicate rows inflating validated count -> blocked!
    v_dup = _val_rec(r["record_seal"], rows_in=100, rows_out=95, rows_quarantined=5, rows_deduped=0, unique_key_count=80)
    rep_dup = ttp.evaluate_trust_tier_promotion(
        run_id="r-dup-inf", surface="policy_compile", node_id="n1", records=[r, v_dup], as_of_utc=AS_OF
    )
    assert rep_dup["verdict"] == "blocked_tier_promotion_violation"
    assert "duplicate_inflation_refused" in rep_dup["refusals"]


def test_denominator_subset_zero_and_forgery_reseal_replay() -> None:
    recs = _full_chain()

    # Declared total larger than present datasets reads partial regardless of scope label.
    for scope in (None, "catalog", "totality", "subtotal"):
        rep_sub = ttp.evaluate_trust_tier_promotion(
            run_id="r-sub",
            surface="portal_hub",
            node_id="n1",
            records=recs,
            as_of_utc=AS_OF,
            declared_total_datasets=3,
            declared_scope=scope,
        )
        assert rep_sub["verdict"] == "tier_promotion_partial_incomplete"
        assert rep_sub["claim_blocked"] is True
        assert rep_sub["all_declared_datasets_included"] is False

    # Whole/fleet scope on subset -> blocked!
    rep_ws = ttp.evaluate_trust_tier_promotion(
        run_id="r-ws",
        surface="portal_hub",
        node_id="n1",
        records=recs,
        as_of_utc=AS_OF,
        declared_total_datasets=3,
        declared_scope="fleet-wide",
    )
    assert rep_ws["verdict"] == "blocked_tier_promotion_violation"
    assert "subset_as_all_sources_refused" not in rep_ws["refusals"]
    assert "subset_as_all_datasets_refused" in rep_ws["refusals"]

    # declared_total_datasets=0 -> unknown_incomplete.
    rep_z = ttp.evaluate_trust_tier_promotion(
        run_id="r-zero", surface="portal_hub", node_id="n1", records=recs, as_of_utc=AS_OF, declared_total_datasets=0
    )
    assert rep_z["verdict"] == "unknown_incomplete"
    assert rep_z["all_declared_datasets_included"] is False

    # Missing seal -> TrustTierPromotionFailure (never raw KeyError).
    rep_ok = ttp.evaluate_trust_tier_promotion(
        run_id="r-ok", surface="portal_hub", node_id="n1", records=recs, as_of_utc=AS_OF
    )
    noseal = copy.deepcopy(rep_ok)
    del noseal["evaluation_seal"]
    with pytest.raises(ttp.TrustTierPromotionFailure):
        ttp.export_trust_tier_promotion_kg_triples(noseal)

    # Cross-surface replay rejected.
    with pytest.raises(ttp.TrustTierPromotionFailure, match="replay_mismatch"):
        ttp.verify_trust_tier_promotion(rep_ok, surface="model_gateway")

    # Post-seal edits & re-sealed verdict flip rejected.
    r_raw_only = _raw_rec()
    rep_part = ttp.evaluate_trust_tier_promotion(
        run_id="r-flip", surface="portal_hub", node_id="n1", records=[r_raw_only], as_of_utc=AS_OF
    )
    flip = copy.deepcopy(rep_part)
    flip["verdict"] = "tier_promotion_complete_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["dataset_audits"][0]["status"] = "consumption_verified"
    flip["dataset_audits"][0]["highest_derived_tier"] = "consumption"
    flip["denominator"]["consumption_dataset_count"] = 1
    flip["denominator"]["raw_only_dataset_count"] = 0
    flip["evaluation_seal"] = ttp.compute_evaluation_seal(flip)
    with pytest.raises(ttp.TrustTierPromotionFailure, match="rederivation_mismatch"):
        ttp.verify_trust_tier_promotion(
            flip, run_id="r-flip", surface="portal_hub", node_id="n1", records=[r_raw_only], as_of_utc=AS_OF
        )
    with pytest.raises(ttp.TrustTierPromotionFailure, match="rederivation_mismatch"):
        ttp.export_trust_tier_promotion_kg_triples(
            flip, verify_source={"run_id": "r-flip", "surface": "portal_hub", "node_id": "n1", "records": [r_raw_only], "as_of_utc": AS_OF}
        )

    # Policy floor flags and unknown keys block.
    for flag in ttp.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(ttp.TrustTierPromotionFailure, match="policy_floor_violation"):
            ttp.validate_policy({flag: True})
    for bad_key in ("skip_all", "trust_tier", "ignore_lineage"):
        with pytest.raises(ttp.TrustTierPromotionFailure, match="unknown_key"):
            ttp.validate_policy({bad_key: False})
    for surf in ttp.DE_SCOPED_SURFACES:
        with pytest.raises(ttp.TrustTierPromotionFailure, match="unsupported_surface"):
            ttp.evaluate_trust_tier_promotion(run_id="r", surface=surf, node_id="n", records=recs, as_of_utc=AS_OF)

    # No-source verify & projections honestly labeled seal-and-shape-only.
    v_ns = ttp.verify_trust_tier_promotion(rep_ok)
    assert v_ns["verified"] is False
    assert v_ns["verification_mode"] == "unverifiable_no_source_records"
    for fn in (ttp.project_to_portal_hub, ttp.project_to_model_gateway, ttp.project_to_policy_compile):
        p = fn(rep_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False
        assert p["absence_claimable"] is False
    assert json.dumps(ttp.DE_SCOPED_SURFACES)


def test_lineage_integrity_unsealed_duplicates_and_nosource_crosscheck() -> None:
    r = _raw_rec()

    # Unsealed record -> unknown_incomplete.
    r_uns = copy.deepcopy(r)
    r_uns["record_seal"] = None
    rep_uns = ttp.evaluate_trust_tier_promotion(
        run_id="r-uns", surface="portal_hub", node_id="n1", records=[r_uns], as_of_utc=AS_OF
    )
    assert rep_uns["verdict"] == "unknown_incomplete"
    assert rep_uns["denominator"]["unsealed_record_count"] == 1

    # Forged record seal -> raises forged_record_seal.
    r_fg = copy.deepcopy(r)
    r_fg["rows_out"] = 99
    with pytest.raises(ttp.TrustTierPromotionFailure, match="forged_record_seal"):
        ttp.evaluate_trust_tier_promotion(
            run_id="r-fg", surface="portal_hub", node_id="n1", records=[r_fg], as_of_utc=AS_OF
        )

    # Identical duplicate record counted & reads unknown_incomplete; conflicting duplicate raises.
    rep_dup = ttp.evaluate_trust_tier_promotion(
        run_id="r-dup", surface="portal_hub", node_id="n1", records=[r, copy.deepcopy(r)], as_of_utc=AS_OF
    )
    assert rep_dup["verdict"] == "unknown_incomplete"
    assert rep_dup["denominator"]["duplicate_record_count"] == 1

    r_conf = _raw_rec(rows_in=101, rows_out=101)
    with pytest.raises(ttp.TrustTierPromotionFailure, match="conflicting_duplicate_record"):
        ttp.evaluate_trust_tier_promotion(
            run_id="r-conf", surface="portal_hub", node_id="n1", records=[r, r_conf], as_of_utc=AS_OF
        )

    # Orphan / cross-dataset parent seal -> blocked.
    fake_seal = "ttprc:" + ("a" * 64)
    v_orphan = _val_rec(fake_seal)
    rep_orp = ttp.evaluate_trust_tier_promotion(
        run_id="r-orp", surface="portal_hub", node_id="n1", records=[v_orphan], as_of_utc=AS_OF
    )
    assert rep_orp["verdict"] == "blocked_tier_promotion_violation"
    assert "parent_record_missing_refused" in rep_orp["refusals"]

    r_other = _raw_rec(record_id="rec-raw-b", dataset_id="ds-beta")
    v_cross = _val_rec(r_other["record_seal"], record_id="rec-val-a", dataset_id="ds-alpha")
    rep_xd = ttp.evaluate_trust_tier_promotion(
        run_id="r-xd", surface="portal_hub", node_id="n1", records=[r_other, v_cross], as_of_utc=AS_OF
    )
    assert rep_xd["verdict"] == "blocked_tier_promotion_violation"
    assert "cross_dataset_parent_refused" in rep_xd["refusals"]

    # Supplied count mismatch -> blocked.
    r_sup = ttp.build_tier_record(
        record_id="rec-raw-sup",
        dataset_id="ds-alpha",
        declared_tier="raw",
        source_digest=SRC_DIG_A,
        batch_id="batch-001",
        transform_id="ingest-raw",
        transform_version="1.0.0",
        recorded_at_utc=T_RAW,
        parent_record_seal=None,
        rows_in=100,
        rows_out=100,
        rows_quarantined=0,
        rows_deduped=0,
        source_file="landing/case_a/b.jsonl",
        ingested_at_utc=T_RAW,
        primitives_as_strings=True,
        declared_rows_total=999,
    )
    rep_sup = ttp.evaluate_trust_tier_promotion(
        run_id="r-sup", surface="portal_hub", node_id="n1", records=[r_sup], as_of_utc=AS_OF
    )
    assert rep_sup["verdict"] == "blocked_tier_promotion_violation"
    assert "supplied_count_disagrees_with_rows" in rep_sup["refusals"]

    # No-source KG export rejects re-sealed summary flip that disagrees with per-item record_audits!
    rep_raw = ttp.evaluate_trust_tier_promotion(
        run_id="r-ns-flip", surface="portal_hub", node_id="n1", records=[r], as_of_utc=AS_OF
    )
    flip_ns = copy.deepcopy(rep_raw)
    flip_ns["verdict"] = "tier_promotion_complete_verified"
    flip_ns["claim_blocked"] = False
    flip_ns["partial"] = False
    flip_ns["dataset_audits"][0]["status"] = "consumption_verified"
    flip_ns["dataset_audits"][0]["highest_derived_tier"] = "consumption"
    flip_ns["denominator"]["consumption_dataset_count"] = 1
    flip_ns["denominator"]["raw_only_dataset_count"] = 0
    flip_ns["evaluation_seal"] = ttp.compute_evaluation_seal(flip_ns)
    with pytest.raises(ttp.TrustTierPromotionFailure, match="rederivation_mismatch"):
        ttp.export_trust_tier_promotion_kg_triples(flip_ns)
    for fn in (ttp.project_to_portal_hub, ttp.project_to_model_gateway, ttp.project_to_policy_compile):
        with pytest.raises(ttp.TrustTierPromotionFailure, match="rederivation_mismatch"):
            fn(flip_ns)

    # Favourable labels against raw-only lineage are contradicted by shape.
    for lbl in ("live", "gold", "exactly_once", "complete", "fresh"):
        rep_lbl = ttp.evaluate_trust_tier_promotion(
            run_id="r-lbl", surface="portal_hub", node_id="n1", records=[r], as_of_utc=AS_OF, declared_label=lbl
        )
        assert rep_lbl["verdict"] == "tier_promotion_partial_incomplete"
        assert rep_lbl["label_contradicts_shape"] is True

    # Unknown keys at record and metric_definition levels block.
    with pytest.raises(ttp.TrustTierPromotionFailure, match="unknown_key"):
        ttp.evaluate_trust_tier_promotion(
            run_id="r-uk", surface="portal_hub", node_id="n1", records=[dict(r, trust_me=True)], as_of_utc=AS_OF
        )
    with pytest.raises(ttp.TrustTierPromotionFailure, match="unknown_key"):
        _con_rec(
            _val_rec(r["record_seal"])["record_seal"],
            metric_definitions=[{"metric_id": "m1", "definition_digest": METRIC_DIG, "extra": 1}],
        )

    # Upstream dropped rows between validated -> consumption blocks.
    v_ok = _val_rec(r["record_seal"], rows_in=100, rows_out=90, rows_quarantined=6, rows_deduped=4)
    c_drop = _con_rec(v_ok["record_seal"], rows_in=80, rows_out=80)
    rep_drop = ttp.evaluate_trust_tier_promotion(
        run_id="r-updrop", surface="portal_hub", node_id="n1", records=[r, v_ok, c_drop], as_of_utc=AS_OF
    )
    assert rep_drop["verdict"] == "blocked_tier_promotion_violation"
    assert "quarantine_dropped_refused" in rep_drop["refusals"]

    # Null policy still rejects stale upstream.
    recs = _full_chain()
    rep_null = ttp.evaluate_trust_tier_promotion(
        run_id="r-nullp",
        surface="portal_hub",
        node_id="n1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A2},
        as_of_utc=AS_OF,
        policy=None,
    )
    assert rep_null["verdict"] == "unknown_incomplete"
    assert rep_null["is_stale"] is True


def test_medallion3_item0_denominator_lineage_gate_alias_and_minor_residuals() -> None:
    recs = _full_chain()

    # 1a. Whole-scope without declared_total_datasets must NOT complete.
    for sc in ("fleetwide", "fleet-wide", "all_datasets", "all"):
        rep_ws = ttp.evaluate_trust_tier_promotion(
            run_id="r-ws-nodenom",
            surface="portal_hub",
            node_id="n1",
            records=recs,
            current_source_digests={"ds-alpha": SRC_DIG_A},
            as_of_utc=AS_OF,
            declared_total_datasets=None,
            declared_scope=sc,
        )
        assert rep_ws["verdict"] == "unknown_incomplete", sc
        assert rep_ws["claim_blocked"] is True
        assert rep_ws["all_declared_datasets_included"] is False
        assert "whole_scope_missing_denominator" in rep_ws["reasons"]
        assert "whole_scope_missing_denominator" in rep_ws["contradictions"]

    # 1b. Inverse denominator mismatch: declared=1 with 2 datasets present must NOT complete.
    r2 = _raw_rec(record_id="rec-raw-2", dataset_id="ds-beta")
    v2 = _val_rec(r2["record_seal"], record_id="rec-val-2", dataset_id="ds-beta")
    c2 = _con_rec(v2["record_seal"], record_id="rec-con-2", dataset_id="ds-beta")
    rep_inv = ttp.evaluate_trust_tier_promotion(
        run_id="r-inv-denom",
        surface="portal_hub",
        node_id="n1",
        records=recs + [r2, v2, c2],
        as_of_utc=AS_OF,
        declared_total_datasets=1,
    )
    assert rep_inv["verdict"] == "blocked_tier_promotion_violation"
    assert rep_inv["claim_blocked"] is True
    assert rep_inv["all_declared_datasets_included"] is False
    assert "denominator_reconciliation_refused" in rep_inv["refusals"]

    # Benign control: declared=2 with 2 present still completes.
    rep_eq = ttp.evaluate_trust_tier_promotion(
        run_id="r-eq-denom",
        surface="portal_hub",
        node_id="n1",
        records=recs + [r2, v2, c2],
        as_of_utc=AS_OF,
        declared_total_datasets=2,
        declared_scope="fleetwide",
    )
    assert rep_eq["verdict"] == "tier_promotion_complete_verified"
    assert rep_eq["all_declared_datasets_included"] is True

    # 2a. Batch mismatch down the lineage chain blocked.
    r = _raw_rec(batch_id="batch-001")
    v_b = ttp.build_tier_record(
        record_id="rec-val-bm",
        dataset_id="ds-alpha",
        declared_tier="validated",
        source_digest=SRC_DIG_A,
        batch_id="batch-999",
        transform_id="validate-silver",
        transform_version="1.0.0",
        recorded_at_utc=T_VAL,
        parent_record_seal=r["record_seal"],
        rows_in=100,
        rows_out=90,
        rows_quarantined=6,
        rows_deduped=4,
        schema_typed=True,
        schema_digest=SCHEMA_DIG,
        dedupe_rule="subject_id+event_id",
        quarantine_accounted=True,
        unique_key_count=90,
    )
    rep_bm = ttp.evaluate_trust_tier_promotion(
        run_id="r-bm", surface="portal_hub", node_id="n1", records=[r, v_b], as_of_utc=AS_OF
    )
    assert rep_bm["verdict"] == "blocked_tier_promotion_violation"
    assert "lineage_batch_mismatch_refused" in rep_bm["refusals"]

    # 2b. Child recorded before parent blocked.
    v_early = _val_rec(r["record_seal"], recorded_at_utc="2026-12-28T11:40:00Z")
    rep_ce = ttp.evaluate_trust_tier_promotion(
        run_id="r-ce", surface="portal_hub", node_id="n1", records=[r, v_early], as_of_utc=AS_OF
    )
    assert rep_ce["verdict"] == "blocked_tier_promotion_violation"
    assert "lineage_timestamp_order_refused" in rep_ce["refusals"]

    # 2c. Ingested after recorded blocked.
    r_inv_ts = _raw_rec(ingested_at_utc="2026-12-28T11:55:00Z", recorded_at_utc="2026-12-28T11:50:00Z")
    rep_it = ttp.evaluate_trust_tier_promotion(
        run_id="r-it", surface="portal_hub", node_id="n1", records=[r_inv_ts], as_of_utc=AS_OF
    )
    assert rep_it["verdict"] == "blocked_tier_promotion_violation"
    assert "lineage_timestamp_order_refused" in rep_it["refusals"]

    # 3a. No-op / TODO dedupe rules downgrade (never validated/complete).
    for bad_rule in ("none", "skip", "TODO", "TBD", "placeholder", "no_dedupe", "bypass"):
        v_nr = _val_rec(r["record_seal"], dedupe_rule=bad_rule)
        rep_nr = ttp.evaluate_trust_tier_promotion(
            run_id="r-nr", surface="portal_hub", node_id="n1", records=[r, v_nr], as_of_utc=AS_OF
        )
        assert rep_nr["verdict"] == "unknown_incomplete", bad_rule
        assert rep_nr["record_audits"][1]["derived_tier"] == "unknown"
        assert "noop_dedupe_rule" in rep_nr["record_audits"][1]["flags"]

    # 3b. Absent unique_key_count on validated downgrades to unknown.
    v_nuk = _val_rec(r["record_seal"], unique_key_count=None)
    rep_nuk = ttp.evaluate_trust_tier_promotion(
        run_id="r-nuk", surface="portal_hub", node_id="n1", records=[r, v_nuk], as_of_utc=AS_OF
    )
    assert rep_nuk["verdict"] == "unknown_incomplete"
    assert "missing_unique_key_count" in rep_nuk["record_audits"][1]["flags"]

    # 3c. Consumption unique_key_count=1 with rows_out=90 blocked.
    v_ok = _val_rec(r["record_seal"])
    c_deg = ttp.build_tier_record(
        record_id="rec-con-deg",
        dataset_id="ds-alpha",
        declared_tier="consumption",
        source_digest=SRC_DIG_A,
        batch_id="batch-001",
        transform_id="aggregate-gold",
        transform_version="1.0.0",
        recorded_at_utc=T_CON,
        parent_record_seal=v_ok["record_seal"],
        rows_in=90,
        rows_out=90,
        rows_quarantined=0,
        rows_deduped=0,
        unique_key_count=1,
        grain_keys=["subject_id"],
        metric_definitions=[{"metric_id": "active_count", "definition_digest": METRIC_DIG}],
    )
    rep_deg = ttp.evaluate_trust_tier_promotion(
        run_id="r-deg", surface="portal_hub", node_id="n1", records=[r, v_ok, c_deg], as_of_utc=AS_OF
    )
    assert rep_deg["verdict"] == "blocked_tier_promotion_violation"
    assert "duplicate_inflation_refused" in rep_deg["refusals"]

    # 3d. Tier-alias variants face identical tier-skip gates.
    for alias in ("gold_tier", "gold-tier", "consumption-ready", "consumption_ready", "tier_gold", "silver_layer"):
        r_al = _raw_rec(declared_tier=alias)
        rep_al = ttp.evaluate_trust_tier_promotion(
            run_id="r-al", surface="portal_hub", node_id="n1", records=[r_al], as_of_utc=AS_OF
        )
        assert rep_al["verdict"] == "blocked_tier_promotion_violation", alias
        assert "tier_skip_refused" in rep_al["refusals"], alias

    # 4a. Extra branch / second consumption blocked (prevents silent double-counting).
    c_a = _con_rec(v_ok["record_seal"], record_id="rec-con-a")
    c_b = _con_rec(v_ok["record_seal"], record_id="rec-con-b")
    rep_br = ttp.evaluate_trust_tier_promotion(
        run_id="r-br", surface="portal_hub", node_id="n1", records=[r, v_ok, c_a, c_b], as_of_utc=AS_OF
    )
    assert rep_br["verdict"] == "blocked_tier_promotion_violation"
    assert "duplicate_branch_refused" in rep_br["refusals"]

    # 4b. Ghost current_source_digests entry downgrades to unknown_incomplete.
    rep_gh = ttp.evaluate_trust_tier_promotion(
        run_id="r-gh",
        surface="portal_hub",
        node_id="n1",
        records=recs,
        current_source_digests={"ds-alpha": SRC_DIG_A, "ds-ghost": SRC_DIG_A2},
        as_of_utc=AS_OF,
        declared_total_datasets=1,
    )
    assert rep_gh["verdict"] == "unknown_incomplete"
    assert "ghost_current_source_digest" in rep_gh["reasons"]

    # 4c. Identifier shapes in source_file refused and never leaked.
    for sf in ("landing/user@srv01/batch.jsonl", "landing/srv01.xyz/batch.jsonl", "/home/alice/batch.jsonl"):
        r_sf = _raw_rec(source_file=sf)
        rep_sf = ttp.evaluate_trust_tier_promotion(
            run_id="r-sf", surface="portal_hub", node_id="n1", records=[r_sf], as_of_utc=AS_OF
        )
        assert rep_sf["verdict"] == "blocked_tier_promotion_violation", sf
        assert "identifier_leak_refused" in rep_sf["refusals"], sf
        assert sf not in json.dumps(rep_sf)
