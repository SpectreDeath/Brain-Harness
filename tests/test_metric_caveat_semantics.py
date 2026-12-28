"""Core unit tests, full negative-test matrix, and completeness-shape probes for Medallion #7 metric caveat semantics."""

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

from _compose import metric_caveat_semantics as mcs  # noqa: E402

AS_OF = "2026-12-28T14:40:00Z"
T0 = "2026-12-28T13:00:00Z"
T1 = "2026-12-28T13:05:00Z"
T2 = "2026-12-28T13:10:00Z"
T_OLD = "2026-12-20T00:00:00Z"
W_START = "2026-01-01T00:00:00Z"
W_END = "2026-12-31T23:59:59Z"
W_OBS_S = "2026-06-01T00:00:00Z"
W_OBS_E = "2026-06-30T23:59:59Z"
W_OUT_S = "2025-01-01T00:00:00Z"
W_OUT_E = "2025-06-01T00:00:00Z"


def _std_def(
    def_id: str = "def-a1",
    *,
    metric_name: str = "reliability_pct",
    formula_spec: str = "known_completed / total_events",
    grain: str = "subject_season",
    regime_id: str = "regime-modern",
    valid_from_utc: str | None = W_START,
    valid_to_utc: str | None = W_END,
    max_unknown_share_bps: int | None = 2_000,
    required_caveat_ids: tuple[str, ...] = ("cav-a1",),
    definition_digest: str | None = None,
    nulling_rule_label: str | None = None,
    regime_rule_label: str | None = None,
    recorded_at_utc: str = T0,
) -> dict:
    return mcs.build_definition_record(
        definition_id=def_id,
        metric_name=metric_name,
        formula_spec=formula_spec,
        grain=grain,
        numerator_label="completed_events",
        denominator_label="total_events",
        regime_id=regime_id,
        valid_from_utc=valid_from_utc,
        valid_to_utc=valid_to_utc,
        max_unknown_share_bps=max_unknown_share_bps,
        required_caveat_ids=required_caveat_ids,
        definition_digest=definition_digest,
        nulling_rule_label=nulling_rule_label,
        regime_rule_label=regime_rule_label,
        recorded_at_utc=recorded_at_utc,
    )


def _std_cav(
    defn: dict,
    cav_id: str = "cav-a1",
    *,
    caveat_kind: str = "unknown_cause_nulling",
    caveat_text: str | None = "Null when unknown cause share exceeds 20 percent of total events.",
    severity: str = "mandatory",
    metric_name: str | None = None,
    definition_id: str | None = None,
    definition_digest: str | None = None,
    regime_id: str | None = None,
    recorded_at_utc: str = T1,
) -> dict:
    return mcs.build_caveat_record(
        caveat_id=cav_id,
        metric_name=defn["metric_name"] if metric_name is None else metric_name,
        definition_id=defn["definition_id"] if definition_id is None else definition_id,
        definition_digest=defn["definition_digest"] if definition_digest is None else definition_digest,
        regime_id=defn["regime_id"] if regime_id is None else regime_id,
        caveat_kind=caveat_kind,
        caveat_text=caveat_text,
        severity=severity,
        recorded_at_utc=recorded_at_utc,
    )


def _std_obs(
    defn: dict,
    obs_id: str = "obs-a1",
    *,
    raw_value: int | None = 8000,
    value_scale: int = 100,
    value_unit: str = "pct",
    value_present: bool = True,
    known_count: int | None = 80,
    unknown_cause_count: int | None = 20,
    denominator_count: int | None = 100,
    claimed_unknown_share_bps: int | None = 2_000,
    computed_over_known_only: bool = False,
    caveat_ids: tuple[str, ...] = ("cav-a1",),
    caveat_stripped: bool = False,
    ws: str | None = W_OBS_S,
    we: str | None = W_OBS_E,
    declared_total_rows: int | None = 100,
    declared_scope: str | None = "all_rows",
    declared_label: str | None = None,
    recorded_at_utc: str = T2,
) -> dict:
    return mcs.build_observation_record(
        observation_id=obs_id,
        metric_name=defn["metric_name"],
        definition_id=defn["definition_id"],
        definition_digest=defn["definition_digest"],
        regime_id=defn["regime_id"],
        grain=defn["grain"],
        observed_window_start_utc=ws,
        observed_window_end_utc=we,
        value_present=value_present,
        raw_value=raw_value,
        value_scale=value_scale,
        value_unit=value_unit,
        known_count=known_count,
        unknown_cause_count=unknown_cause_count,
        denominator_count=denominator_count,
        claimed_unknown_share_bps=claimed_unknown_share_bps,
        computed_over_known_only=computed_over_known_only,
        caveat_ids=caveat_ids,
        caveat_stripped=caveat_stripped,
        declared_total_rows=declared_total_rows,
        declared_scope=declared_scope,
        declared_label=declared_label,
        recorded_at_utc=recorded_at_utc,
    )


