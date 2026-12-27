"""Core unit tests & full negative-test matrix for Pylibs #7 LOD aggregation honesty."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import lod_aggregation as la  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
STALE_T = "2026-12-19T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"


def _series(*, resolution: int = 10, x_origin: int = 0, captured_at_utc: str = T1, **extra: object) -> dict:
    return la.build_series_spec(
        series_id="series-case-a",
        x_unit="seconds",
        y_unit="ms",
        resolution=resolution,
        x_origin=x_origin,
        captured_at_utc=captured_at_utc,
        **extra,  # type: ignore[arg-type]
    )


def _sample_points() -> list[dict]:
    return [
        la.build_point(point_id="pt-1", x=0, y=10, captured_at_utc=T1, source_ref="src:b1#row=1"),
        la.build_point(point_id="pt-2", x=5, y=20, captured_at_utc=T1, source_ref="src:b1#row=2"),
        la.build_point(point_id="pt-3", x=9, y=30, captured_at_utc=T1, source_ref="src:b1#row=3"),
        la.build_point(point_id="pt-4", x=20, y=12.5, captured_at_utc=T1, source_ref="src:b1#row=4"),
        la.build_point(point_id="pt-5", x=25, y=17.5, captured_at_utc=T1, source_ref="src:b1#row=5"),
    ]


def test_benign_complete_deterministic_shuffled_and_gap_honesty() -> None:
    s = _series(resolution=10)
    pts = _sample_points()
    r1 = la.evaluate_lod_aggregation(
        run_id="r-ok-1",
        surface="knowledge_image",
        series=s,
        points=pts,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r1["verdict"] == "complete_aggregated"
    assert r1["partial"] is False
    assert r1["complete"] is True
    assert r1["claim_blocked"] is False
    assert r1["view_mode"] == "aggregated"
    assert r1["resolution"] == 10
    assert r1["empty_bucket_policy"] == "omitted_never_zero"
    assert r1["absence_claimable"] is False
    assert r1["absence_in_view_is_absence_in_data"] is False
    assert r1["fleet_wide_verified"] is False
    assert r1["extremes_preserved_verbatim"] is True

    # Bucket 1 (x in [10,20)) is absent from input -> omitted, never zero!
    assert [b["bucket_index"] for b in r1["buckets"]] == [0, 2]
    assert r1["denominator"]["empty_gap_bucket_count"] == 1
    assert r1["denominator"]["distinct_point_count"] == 5
    assert r1["denominator"]["total_input_point_count"] == 5
    assert r1["denominator"]["dropped_point_count"] == 0
    b0 = r1["buckets"][0]
    assert (b0["count"], b0["min_value"], b0["max_value"], b0["mean_value"]) == (3, 10, 30, 20.0)
    assert b0["min_provenance"]["point_id"] == "pt-1"
    assert b0["max_provenance"]["point_id"] == "pt-3"
    assert b0["absence_claimable"] is False
    assert r1["global_min"]["point_id"] == "pt-1"
    assert r1["global_max"]["point_id"] == "pt-3"

    # Shuffled input produces bit-for-bit identical buckets, verdict, and seal.
    shuffled = copy.deepcopy(pts)
    random.Random(42).shuffle(shuffled)
    r2 = la.evaluate_lod_aggregation(
        run_id="r-ok-1",
        surface="knowledge_image",
        series=s,
        points=shuffled,
        as_of_utc=AS_OF,
    )
    assert r2 == r1
    assert r2["evaluation_seal"] == r1["evaluation_seal"]

    # Source re-derivation verifies cleanly and passes through all projections + KG.
    v = la.verify_lod_aggregation(r1, run_id="r-ok-1", surface="knowledge_image", series=s, points=pts, as_of_utc=AS_OF)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    assert v["absence_claimable"] is False

    src = {"run_id": "r-ok-1", "surface": "knowledge_image", "series": s, "points": pts, "as_of_utc": AS_OF}
    kg = la.export_lod_aggregation_kg_triples(r1, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    assert any(t["predicate"] == "loda_view_mode" and t["object"] == "aggregated" for t in kg["triples"])
    assert any(t["predicate"] == "loda_resolution" and t["object"] == "10" for t in kg["triples"])
    assert any(t["predicate"] == "loda_absence_in_view_is_absence_in_data" and t["object"] == "false" for t in kg["triples"])

    # Honest boundary values at policy floors accepted.
    floor_pol = la.validate_policy({"max_points": 1, "max_buckets": 1, "max_record_age_seconds": 60, "min_resolution": 1})
    s_floor = _series(resolution=1, captured_at_utc="2026-12-27T11:59:00Z")
    p_floor = [la.build_point(point_id="p-f", x=0, y=0, captured_at_utc="2026-12-27T11:59:00Z", source_ref="src:f#1")]
    r_floor = la.evaluate_lod_aggregation(
        run_id="r-floor", surface="budget_ledger", series=s_floor, points=p_floor, as_of_utc=AS_OF, policy=floor_pol
    )
    assert r_floor["verdict"] == "complete_aggregated"


def test_outliers_extremes_never_averaged_away_and_policy_bounds() -> None:
    s = _series(resolution=10)
    pts = [
        la.build_point(point_id="p-n1", x=0, y=10, captured_at_utc=T1, source_ref="src:a#1"),
        la.build_point(point_id="p-n2", x=2, y=10, captured_at_utc=T1, source_ref="src:a#2"),
        la.build_point(point_id="p-spike", x=4, y=999, captured_at_utc=T1, source_ref="src:a#3", flagged=True, flag_reason="latency_spike"),
    ]
    r = la.evaluate_lod_aggregation(
        run_id="r-anom", surface="budget_ledger", series=s, points=pts, as_of_utc=AS_OF, declared_label="clean"
    )
    assert r["verdict"] == "partial_flagged_anomalies"
    assert r["complete"] is False
    assert r["claim_blocked"] is True
    assert r["label_contradicts_shape"] is True
    assert "favourable_label_clean_contradicts_partial_flagged_anomalies" in r["contradictions"]
    b0 = r["buckets"][0]
    assert b0["contains_flagged"] is True
    assert b0["flagged_count"] == 1
    assert b0["flagged_point_ids"] == ["p-spike"]
    assert b0["max_value"] == 999
    assert b0["max_provenance"]["point_id"] == "p-spike"
    assert b0["max_provenance"]["flagged"] is True
    assert b0["flagged_extremes"][0]["y"] == 999
    assert b0["flagged_extremes"][0]["anomaly_source"] == "point_flag"

    # Policy anomaly upper bound flags an unflagged outlier verbatim.
    pts_unflagged = [
        la.build_point(point_id="p-1", x=0, y=10, captured_at_utc=T1, source_ref="src:b#1"),
        la.build_point(point_id="p-2", x=1, y=500, captured_at_utc=T1, source_ref="src:b#2"),
    ]
    r_pb = la.evaluate_lod_aggregation(
        run_id="r-pb",
        surface="budget_ledger",
        series=s,
        points=pts_unflagged,
        as_of_utc=AS_OF,
        policy={"anomaly_upper_bound": 100},
    )
    assert r_pb["verdict"] == "partial_flagged_anomalies"
    assert r_pb["buckets"][0]["flagged_point_ids"] == ["p-2"]
    assert r_pb["buckets"][0]["flagged_extremes"][0]["anomaly_source"] == "policy_bound"


def test_missing_empty_null_and_duplicate_abuse() -> None:
    s = _series(resolution=10)
    # No input / empty collection / null points -> unknown_empty_series (never clean/zero).
    for kwargs in (
        {},
        {"run_id": "r-emp", "surface": "corpus_ingest", "series": s, "points": [], "as_of_utc": AS_OF},
        {"run_id": "r-null", "surface": "corpus_ingest", "series": s, "points": None, "as_of_utc": AS_OF},
    ):
        r = la.evaluate_lod_aggregation(**kwargs)  # type: ignore[arg-type]
        assert r["verdict"] == "unknown_empty_series"
        assert r["complete"] is False
        assert r["claim_blocked"] is True
        assert r["buckets"] == []
        assert r["global_min"] is None
        assert r["global_max"] is None
        assert r["absence_claimable"] is False

    # Missing series / unsealed series / unsealed point -> incomplete.
    pts = _sample_points()
    assert la.evaluate_lod_aggregation(run_id="r-ns", surface="corpus_ingest", series=None, points=pts, as_of_utc=AS_OF)["verdict"] == "incomplete"
    s_unsealed = dict(s)
    s_unsealed["series_seal"] = None
    assert la.evaluate_lod_aggregation(run_id="r-us", surface="corpus_ingest", series=s_unsealed, points=pts, as_of_utc=AS_OF)["verdict"] == "incomplete"
    pts_unsealed = copy.deepcopy(pts)
    pts_unsealed[0]["point_seal"] = None
    assert la.evaluate_lod_aggregation(run_id="r-up", surface="corpus_ingest", series=s, points=pts_unsealed, as_of_utc=AS_OF)["verdict"] == "incomplete"

    # Duplicate point_id does NOT inflate bucket count; denominator reconciles.
    dup_pts = [pts[0], copy.deepcopy(pts[0]), pts[1]]
    r_dup = la.evaluate_lod_aggregation(run_id="r-dup", surface="corpus_ingest", series=s, points=dup_pts, as_of_utc=AS_OF)
    assert r_dup["verdict"] == "partial_with_duplicates"
    assert r_dup["buckets"][0]["count"] == 2
    assert r_dup["buckets"][0]["duplicate_dropped_from_count"] == 1
    assert r_dup["buckets"][0]["raw_point_count"] == 3
    assert r_dup["denominator"]["distinct_point_count"] == 2
    assert r_dup["denominator"]["duplicate_point_count"] == 1
    assert r_dup["denominator"]["total_input_point_count"] == 3
    assert r_dup["denominator"]["dropped_point_count"] == 0

    # Conflicting duplicate point_id raises outright.
    bad_dup = [pts[0], la.build_point(point_id="pt-1", x=0, y=999, captured_at_utc=T1, source_ref="src:b1#row=1")]
    with pytest.raises(la.LodAggregationFailure, match="duplicate_point_conflict"):
        la.evaluate_lod_aggregation(run_id="r-cdup", surface="corpus_ingest", series=s, points=bad_dup, as_of_utc=AS_OF)


def test_type_coercion_and_policy_floors_and_strict_json() -> None:
    # Strict JSON rejects duplicate keys & NaN/Infinity.
    with pytest.raises(la.LodAggregationFailure, match="duplicate_json_key"):
        la.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(la.LodAggregationFailure, match="non_finite_json"):
        la.strict_loads('{"x": NaN}')
    with pytest.raises(la.LodAggregationFailure, match="non_finite_json"):
        la.strict_loads('{"x": Infinity}')

    # Type coercion traps on build_point & build_series_spec.
    for bad_y in ("10", "false", True, False, float("nan"), float("inf"), float("-inf"), 10**400, -10**400):
        with pytest.raises(la.LodAggregationFailure):
            la.build_point(point_id="p-bad", x=0, y=bad_y, captured_at_utc=T1, source_ref="src:x#1")  # type: ignore[arg-type]
    for bad_flag in ("false", "true", 1, 0, None):
        with pytest.raises(la.LodAggregationFailure):
            la.build_point(point_id="p-bf", x=0, y=1, captured_at_utc=T1, source_ref="src:x#1", flagged=bad_flag)  # type: ignore[arg-type]
    for bad_res in (0, -5, True, False, 1.5, "10", 10**400):
        with pytest.raises(la.LodAggregationFailure):
            _series(resolution=bad_res)  # type: ignore[arg-type]
    with pytest.raises(la.LodAggregationFailure):
        la.build_point(point_id=123, x=0, y=1, captured_at_utc=T1, source_ref="src:x#1")  # type: ignore[arg-type]
    with pytest.raises(la.LodAggregationFailure):
        la.build_point(point_id="p-ts", x=0, y=1, captured_at_utc=12345, source_ref="src:x#1")  # type: ignore[arg-type]

    # Policy flips, unknown keys, null fields, bad bounds.
    for flag in la.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(la.LodAggregationFailure, match="policy_floor_violation"):
            la.validate_policy({flag: True})
        with pytest.raises(la.LodAggregationFailure, match="null_policy_field"):
            la.validate_policy({flag: None})
        with pytest.raises(la.LodAggregationFailure, match="type_error"):
            la.validate_policy({flag: "false"})
    with pytest.raises(la.LodAggregationFailure, match="unknown_key"):
        la.validate_policy({"ignore_outliers": True})
    for bad_bound in (True, False, 0, -1, 1.5, "10", 10**400, None):
        with pytest.raises(la.LodAggregationFailure):
            la.validate_policy({"max_points": bad_bound})
    with pytest.raises(la.LodAggregationFailure, match="out_of_bounds"):
        la.validate_policy({"max_record_age_seconds": 31_536_000})
    with pytest.raises(la.LodAggregationFailure, match="out_of_bounds"):
        la.validate_policy({"anomaly_lower_bound": 50, "anomaly_upper_bound": 10})
    with pytest.raises(la.LodAggregationFailure, match="non_finite_value"):
        la.validate_policy({"anomaly_upper_bound": float("nan")})

    # Null policy equals bounded defaults (never weaker).
    assert la.validate_policy(None) == la.DEFAULT_POLICY


def test_scope_synonyms_labels_stale_future_forgery_and_replay() -> None:
    s = _series(resolution=10)
    pts = _sample_points()

    # Token-normalized scope synonyms (including concatenated compounds) blocked; controls do not false-positive.
    for sc in (
        "whole",
        "entire",
        "total",
        "full",
        "fleet",
        "entire_dataset",
        "entire-dataset",
        "Full Dataset",
        "global_view",
        "universe",
        "complete",
        "fleetwhole",
        "datasetwhole",
        "entirety",
        "wholeness",
    ):
        r = la.evaluate_lod_aggregation(run_id="r-sc", surface="knowledge_image", series=s, points=pts, as_of_utc=AS_OF, declared_scope=sc)
        assert r["verdict"] == "incomplete", f"scope={sc!r}"
        assert r["claim_blocked"] is True
        assert r["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r["contradictions"]
    for benign_sc in ("totality", "subtotal", "fulfillment", "subset_sample", "subset_view", "sample_window"):
        r_ok = la.evaluate_lod_aggregation(run_id="r-ok-sc", surface="knowledge_image", series=s, points=pts, as_of_utc=AS_OF, declared_scope=benign_sc)
        assert r_ok["verdict"] == "complete_aggregated"

    # Stale & future timestamps.
    s_stale = _series(resolution=10, captured_at_utc=STALE_T)
    assert la.evaluate_lod_aggregation(run_id="r-st", surface="knowledge_image", series=s_stale, points=pts, as_of_utc=AS_OF)["verdict"] == "stale_record"
    with pytest.raises(la.LodAggregationFailure, match="future_timestamp"):
        la.evaluate_lod_aggregation(run_id="r-fut", surface="knowledge_image", series=s, points=pts, as_of_utc=FUTURE_AS_OF)
    s_fut = _series(resolution=10, captured_at_utc=FUTURE_T)
    with pytest.raises(la.LodAggregationFailure, match="future_timestamp"):
        la.evaluate_lod_aggregation(run_id="r-fut-s", surface="knowledge_image", series=s_fut, points=pts, as_of_utc=AS_OF)

    # Missing seal raises LodAggregationFailure (never raw KeyError).
    with pytest.raises(la.LodAggregationFailure, match="missing_report_fields"):
        la.export_lod_aggregation_kg_triples({"run_id": "missing"})

    # No-source verify reports unknown/unverifiable; projections declare seal-only.
    r_ok = la.evaluate_lod_aggregation(run_id="r-base", surface="knowledge_image", series=s, points=pts, as_of_utc=AS_OF)
    assert la.verify_lod_aggregation(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for proj_fn in (la.project_to_knowledge_image, la.project_to_budget_ledger, la.project_to_corpus_ingest):
        assert proj_fn(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # Cross-surface replay rejected.
    with pytest.raises(la.LodAggregationFailure, match="replay_mismatch"):
        la.verify_lod_aggregation(r_ok, surface="budget_ledger")

    # Post-seal edit rejected.
    edited = copy.deepcopy(r_ok)
    edited["resolution"] = 5
    with pytest.raises(la.LodAggregationFailure, match="forged_evaluation_seal"):
        la.verify_lod_aggregation(edited)

    # Tailored & generic re-sealed forgeries rejected across ALL no-source surfaces!
    def _avg_extreme(r: dict) -> None:
        r["buckets"][0]["max_value"] = r["buckets"][0]["mean_value"]

    def _empty_bucket_zero(r: dict) -> None:
        eb = copy.deepcopy(r["buckets"][0])
        eb.update({"bucket_index": 1, "bucket_start": 10, "bucket_end": 20, "count": 0, "raw_point_count": 0, "point_ids": [], "min_value": 0, "max_value": 0, "mean_value": 0})
        r["buckets"].insert(1, eb)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"absence_in_view_is_absence_in_data": True}),
        lambda r: r.update({"view_mode": "raw"}),
        lambda r: r.update({"resolution": None}),
        lambda r: r.update({"empty_bucket_policy": "zero_fill"}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"limitations": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"distinct_point_count": 999}),
        lambda r: r["denominator"].update({"dropped_point_count": 1}),
        lambda r: r["buckets"][0].update({"count": 99}),
        _avg_extreme,
        _empty_bucket_zero,
        lambda r: r.update({"global_max": {"point_id": "pt-1", "x": 0, "y": 10, "source_ref": "src:b1#row=1", "point_seal": pts[0]["point_seal"], "flagged": False}}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = la.compute_evaluation_seal(forged)
        for fn in (
            la.verify_lod_aggregation,
            la.export_lod_aggregation_kg_triples,
            la.project_to_knowledge_image,
            la.project_to_budget_ledger,
            la.project_to_corpus_ingest,
        ):
            with pytest.raises(la.LodAggregationFailure):
                fn(forged)

    # Flagged point hidden in bucket / verdict flipped / label contradiction dropped via re-seal.
    pts_flag = [
        la.build_point(point_id="p-n1", x=0, y=10, captured_at_utc=T1, source_ref="src:f#1"),
        la.build_point(point_id="p-sp", x=1, y=900, captured_at_utc=T1, source_ref="src:f#2", flagged=True, flag_reason="spike"),
    ]
    r_fl = la.evaluate_lod_aggregation(
        run_id="r-fl", surface="budget_ledger", series=s, points=pts_flag, as_of_utc=AS_OF, declared_label="clean"
    )
    for mut in (
        lambda r: (
            r["buckets"][0].update({"contains_flagged": False, "flagged_count": 0, "flagged_point_ids": [], "flagged_extremes": []}),
            r["buckets"][0]["max_provenance"].update({"flagged": False}),
            r["global_max"].update({"flagged": False}),
            r.update({"flagged_point_ids": [], "flagged_bucket_indices": [], "verdict": "complete_aggregated", "partial": False, "complete": True, "claim_blocked": False, "contradictions": [], "label_contradicts_shape": False}),
            r["denominator"].update({"flagged_point_count": 0, "flagged_bucket_count": 0}),
        ),
        lambda r: r.update({"contradictions": [], "label_contradicts_shape": False}),
    ):
        forged_fl = copy.deepcopy(r_fl)
        mut(forged_fl)
        forged_fl["evaluation_seal"] = la.compute_evaluation_seal(forged_fl)
        # Source re-derivation rejects even a completely internally-consistent re-seal!
        with pytest.raises(la.LodAggregationFailure, match="rederivation_mismatch"):
            la.verify_lod_aggregation(
                forged_fl, run_id="r-fl", surface="budget_ledger", series=s, points=pts_flag, as_of_utc=AS_OF, declared_label="clean"
            )
    # No-source rejects dropped label contradiction directly!
    r_drop_c = copy.deepcopy(r_fl)
    r_drop_c.update({"contradictions": [], "label_contradicts_shape": False})
    r_drop_c["evaluation_seal"] = la.compute_evaluation_seal(r_drop_c)
    with pytest.raises(la.LodAggregationFailure, match="dropped label contradiction"):
        la.project_to_budget_ledger(r_drop_c)

    # Forged partial_flagged -> hide flag without updating bucket/extremes fails no-source too!
    r_hide = copy.deepcopy(r_fl)
    r_hide["buckets"][0].update({"contains_flagged": False, "flagged_count": 0, "flagged_point_ids": [], "flagged_extremes": []})
    r_hide["evaluation_seal"] = la.compute_evaluation_seal(r_hide)
    with pytest.raises(la.LodAggregationFailure):
        la.export_lod_aggregation_kg_triples(r_hide)

    # CARD parity across both copies!
    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.lod_aggregation",
        "partial_flagged_anomalies",
        "unknown_empty_series",
        "live_xy_gpu_renderer",
        "live_webgl_canvas_pipeline",
        "live_dataframe_engine",
        "live_dashboard_streaming_socket",
    ):
        assert marker in c_a


def test_no_source_bucket_mean_forge_and_optimal_label_residuals() -> None:
    s = _series(resolution=10)
    pts = _sample_points()
    r_ok = la.evaluate_lod_aggregation(run_id="r-mean-ok", surface="knowledge_image", series=s, points=pts, as_of_utc=AS_OF)
    src = {"run_id": "r-mean-ok", "surface": "knowledge_image", "series": s, "points": pts, "as_of_utc": AS_OF}

    # 1. Forged mean outside [min, max] raises outright (no-source & source).
    forged_oob = copy.deepcopy(r_ok)
    forged_oob["buckets"][0]["mean_value"] = 99.0
    forged_oob["evaluation_seal"] = la.compute_evaluation_seal(forged_oob)
    with pytest.raises(la.LodAggregationFailure, match="outside \\[min_value, max_value\\]"):
        la.export_lod_aggregation_kg_triples(forged_oob)

    # 2. Forged mean inside [min, max] but outside mathematically feasible range for count=3 (min=10, max=30 -> [16.666667, 23.333333]).
    forged_infeas = copy.deepcopy(r_ok)
    forged_infeas["buckets"][0]["mean_value"] = 12.0
    forged_infeas["evaluation_seal"] = la.compute_evaluation_seal(forged_infeas)
    with pytest.raises(la.LodAggregationFailure, match="feasible range"):
        la.export_lod_aggregation_kg_triples(forged_infeas)

    # 3. Forged two-point bucket mean (bucket 1 has pts [12.5, 17.5], true mean=15.0) raises no-source.
    forged_b2 = copy.deepcopy(r_ok)
    forged_b2["buckets"][1]["mean_value"] = 16.0
    forged_b2["evaluation_seal"] = la.compute_evaluation_seal(forged_b2)
    with pytest.raises(la.LodAggregationFailure, match="two-point bucket.mean_value"):
        la.export_lod_aggregation_kg_triples(forged_b2)

    # 4. Forged three-point bucket mean INSIDE feasible range (22.0 instead of 20.0), re-sealed:
    #    - Source verification rejects outright.
    #    - No-source KG export MUST NOT project 22.0; marks unknown/unverified seal-only.
    #    - No-source projections mark bucket_means_verified=False and seal-only mode.
    forged_in = copy.deepcopy(r_ok)
    forged_in["buckets"][0]["mean_value"] = 22.0
    forged_in["evaluation_seal"] = la.compute_evaluation_seal(forged_in)
    with pytest.raises(la.LodAggregationFailure, match="rederivation_mismatch"):
        la.export_lod_aggregation_kg_triples(forged_in, verify_source=src)

    kg_nosrc = la.export_lod_aggregation_kg_triples(forged_in)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    b0_subj = "lod_agg:r-mean-ok:bucket:0"
    b0_mean = [t["object"] for t in kg_nosrc["triples"] if t["subject"] == b0_subj and t["predicate"] == "loda_bucket_mean_value"]
    b0_mver = [t["object"] for t in kg_nosrc["triples"] if t["subject"] == b0_subj and t["predicate"] == "loda_bucket_mean_verification"]
    assert b0_mean == ["unknown_unverified_no_source"]
    assert b0_mver == ["unverified_seal_only_no_source"]
    # Two-point bucket (bucket 2) is exact from extremes.
    b2_subj = "lod_agg:r-mean-ok:bucket:2"
    b2_mean = [t["object"] for t in kg_nosrc["triples"] if t["subject"] == b2_subj and t["predicate"] == "loda_bucket_mean_value"]
    b2_mver = [t["object"] for t in kg_nosrc["triples"] if t["subject"] == b2_subj and t["predicate"] == "loda_bucket_mean_verification"]
    assert b2_mean == ["15.0"]
    assert b2_mver == ["rederived_from_exact_extremes"]

    for proj_fn in (la.project_to_knowledge_image, la.project_to_budget_ledger, la.project_to_corpus_ingest):
        proj = proj_fn(forged_in)
        assert proj["bucket_means_verified"] is False
        assert proj["mean_verification_mode"] == "unverified_seal_only_no_source"
        proj_src = proj_fn(r_ok, verify_source=src)
        assert proj_src["bucket_means_verified"] is True
        assert proj_src["mean_verification_mode"] == "source_rederived"

    # 5. Favourable label "optimal!" on flagged series is contradicted; verdict stays partial_flagged_anomalies.
    pts_flag = [
        la.build_point(point_id="p-n1", x=0, y=10, captured_at_utc=T1, source_ref="src:opt#1"),
        la.build_point(point_id="p-sp", x=1, y=900, captured_at_utc=T1, source_ref="src:opt#2", flagged=True, flag_reason="spike"),
    ]
    r_opt = la.evaluate_lod_aggregation(
        run_id="r-opt", surface="budget_ledger", series=s, points=pts_flag, as_of_utc=AS_OF, declared_label="optimal!"
    )
    assert r_opt["verdict"] == "partial_flagged_anomalies"
    assert r_opt["claim_blocked"] is True
    assert r_opt["label_contradicts_shape"] is True
    assert "favourable_label_optimal_contradicts_partial_flagged_anomalies" in r_opt["contradictions"]