def test_benign_threshold_boundary_nulled_honest_shuffle_and_floors() -> None:
    d = _std_def()
    c = _std_cav(d)
    # Exact boundary: 20/100 = 2000 bps == threshold => kept with caveat inseparable.
    o_keep = _std_obs(d, known_count=80, unknown_cause_count=20, denominator_count=100, claimed_unknown_share_bps=2000)
    rep = mcs.evaluate_metric_caveat_semantics(
        run_id="r-keep", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_keep], as_of_utc=AS_OF,
        declared_scope="catalog", declared_total_metrics=1,
    )
    assert rep["verdict"] == "metric_caveated_verified"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["absence_claimable"] is False
    oa = rep["observation_audits"][0]
    assert oa["effective_value"] == 8000
    assert oa["value_nulled"] is False
    assert oa["derived_unknown_share_bps"] == 2000
    assert len(oa["attached_caveats"]) == 1
    assert oa["attached_caveats"][0]["caveat_text"] == c["caveat_text"]

    # Source-rederived verification succeeds.
    ver = mcs.verify_metric_caveat_semantics(
        rep, run_id="r-keep", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_keep], as_of_utc=AS_OF,
    )
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled multi-metric input yields identical seal.
    d2 = _std_def("def-b1", metric_name="podium_count", formula_spec="count(rank<=3)", required_caveat_ids=("cav-b1",))
    c2 = _std_cav(d2, "cav-b1", caveat_kind="definition_scope", caveat_text="Includes sprint exclusions per season rules.")
    o2 = _std_obs(d2, "obs-b1", raw_value=4, value_scale=1, value_unit="count", known_count=100, unknown_cause_count=0, denominator_count=100, claimed_unknown_share_bps=0, caveat_ids=("cav-b1",))
    r1 = mcs.evaluate_metric_caveat_semantics(
        run_id="r-shuf", surface="portal_hub", node_id="n1",
        definitions=[d, d2], caveats=[c, c2], observations=[o_keep, o2], as_of_utc=AS_OF,
    )
    defs_s, cavs_s, obs_s = [d2, d], [c2, c], [o2, o_keep]
    random.Random(7).shuffle(defs_s)
    random.Random(11).shuffle(cavs_s)
    random.Random(13).shuffle(obs_s)
    r2 = mcs.evaluate_metric_caveat_semantics(
        run_id="r-shuf", surface="portal_hub", node_id="n1",
        definitions=defs_s, caveats=cavs_s, observations=obs_s, as_of_utc=AS_OF,
    )
    assert r1["evaluation_seal"] == r2["evaluation_seal"]

    # Over threshold: 21/100 = 2100 bps > 2000 bps => honest nulled verdict!
    o_null = _std_obs(d, "obs-null", raw_value=8500, known_count=79, unknown_cause_count=21, denominator_count=100, claimed_unknown_share_bps=2100)
    rep_n = mcs.evaluate_metric_caveat_semantics(
        run_id="r-null", surface="model_gateway", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_null], as_of_utc=AS_OF,
    )
    assert rep_n["verdict"] == "metric_nulled_honest"
    assert rep_n["claim_blocked"] is False
    assert rep_n["observation_audits"][0]["effective_value"] is None
    assert rep_n["observation_audits"][0]["value_nulled"] is True
    assert rep_n["observation_audits"][0]["null_reason"] == "unknown_cause_share_exceeds_threshold"
    mg = mcs.project_to_model_gateway(rep_n)
    assert mg["metric_safe_to_serve"] is True
    assert mg["must_include_caveats"] is True
    assert mg["must_state_null_reason"] is True

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {"schema": mcs.POLICY_SCHEMA, "max_unknown_share_bps": 1, "max_definitions": 1, "max_caveats": 1, "max_observations": 1, "max_aggregates": 1, "max_record_age_seconds": 60, "min_rows_for_value": 1}
    assert mcs.validate_policy(pol_min)["max_unknown_share_bps"] == 1
    assert mcs.validate_policy(None) == mcs.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = mcs.evaluate_metric_caveat_semantics()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    rep_empty = mcs.evaluate_metric_caveat_semantics(
        run_id="r-e", surface="portal_hub", node_id="n1",
        definitions=[], caveats=[], observations=[], aggregates=[], as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"

    d = _std_def()
    c = _std_cav(d)
    o = _std_obs(d)
    o_unsealed = copy.deepcopy(o)
    o_unsealed["observation_seal"] = None
    rep_u = mcs.evaluate_metric_caveat_semantics(
        run_id="r-u", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_unsealed], as_of_utc=AS_OF,
    )
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale record labelled fresh => unknown_incomplete + contradiction.
    d_old = _std_def(recorded_at_utc=T_OLD)
    c_old = _std_cav(d_old, recorded_at_utc=T_OLD)
    o_old = _std_obs(d_old, recorded_at_utc=T_OLD, declared_label="fresh")
    rep_st = mcs.evaluate_metric_caveat_semantics(
        run_id="r-st", surface="portal_hub", node_id="n1",
        definitions=[d_old], caveats=[c_old], observations=[o_old], as_of_utc=AS_OF, declared_label="fresh",
    )
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(mcs.MetricCaveatFailure):
            mcs.validate_policy({"allow_stripped_caveat": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 5001, 10**400, "2000"):
        with pytest.raises(mcs.MetricCaveatFailure):
            mcs.validate_policy({"max_unknown_share_bps": bad})
    for bad in (True, False, 0, -1, 10**400, 1.5, math.nan):
        with pytest.raises(mcs.MetricCaveatFailure):
            mcs.validate_policy({"max_observations": bad})
    for bad in ("2026-12-28", "bad-ts", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(mcs.MetricCaveatFailure):
            mcs.parse_iso_utc(bad, "ts")
    with pytest.raises(mcs.MetricCaveatFailure, match="non_finite_constant"):
        mcs.strict_loads('{"x": NaN}')
    with pytest.raises(mcs.MetricCaveatFailure, match="duplicate_json_key"):
        mcs.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(mcs.MetricCaveatFailure, match="future_timestamp"):
        mcs.evaluate_metric_caveat_semantics(run_id="r", surface="portal_hub", node_id="n", as_of_utc="2099-01-01T00:00:00Z")
    for flag in mcs.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(mcs.MetricCaveatFailure, match="policy_floor_violation"):
            mcs.validate_policy({flag: True})
        with pytest.raises(mcs.MetricCaveatFailure, match="null_policy_field"):
            mcs.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "ignore_caveats"):
        with pytest.raises(mcs.MetricCaveatFailure, match="unknown_key"):
            mcs.validate_policy({uk: False})
    for surf in mcs.DE_SCOPED_SURFACES:
        with pytest.raises(mcs.MetricCaveatFailure, match="unsupported_surface"):
            mcs.evaluate_metric_caveat_semantics(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_matrix() -> None:
    d = _std_def()
    c = _std_cav(d)

    # 1. Stripped caveat flag AND missing required caveat.
    o_strip = _std_obs(d, "obs-strip", caveat_stripped=True)
    rep_s = mcs.evaluate_metric_caveat_semantics(
        run_id="r-strip", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_strip], as_of_utc=AS_OF,
    )
    assert rep_s["verdict"] == "blocked_metric_violation"
    assert "caveat_stripped_refused" in rep_s["refusals"]
    assert rep_s["observation_audits"][0]["effective_value"] is None

    o_nocav = _std_obs(d, "obs-nocav", caveat_ids=())
    rep_nc = mcs.evaluate_metric_caveat_semantics(
        run_id="r-nocav", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_nocav], as_of_utc=AS_OF,
    )
    assert rep_nc["verdict"] == "blocked_metric_violation"
    assert "missing_required_caveat_refused" in rep_nc["refusals"]

    # 2. Unknown-cause subset computed whole.
    o_sub = _std_obs(d, "obs-sub", known_count=60, unknown_cause_count=40, denominator_count=100, claimed_unknown_share_bps=4000, computed_over_known_only=True)
    rep_sub = mcs.evaluate_metric_caveat_semantics(
        run_id="r-sub", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_sub], as_of_utc=AS_OF,
    )
    assert rep_sub["verdict"] == "blocked_metric_violation"
    assert "known_subset_presented_whole_refused" in rep_sub["refusals"]
    assert rep_sub["observation_audits"][0]["effective_value"] is None

    # 3. Unknown threshold weakened to 0 rejected by builder & evaluator policy floor.
    with pytest.raises(mcs.MetricCaveatFailure, match="out_of_bounds"):
        _std_def(max_unknown_share_bps=0)
    with pytest.raises(mcs.MetricCaveatFailure, match="out_of_bounds"):
        mcs.validate_policy({"max_unknown_share_bps": 0})

    # 4. Out-of-regime observation window => partial + nulled, never nearest-regime!
    o_out = _std_obs(d, "obs-out", ws=W_OUT_S, we=W_OUT_E)
    rep_out = mcs.evaluate_metric_caveat_semantics(
        run_id="r-out", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_out], as_of_utc=AS_OF,
    )
    assert rep_out["verdict"] == "metric_partial_incomplete"
    assert rep_out["observation_audits"][0]["effective_value"] is None
    assert rep_out["observation_audits"][0]["null_reason"] == "regime_mismatch_outside_validity_window"
    assert rep_out["denominator"]["regime_mismatch_count"] == 1

    # 5. Same metric name with changed definition digest => distinct metrics; aggregate merge blocked!
    d_v2 = _std_def("def-a2", formula_spec="known_completed / started_events", required_caveat_ids=("cav-a2",))
    c_v2 = _std_cav(d_v2, "cav-a2")
    o_v1 = _std_obs(d, "obs-v1", raw_value=9000, known_count=90, unknown_cause_count=10, denominator_count=100, claimed_unknown_share_bps=1000)
    o_v2 = _std_obs(d_v2, "obs-v2", raw_value=9000, known_count=90, unknown_cause_count=10, denominator_count=100, claimed_unknown_share_bps=1000, caveat_ids=("cav-a2",))
    # Kept distinct without merging => verified with drift pair noted.
    rep_dist = mcs.evaluate_metric_caveat_semantics(
        run_id="r-dist", surface="portal_hub", node_id="n1",
        definitions=[d, d_v2], caveats=[c, c_v2], observations=[o_v1, o_v2], as_of_utc=AS_OF,
    )
    assert rep_dist["verdict"] == "metric_caveated_verified"
    assert rep_dist["denominator"]["distinct_metric_key_count"] == 2
    assert rep_dist["denominator"]["definition_drift_pair_count"] == 1
    # Aggregate merging across definition digests => blocked!
    agg_mix = mcs.build_aggregate_record(
        aggregate_id="agg-mix", metric_name="reliability_pct",
        observation_ids=["obs-v1", "obs-v2"], declared_total_observations=2, recorded_at_utc=T2,
    )
    rep_mix = mcs.evaluate_metric_caveat_semantics(
        run_id="r-mix", surface="policy_compile", node_id="n1",
        definitions=[d, d_v2], caveats=[c, c_v2], observations=[o_v1, o_v2], aggregates=[agg_mix], as_of_utc=AS_OF,
    )
    assert rep_mix["verdict"] == "blocked_metric_violation"
    assert "definition_drift_merge_refused" in rep_mix["refusals"]
    assert rep_mix["denominator"]["definition_drift_merge_count"] == 1

    # 6. Dummy unbound definition_digest (sha256:000...0) refused at evaluate/verify/KG/projections.
    zero_dig = "sha256:" + "0" * 64
    d_z = _std_def("def-z", definition_digest=zero_dig, required_caveat_ids=("cav-z",))
    c_z = _std_cav(d_z, "cav-z")
    o_z = _std_obs(d_z, "obs-z", caveat_ids=("cav-z",))
    rep_z = mcs.evaluate_metric_caveat_semantics(
        run_id="r-z", surface="policy_compile", node_id="n1",
        definitions=[d_z], caveats=[c_z], observations=[o_z], as_of_utc=AS_OF,
    )
    assert rep_z["verdict"] == "blocked_metric_violation"
    assert "definition_digest_unbound_refused" in rep_z["refusals"]

    # 7. Identifier-shaped token refused & redacted across report, KG, projections.
    for bad_txt in ("user@srv01", "srv01.xyz", "/home/acct1/metric"):
        c_id = _std_cav(d, caveat_text=f"See {bad_txt} for details.")
        rep_id = mcs.evaluate_metric_caveat_semantics(
            run_id="r-id", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c_id], observations=[_std_obs(d)], as_of_utc=AS_OF,
        )
        assert rep_id["verdict"] == "blocked_metric_violation"
        assert "identifier_shaped_token_refused" in rep_id["refusals"]
        assert rep_id["observation_audits"][0]["observation_status"] == "blocked"
        assert rep_id["observation_audits"][0]["effective_value"] is None
        assert bad_txt not in json.dumps(rep_id)
        assert bad_txt not in json.dumps(mcs.export_metric_caveat_kg_triples(rep_id))
        for fn in (mcs.project_to_portal_hub, mcs.project_to_model_gateway, mcs.project_to_policy_compile):
            assert bad_txt not in json.dumps(fn(rep_id))


def test_completeness_shape_probes_and_forgery_reseal_rejection() -> None:
    d = _std_def()
    c = _std_cav(d)

    # Probe 1: absent/null/zero denominator => value null/unknown, never 0%!
    for kc, uc, dc in ((None, None, None), (80, None, 100), (0, 0, 0)):
        o_p1 = _std_obs(d, "obs-p1", known_count=kc, unknown_cause_count=uc, denominator_count=dc, claimed_unknown_share_bps=None, declared_total_rows=dc)
        rep_p1 = mcs.evaluate_metric_caveat_semantics(
            run_id="r-p1", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c], observations=[o_p1], as_of_utc=AS_OF,
        )
        assert rep_p1["verdict"] == "unknown_incomplete"
        assert rep_p1["observation_audits"][0]["effective_value"] is None
        assert rep_p1["observation_audits"][0]["value_nulled"] is True

    # Whole-scope label with absent/null/0 declared_total_metrics => unknown_incomplete.
    o_ok = _std_obs(d, "obs-ok", raw_value=9000, known_count=90, unknown_cause_count=10, denominator_count=100, claimed_unknown_share_bps=1000)
    for dm in (None, 0):
        rep_ws = mcs.evaluate_metric_caveat_semantics(
            run_id="r-ws", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c], observations=[o_ok], as_of_utc=AS_OF,
            declared_scope="fleetwide", declared_total_metrics=dm,
        )
        assert rep_ws["verdict"] == "unknown_incomplete"

    # Probe 2: declared total rows vs known+unknown mismatch both directions => partial;
    #          unknown excluded from denominator (denominator == known only with unknown > 0) => blocked!
    for dtr in (120, 80):
        o_mm = _std_obs(d, "obs-mm", known_count=80, unknown_cause_count=20, denominator_count=100, claimed_unknown_share_bps=2000, declared_total_rows=dtr)
        rep_mm = mcs.evaluate_metric_caveat_semantics(
            run_id="r-mm", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c], observations=[o_mm], as_of_utc=AS_OF,
        )
        assert rep_mm["verdict"] == "metric_partial_incomplete", dtr

    o_excl = _std_obs(d, "obs-excl", known_count=80, unknown_cause_count=20, denominator_count=80, claimed_unknown_share_bps=0, declared_total_rows=80)
    rep_excl = mcs.evaluate_metric_caveat_semantics(
        run_id="r-excl", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_excl], as_of_utc=AS_OF,
    )
    assert rep_excl["verdict"] == "blocked_metric_violation"
    assert "unknown_excluded_from_denominator_refused" in rep_excl["refusals"]
    assert rep_excl["denominator"]["unknown_excluded_count"] == 1

    # Duplicate observation IDs and ghost aggregate refs do not inflate counts.
    agg_dup = mcs.build_aggregate_record(
        aggregate_id="agg-d", metric_name="reliability_pct",
        observation_ids=["obs-ok", "obs-ok"], declared_total_observations=2, recorded_at_utc=T2,
    )
    rep_ad = mcs.evaluate_metric_caveat_semantics(
        run_id="r-ad", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_ok], aggregates=[agg_dup], as_of_utc=AS_OF,
    )
    assert rep_ad["verdict"] == "metric_partial_incomplete"
    assert rep_ad["aggregate_audits"][0]["included_observation_count"] == 1
    assert rep_ad["aggregate_audits"][0]["duplicate_observation_ref_count"] == 1

    # Probe 3: placeholder caveat text & alias/skip/TODO caveat_kind & label-only rules.
    for bad_text in ("", "   ", "TODO", "n/a", "none", "skip"):
        c_ph = _std_cav(d, caveat_text=bad_text)
        rep_ph = mcs.evaluate_metric_caveat_semantics(
            run_id="r-ph", surface="policy_compile", node_id="n1",
            definitions=[d], caveats=[c_ph], observations=[o_ok], as_of_utc=AS_OF,
        )
        assert rep_ph["verdict"] == "blocked_metric_violation", repr(bad_text)
        assert "stripped_caveat_placeholder_refused" in rep_ph["refusals"], repr(bad_text)

    for bad_kind in ("none", "skip", "TODO", "n/a", "regime-rule", "UNKNOWN_CAUSE_NULLING"):
        c_bk = _std_cav(d, caveat_kind=bad_kind)
        rep_bk = mcs.evaluate_metric_caveat_semantics(
            run_id="r-bk", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c_bk], observations=[o_ok], as_of_utc=AS_OF,
        )
        assert rep_bk["verdict"] in ("unknown_incomplete", "blocked_metric_violation"), bad_kind

    d_lbl_rule = _std_def(valid_from_utc=None, valid_to_utc=None, max_unknown_share_bps=None, regime_rule_label="pre-1991 rule", nulling_rule_label="20pct rule")
    c_lr = _std_cav(d_lbl_rule)
    o_lr = _std_obs(d_lbl_rule)
    rep_lr = mcs.evaluate_metric_caveat_semantics(
        run_id="r-lr", surface="portal_hub", node_id="n1",
        definitions=[d_lbl_rule], caveats=[c_lr], observations=[o_lr], as_of_utc=AS_OF,
    )
    assert rep_lr["verdict"] == "unknown_incomplete"
    assert "regime_rule_label_without_window_shape" in rep_lr["reasons"]
    assert "nulling_rule_label_without_threshold_shape" in rep_lr["reasons"]

    # Probe 4: unknown share = 0 claimed with unknown rows present; supporting count = 1 over many rows.
    o_zero_claim = _std_obs(d, "obs-zc", known_count=90, unknown_cause_count=10, denominator_count=100, claimed_unknown_share_bps=0)
    rep_zc = mcs.evaluate_metric_caveat_semantics(
        run_id="r-zc", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_zero_claim], as_of_utc=AS_OF,
    )
    assert rep_zc["verdict"] == "blocked_metric_violation"
    assert "zero_unknown_share_contradicts_unknown_rows_refused" in rep_zc["refusals"]

    o_deg1 = _std_obs(d, "obs-deg1", known_count=1, unknown_cause_count=99, denominator_count=100, claimed_unknown_share_bps=9900)
    rep_deg1 = mcs.evaluate_metric_caveat_semantics(
        run_id="r-deg1", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_deg1], as_of_utc=AS_OF,
    )
    assert rep_deg1["verdict"] == "unknown_incomplete"
    assert "degenerate_supporting_count" in rep_deg1["reasons"]
    assert rep_deg1["observation_audits"][0]["effective_value"] is None

    # Probe 5: lineage/binding order — value before definition, caveat after value, cross-metric caveat.
    d_late = _std_def(recorded_at_utc="2026-12-28T13:30:00Z")
    c_late = _std_cav(d_late, recorded_at_utc="2026-12-28T13:35:00Z")
    o_early = _std_obs(d_late, recorded_at_utc=T1)
    rep_ord = mcs.evaluate_metric_caveat_semantics(
        run_id="r-ord", surface="policy_compile", node_id="n1",
        definitions=[d_late], caveats=[c_late], observations=[o_early], as_of_utc=AS_OF,
    )
    assert rep_ord["verdict"] == "blocked_metric_violation"
    assert "value_before_definition_refused" in rep_ord["refusals"]
    assert "caveat_after_value_refused" in rep_ord["refusals"]

    c_wrong_metric = _std_cav(d, metric_name="other_metric")
    rep_xm = mcs.evaluate_metric_caveat_semantics(
        run_id="r-xm", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c_wrong_metric], observations=[o_ok], as_of_utc=AS_OF,
    )
    assert rep_xm["verdict"] == "blocked_metric_violation"
    assert "cross_metric_caveat_binding_refused" in rep_xm["refusals"]

    # Forgery / missing seal / re-sealed verdict flip / stripped caveat in projection rejected.
    noseal = copy.deepcopy(rep_xm)
    del noseal["evaluation_seal"]
    with pytest.raises(mcs.MetricCaveatFailure):
        mcs.export_metric_caveat_kg_triples(noseal)

    flip = copy.deepcopy(rep_xm)
    flip["verdict"] = "metric_caveated_verified"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["evaluation_seal"] = mcs.compute_evaluation_seal(flip)
    with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
        mcs.export_metric_caveat_kg_triples(flip)

    rep_ok = mcs.evaluate_metric_caveat_semantics(
        run_id="r-ok", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_ok], as_of_utc=AS_OF,
    )
    assert mcs.verify_metric_caveat_semantics(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert mcs.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    strip_proj = copy.deepcopy(rep_ok)
    strip_proj["observation_audits"][0]["attached_caveats"] = []
    strip_proj["evaluation_seal"] = mcs.compute_evaluation_seal(strip_proj)
    with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
        mcs.export_metric_caveat_kg_triples(strip_proj)
    for fn in (mcs.project_to_portal_hub, mcs.project_to_model_gateway, mcs.project_to_policy_compile):
        with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
            fn(strip_proj)


def test_medallion_7_item0_residuals_and_benign_controls() -> None:
    d = _std_def()
    c = _std_cav(d)

    # Item 0.1: inconsistent raw_value (9999, 0, 8500 at 80/100 pct scale=100) must block on core, KG, and projections.
    for bad_val in (9999, 0, 8500):
        o_bad = _std_obs(d, "obs-badval", raw_value=bad_val, known_count=80, unknown_cause_count=20, denominator_count=100, claimed_unknown_share_bps=2000)
        rep = mcs.evaluate_metric_caveat_semantics(
            run_id="r-badval", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c], observations=[o_bad], as_of_utc=AS_OF,
        )
        assert rep["verdict"] == "blocked_metric_violation", bad_val
        assert "value_arithmetic_mismatch_refused" in rep["refusals"], bad_val
        assert rep["observation_audits"][0]["observation_status"] == "blocked"
        assert rep["observation_audits"][0]["effective_value"] is None
        kg = mcs.export_metric_caveat_kg_triples(rep)
        assert ("metric_caveat_semantics:r-badval:obs:obs-badval", "mcs_effective_value", "null") in {
            (t["subject"], t["predicate"], t["object"]) for t in kg["triples"]
        }
        assert mcs.project_to_portal_hub(rep)["caveated_values"][0]["effective_value"] is None
        assert mcs.project_to_model_gateway(rep)["metric_safe_to_serve"] is False

    # Re-sealed forgery attempting to pass raw_value=9999 as verified rejected on KG/projections.
    o_ok = _std_obs(d, "obs-ok", raw_value=8000, known_count=80, unknown_cause_count=20, denominator_count=100, claimed_unknown_share_bps=2000)
    rep_ok = mcs.evaluate_metric_caveat_semantics(
        run_id="r-ok", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_ok], as_of_utc=AS_OF,
    )
    forge_val = copy.deepcopy(rep_ok)
    forge_val["observation_audits"][0]["effective_value"] = 9999
    forge_val["evaluation_seal"] = mcs.compute_evaluation_seal(forge_val)
    with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
        mcs.export_metric_caveat_kg_triples(forge_val)
    for fn in (mcs.project_to_portal_hub, mcs.project_to_model_gateway, mcs.project_to_policy_compile):
        with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
            fn(forge_val)

    # Item 0.1: value_present=false carrying raw_value, or value_present=true with raw_value=None must block.
    o_vp_false = _std_obs(d, "obs-vpf", value_present=False, raw_value=8000)
    rep_vpf = mcs.evaluate_metric_caveat_semantics(
        run_id="r-vpf", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_vp_false], as_of_utc=AS_OF,
    )
    assert rep_vpf["verdict"] == "blocked_metric_violation"
    assert "value_present_false_with_raw_value_refused" in rep_vpf["refusals"]
    assert rep_vpf["observation_audits"][0]["effective_value"] is None

    o_vp_true = _std_obs(d, "obs-vpt", value_present=True, raw_value=None)
    rep_vpt = mcs.evaluate_metric_caveat_semantics(
        run_id="r-vpt", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_vp_true], as_of_utc=AS_OF,
    )
    assert rep_vpt["verdict"] == "blocked_metric_violation"
    assert "value_present_true_without_raw_value_refused" in rep_vpt["refusals"]
    assert rep_vpt["observation_audits"][0]["effective_value"] is None

    # Benign control: honest value within +-1 raw unit rounding tolerance still verifies with caveat inseparable.
    o_tol = _std_obs(d, "obs-tol", raw_value=8001, known_count=80, unknown_cause_count=20, denominator_count=100, claimed_unknown_share_bps=2000)
    rep_tol = mcs.evaluate_metric_caveat_semantics(
        run_id="r-tol", surface="portal_hub", node_id="n1",
        definitions=[d], caveats=[c], observations=[o_tol], as_of_utc=AS_OF,
    )
    assert rep_tol["verdict"] == "metric_caveated_verified"
    assert rep_tol["observation_audits"][0]["effective_value"] == 8001
    assert len(rep_tol["observation_audits"][0]["attached_caveats"]) == 1

    # Item 0.3: garbage/none nulling_rule_label and regime_rule_label even with valid shape => unknown_incomplete.
    for bad_lbl in ("none", "garbage-rule", "skip", "MAX_UNKNOWN_CAUSE_SHARE_BPS"):
        d_nl = _std_def(nulling_rule_label=bad_lbl)
        rep_nl = mcs.evaluate_metric_caveat_semantics(
            run_id="r-nl", surface="portal_hub", node_id="n1",
            definitions=[d_nl], caveats=[_std_cav(d_nl)], observations=[_std_obs(d_nl)], as_of_utc=AS_OF,
        )
        assert rep_nl["verdict"] == "unknown_incomplete", bad_lbl
        assert "unknown_nulling_rule_label" in rep_nl["reasons"]
        assert rep_nl["observation_audits"][0]["effective_value"] is None

        d_rl = _std_def(regime_rule_label=bad_lbl)
        rep_rl = mcs.evaluate_metric_caveat_semantics(
            run_id="r-rl", surface="portal_hub", node_id="n1",
            definitions=[d_rl], caveats=[_std_cav(d_rl)], observations=[_std_obs(d_rl)], as_of_utc=AS_OF,
        )
        assert rep_rl["verdict"] == "unknown_incomplete", bad_lbl
        assert "unknown_regime_rule_label" in rep_rl["reasons"]
        assert rep_rl["observation_audits"][0]["effective_value"] is None

    # Benign control: exact allowlisted rule labels verify.
    d_lbl_ok = _std_def(nulling_rule_label="max_unknown_cause_share_bps", regime_rule_label="validity_window_inclusive_utc")
    rep_lbl_ok = mcs.evaluate_metric_caveat_semantics(
        run_id="r-lblok", surface="portal_hub", node_id="n1",
        definitions=[d_lbl_ok], caveats=[_std_cav(d_lbl_ok)], observations=[_std_obs(d_lbl_ok)], as_of_utc=AS_OF,
    )
    assert rep_lbl_ok["verdict"] == "metric_caveated_verified"

    # Item 0.3: placeholder caveat text ("x", lorem ipsum, "aaaaaa") and severity downgrade mandatory->advisory.
    for bad_txt in ("x", "ok", "lorem ipsum dolor sit amet", "asdfasdf asdfasdf", "aaa aaa aaa"):
        c_bt = _std_cav(d, caveat_text=bad_txt)
        rep_bt = mcs.evaluate_metric_caveat_semantics(
            run_id="r-bt", surface="policy_compile", node_id="n1",
            definitions=[d], caveats=[c_bt], observations=[_std_obs(d)], as_of_utc=AS_OF,
        )
        assert rep_bt["verdict"] == "blocked_metric_violation", bad_txt
        assert "stripped_caveat_placeholder_refused" in rep_bt["refusals"]
        assert rep_bt["observation_audits"][0]["effective_value"] is None

    c_adv = _std_cav(d, severity="advisory")
    rep_adv = mcs.evaluate_metric_caveat_semantics(
        run_id="r-adv", surface="policy_compile", node_id="n1",
        definitions=[d], caveats=[c_adv], observations=[_std_obs(d)], as_of_utc=AS_OF,
    )
    assert rep_adv["verdict"] == "blocked_metric_violation"
    assert "caveat_severity_downgrade_refused" in rep_adv["refusals"]
    assert rep_adv["observation_audits"][0]["observation_status"] == "blocked"
    assert rep_adv["observation_audits"][0]["effective_value"] is None

    # Item 0.3: garbage value_unit => unknown_incomplete.
    for bad_unit in ("garbage", "widgets", "PCT", "none"):
        o_bu = _std_obs(d, "obs-bu", value_unit=bad_unit)
        rep_bu = mcs.evaluate_metric_caveat_semantics(
            run_id="r-bu", surface="portal_hub", node_id="n1",
            definitions=[d], caveats=[c], observations=[o_bu], as_of_utc=AS_OF,
        )
        assert rep_bu["verdict"] == "unknown_incomplete", bad_unit
        assert "unknown_value_unit" in rep_bu["reasons"]
        assert rep_bu["observation_audits"][0]["effective_value"] is None

    # Item 0.3: blocked verdict with identifier-in-caveat must not leave a verified audit carrying value.
    # Also test forged blocked report retaining verified audit fails internal consistency.
    forge_blk = copy.deepcopy(rep_ok)
    forge_blk["verdict"] = "blocked_metric_violation"
    forge_blk["claim_blocked"] = True
    forge_blk["partial"] = True
    forge_blk["refusals"] = ["identifier_shaped_token_refused"]
    forge_blk["evaluation_seal"] = mcs.compute_evaluation_seal(forge_blk)
    with pytest.raises(mcs.MetricCaveatFailure, match="rederivation_mismatch"):
        mcs.export_metric_caveat_kg_triples(forge_blk)
