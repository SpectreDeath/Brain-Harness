"""Core unit tests, full negative-test matrix, and completeness-shape probes for Medallion #8 checkpointed stream ingest."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import checkpointed_stream_ingest as csi  # noqa: E402

AS_OF = "2026-12-28T15:00:00Z"
T_PRIOR = "2026-12-28T13:00:00Z"
T_START = "2026-12-28T14:00:00Z"
T_BEFORE = "2026-12-28T14:00:00Z"
T_WRITE = "2026-12-28T14:05:00Z"
T_STOP = "2026-12-28T14:06:00Z"
T_AFTER = "2026-12-28T14:07:00Z"
T_REC = "2026-12-28T14:08:00Z"
T_OLD = "2026-12-20T00:00:00Z"

SINK_DIG = "sha256:" + hashlib.sha256(b"sink-keys:src-a1:run-a1:100").hexdigest()


def _std_bundle(
    run_id: str = "run-a1",
    *,
    source_id: str = "src-events-a1",
    trigger_mode: str = "available_now",
    trigger_claimed_bounded: bool = True,
    max_messages_bound: int | None = 1_000,
    max_duration_bound: int | None = 600,
    snapshot_utc: str | None = T_START,
    claimed_guarantee: str = "exactly_once",
    declared_scope: str | None = "all_partitions",
    declared_total_partitions: int | None = 2,
    declared_expected_messages: int | None = 100,
    p0_before: int = 10,
    p0_after: int = 60,
    p1_before: int = 20,
    p1_after: int = 70,
    prior_p0: int = 10,
    prior_p1: int = 20,
    include_prior: bool = True,
    p0_read: int | None = 50,
    p1_read: int | None = 50,
    p0_written: int | None = 48,
    p0_quar: int | None = 2,
    p1_written: int | None = 50,
    p1_quar: int | None = 0,
    p0_gap: int | None = 0,
    p0_dup: int | None = 0,
    p1_gap: int | None = 0,
    p1_dup: int | None = 0,
    p0_earliest: int | None = 0,
    p0_latest: int | None = 100,
    idempotency_mode: str | None = "deterministic_key_upsert",
    idempotent_claimed: bool = True,
    sink_key_schema: str | None = "source_id:partition_id:offset",
    sink_key_digest: str | None = SINK_DIG,
    unique_sink_key_count: int | None = 98,
    sink_written: int | None = 98,
    sink_quar: int | None = 2,
    sink_failures: int | None = 2,
    write_completed_at: str | None = T_WRITE,
    after_recorded_at: str = T_AFTER,
    rec_ts: str = T_REC,
    run_start_ts: str = T_START,
    run_stop_ts: str = T_STOP,
    before_recorded_at: str = T_BEFORE,
    prior_recorded_at: str = T_PRIOR,
    declared_label: str | None = None,
) -> dict:
    run = csi.build_ingest_run_record(
        run_id=run_id,
        source_id=source_id,
        trigger_mode=trigger_mode,
        trigger_label_claimed_bounded=trigger_claimed_bounded,
        max_messages_bound=max_messages_bound,
        max_duration_seconds_bound=max_duration_bound,
        available_now_snapshot_utc=snapshot_utc,
        claimed_delivery_guarantee=claimed_guarantee,
        declared_scope=declared_scope,
        declared_total_partitions=declared_total_partitions,
        declared_expected_messages=declared_expected_messages,
        run_started_at_utc=run_start_ts,
        run_stopped_at_utc=run_stop_ts,
        recorded_at_utc=rec_ts,
        declared_label=declared_label,
    )
    cks = []
    if include_prior:
        cks.append(
            csi.build_checkpoint_record(
                checkpoint_id=f"ck-prior-{run_id}",
                role="prior_after",
                source_id=source_id,
                run_id="run-prior-0",
                partition_offsets={"p0": prior_p0, "p1": prior_p1},
                declared_total_partitions=2,
                recorded_at_utc=prior_recorded_at,
            )
        )
    cks.append(
        csi.build_checkpoint_record(
            checkpoint_id=f"ck-before-{run_id}",
            role="before",
            source_id=source_id,
            run_id=run_id,
            partition_offsets={"p0": p0_before, "p1": p1_before},
            declared_total_partitions=2,
            recorded_at_utc=before_recorded_at,
        )
    )
    cks.append(
        csi.build_checkpoint_record(
            checkpoint_id=f"ck-after-{run_id}",
            role="after",
            source_id=source_id,
            run_id=run_id,
            partition_offsets={"p0": p0_after, "p1": p1_after},
            declared_total_partitions=2,
            recorded_at_utc=after_recorded_at,
        )
    )
    parts = [
        csi.build_partition_offset_record(
            entry_id=f"po-0-{run_id}",
            run_id=run_id,
            source_id=source_id,
            partition_id="p0",
            offset_before=p0_before,
            offset_after=p0_after,
            earliest_available_offset=p0_earliest,
            latest_available_offset=p0_latest,
            messages_read=p0_read,
            messages_written=p0_written,
            messages_quarantined=p0_quar,
            gap_count=p0_gap,
            duplicate_count=p0_dup,
            expired_offset_count=0,
            recorded_at_utc=rec_ts,
        ),
        csi.build_partition_offset_record(
            entry_id=f"po-1-{run_id}",
            run_id=run_id,
            source_id=source_id,
            partition_id="p1",
            offset_before=p1_before,
            offset_after=p1_after,
            earliest_available_offset=0,
            latest_available_offset=100,
            messages_read=p1_read,
            messages_written=p1_written,
            messages_quarantined=p1_quar,
            gap_count=p1_gap,
            duplicate_count=p1_dup,
            expired_offset_count=0,
            recorded_at_utc=rec_ts,
        ),
    ]
    sinks = [
        csi.build_sink_batch_record(
            sink_batch_id=f"sb-0-{run_id}",
            run_id=run_id,
            source_id=source_id,
            idempotency_mode=idempotency_mode,
            idempotent_claimed=idempotent_claimed,
            sink_key_schema=sink_key_schema,
            sink_key_digest=sink_key_digest,
            unique_sink_key_count=unique_sink_key_count,
            messages_written=sink_written,
            messages_quarantined=sink_quar,
            failure_count=sink_failures,
            write_completed_at_utc=write_completed_at,
            recorded_at_utc=rec_ts,
        )
    ]
    return {
        "run_id": run_id,
        "surface": "portal_hub",
        "node_id": "node-a1",
        "run": run,
        "checkpoints": cks,
        "partition_offsets": parts,
        "sink_batches": sinks,
        "as_of_utc": AS_OF,
    }


def test_benign_exactly_once_shuffle_determinism_and_policy_floors() -> None:
    b = _std_bundle()
    rep = csi.evaluate_stream_ingest(**b)
    assert rep["verdict"] == "exactly_once_verified"
    assert rep["derived_delivery_guarantee"] == "exactly_once"
    assert rep["claim_blocked"] is False
    assert rep["partial"] is False
    assert rep["replay_detected"] is False
    assert rep["trigger_bounded"] is True
    assert rep["idempotent_sink_verified"] is True
    assert rep["absence_claimable"] is False
    assert rep["denominator"]["messages_read"] == 100
    assert rep["denominator"]["messages_written"] == 98
    assert rep["denominator"]["messages_quarantined"] == 2
    assert rep["denominator"]["offset_span_total"] == 100

    ver = csi.verify_stream_ingest(rep, **b)
    assert ver["verified"] is True
    assert ver["verification_mode"] == "source_rederived"
    assert ver["absence_claimable"] is False

    # Shuffled checkpoints and partition_offsets produce identical evaluation seal.
    b_shuf = copy.deepcopy(b)
    random.Random(7).shuffle(b_shuf["checkpoints"])
    random.Random(11).shuffle(b_shuf["partition_offsets"])
    rep2 = csi.evaluate_stream_ingest(**b_shuf)
    assert rep["evaluation_seal"] == rep2["evaluation_seal"]

    # Boundary policy floors accepted; null policy resolves to DEFAULT_POLICY.
    pol_min = {
        "schema": csi.POLICY_SCHEMA,
        "max_partitions": 1,
        "max_messages_per_run": 1,
        "max_run_duration_seconds": 1,
        "max_records_per_section": 1,
        "max_record_age_seconds": 60,
        "min_messages_for_sink_uniqueness": 2,
    }
    assert csi.validate_policy(pol_min)["max_partitions"] == 1
    assert csi.validate_policy(None) == csi.DEFAULT_POLICY


def test_missing_empty_null_unsealed_and_stale() -> None:
    rep_none = csi.evaluate_stream_ingest()
    assert rep_none["verdict"] == "unknown_incomplete"
    assert rep_none["claim_blocked"] is True
    assert rep_none["absence_claimable"] is False

    rep_empty = csi.evaluate_stream_ingest(
        run_id="r-e", surface="portal_hub", node_id="n1",
        run=None, checkpoints=[], partition_offsets=[], sink_batches=[], as_of_utc=AS_OF,
    )
    assert rep_empty["verdict"] == "unknown_incomplete"
    assert rep_empty["claim_blocked"] is True

    b = _std_bundle()
    b["partition_offsets"][0]["partition_seal"] = None
    rep_u = csi.evaluate_stream_ingest(**b)
    assert rep_u["verdict"] == "unknown_incomplete"
    assert rep_u["denominator"]["unsealed_record_count"] == 1

    # Stale record labelled fresh => unknown_incomplete + contradiction.
    b_old = _std_bundle(
        prior_recorded_at=T_OLD,
        before_recorded_at=T_OLD,
        run_start_ts=T_OLD,
        snapshot_utc=T_OLD,
        write_completed_at=T_OLD,
        run_stop_ts=T_OLD,
        after_recorded_at=T_OLD,
        rec_ts=T_OLD,
        declared_label="fresh",
    )
    b_old["declared_label"] = "fresh"
    rep_st = csi.evaluate_stream_ingest(**b_old)
    assert rep_st["verdict"] == "unknown_incomplete"
    assert rep_st["is_stale"] is True
    assert rep_st["label_contradicts_shape"] is True


def test_strict_types_policy_floors_and_unknown_keys() -> None:
    for bad in ("false", "true", 1, 0, None, []):
        with pytest.raises(csi.StreamIngestFailure):
            csi.validate_policy({"allow_offset_gap": bad})
    for bad in (True, False, 1.5, math.nan, math.inf, -math.inf, 0, -1, 257, 10**400, "64"):
        with pytest.raises(csi.StreamIngestFailure):
            csi.validate_policy({"max_partitions": bad})
    for bad in (True, False, 0, -1, 10**400, 1.5, math.nan):
        with pytest.raises(csi.StreamIngestFailure):
            csi.validate_policy({"max_messages_per_run": bad})
    for bad in ("2026-12-28", "bad-ts", "2026-13-01T00:00:00Z", 12345):
        with pytest.raises(csi.StreamIngestFailure):
            csi.parse_iso_utc(bad, "ts")
    with pytest.raises(csi.StreamIngestFailure, match="non_finite_constant"):
        csi.strict_loads('{"x": NaN}')
    with pytest.raises(csi.StreamIngestFailure, match="duplicate_json_key"):
        csi.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(csi.StreamIngestFailure, match="future_timestamp"):
        csi.evaluate_stream_ingest(run_id="r", surface="portal_hub", node_id="n", as_of_utc="2099-01-01T00:00:00Z")
    for flag in csi.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(csi.StreamIngestFailure, match="policy_floor_violation"):
            csi.validate_policy({flag: True})
        with pytest.raises(csi.StreamIngestFailure, match="null_policy_field"):
            csi.validate_policy({flag: None})
    for uk in ("trust_all", "skip_all", "ignore_gaps"):
        with pytest.raises(csi.StreamIngestFailure, match="unknown_key"):
            csi.validate_policy({uk: False})
    for surf in csi.DE_SCOPED_SURFACES:
        with pytest.raises(csi.StreamIngestFailure, match="unsupported_surface"):
            csi.evaluate_stream_ingest(run_id="r", surface=surf, node_id="n", as_of_utc=AS_OF)


def test_tailored_abuse_matrix() -> None:
    # 1. Offset gap honestly reported => at_least_once_partial, claim blocked.
    b_gap = _std_bundle(
        p0_read=45, p0_written=43, p0_quar=2, p0_gap=5,
        sink_written=93, unique_sink_key_count=93, declared_expected_messages=95,
    )
    rep_gap = csi.evaluate_stream_ingest(**b_gap)
    assert rep_gap["verdict"] == "at_least_once_partial"
    assert rep_gap["derived_delivery_guarantee"] == "at_least_once"
    assert rep_gap["claim_blocked"] is True
    assert rep_gap["denominator"]["gap_count"] == 5

    # Offset gap hidden with gap_count=0 => blocked_ingest_violation.
    b_hgap = _std_bundle(
        p0_read=45, p0_written=43, p0_quar=2, p0_gap=0,
        sink_written=93, unique_sink_key_count=93, declared_expected_messages=95,
    )
    rep_hgap = csi.evaluate_stream_ingest(**b_hgap)
    assert rep_hgap["verdict"] == "blocked_ingest_violation"
    assert "gap_count_mismatch_refused" in rep_hgap["refusals"]

    # 2. Duplicate delivery honestly reported => at_least_once_partial; silent (dup=0) => blocked.
    b_dup = _std_bundle(
        p0_read=55, p0_written=53, p0_quar=2, p0_dup=5,
        sink_written=103, unique_sink_key_count=103, declared_expected_messages=105,
    )
    rep_dup = csi.evaluate_stream_ingest(**b_dup)
    assert rep_dup["verdict"] == "at_least_once_partial"
    assert rep_dup["claim_blocked"] is True
    assert rep_dup["denominator"]["duplicate_count"] == 5

    b_hdup = _std_bundle(
        p0_read=55, p0_written=53, p0_quar=2, p0_dup=0,
        sink_written=103, unique_sink_key_count=103, declared_expected_messages=105,
    )
    rep_hdup = csi.evaluate_stream_ingest(**b_hdup)
    assert rep_hdup["verdict"] == "blocked_ingest_violation"
    assert "duplicate_count_mismatch_refused" in rep_hdup["refusals"]

    # 3. Checkpoint regression/replay from old checkpoint => replay_detected=True, blocked.
    b_reg = _std_bundle(prior_p0=25, p0_before=10)
    rep_reg = csi.evaluate_stream_ingest(**b_reg)
    assert rep_reg["verdict"] == "blocked_ingest_violation"
    assert rep_reg["replay_detected"] is True
    assert "checkpoint_regression_replay_refused" in rep_reg["refusals"]

    # 4. Checkpoint ahead of written sink data & ahead of latest_available_offset.
    b_ahead = _std_bundle(p0_written=40, sink_written=90, unique_sink_key_count=90)
    rep_ahead = csi.evaluate_stream_ingest(**b_ahead)
    assert rep_ahead["verdict"] == "blocked_ingest_violation"
    assert "checkpoint_ahead_of_sink_refused" in rep_ahead["refusals"]

    b_avail = _std_bundle(p0_after=150, p0_latest=100, p0_read=140, p0_written=138, sink_written=188, unique_sink_key_count=188, declared_expected_messages=190)
    rep_avail = csi.evaluate_stream_ingest(**b_avail)
    assert rep_avail["verdict"] == "blocked_ingest_violation"
    assert "checkpoint_ahead_of_available_refused" in rep_avail["refusals"]

    # 5. Retention/offset expiry during pause => gap unknown on resume; silent skip (0) => blocked.
    b_exp = _std_bundle(p0_earliest=15)
    b_exp["partition_offsets"][0]["expired_offset_count"] = None
    b_exp["partition_offsets"][0]["partition_seal"] = csi.compute_partition_seal(b_exp["partition_offsets"][0])
    rep_exp = csi.evaluate_stream_ingest(**b_exp)
    assert rep_exp["verdict"] == "unknown_incomplete"
    assert rep_exp["claim_blocked"] is True
    assert rep_exp["partition_audits"][0]["expired_offset_gap_unknown"] is True

    b_expskip = _std_bundle(p0_earliest=15)  # expired_offset_count=0 silently skips 5 expired offsets
    rep_expskip = csi.evaluate_stream_ingest(**b_expskip)
    assert rep_expskip["verdict"] == "blocked_ingest_violation"
    assert "expired_offset_skipped_refused" in rep_expskip["refusals"]

    # 6. Unbounded trigger labelled bounded => blocked; unlabelled unbounded => unknown_incomplete.
    b_unb = _std_bundle(trigger_mode="continuous", trigger_claimed_bounded=True)
    rep_unb = csi.evaluate_stream_ingest(**b_unb)
    assert rep_unb["verdict"] == "blocked_ingest_violation"
    assert "unbounded_trigger_labelled_bounded_refused" in rep_unb["refusals"]

    b_unb2 = _std_bundle(trigger_mode="continuous", trigger_claimed_bounded=False)
    rep_unb2 = csi.evaluate_stream_ingest(**b_unb2)
    assert rep_unb2["verdict"] == "unknown_incomplete"
    assert "unbounded_trigger_flagged" in rep_unb2["reasons"]

    # 7. Identifier-shaped tokens refused & redacted across report, KG, and projections.
    for bad_id in ("user@srv01", "srv01.xyz", "/home/acct1/stream"):
        b_id = _std_bundle(sink_key_schema=f"key:{bad_id}")
        rep_id = csi.evaluate_stream_ingest(**b_id)
        assert rep_id["verdict"] == "blocked_ingest_violation"
        assert "identifier_shaped_token_refused" in rep_id["refusals"]
        assert bad_id not in json.dumps(rep_id)
        assert bad_id not in json.dumps(csi.export_stream_ingest_kg_triples(rep_id))
        for fn in (csi.project_to_portal_hub, csi.project_to_model_gateway, csi.project_to_policy_compile):
            assert bad_id not in json.dumps(fn(rep_id))
        assert all(pa["partition_status"] != "contiguous_verified" for pa in rep_id["partition_audits"])
        assert all(sa["sink_status"] != "verified" for sa in rep_id["sink_audits"])


def test_completeness_shape_probes_and_forgery_rejection() -> None:
    # Probe 1: absent/null/0 declared_total_partitions or declared_expected_messages => unknown_incomplete.
    for dtp in (None, 0):
        rep_p1 = csi.evaluate_stream_ingest(**_std_bundle(declared_total_partitions=dtp))
        assert rep_p1["verdict"] == "unknown_incomplete", dtp
    rep_em = csi.evaluate_stream_ingest(**_std_bundle(declared_expected_messages=None))
    assert rep_em["verdict"] == "unknown_incomplete"

    # Whole-scope subset (declared 4 partitions, only 2 present) => blocked subset_presented_whole.
    rep_sub = csi.evaluate_stream_ingest(**_std_bundle(declared_total_partitions=4, declared_scope="fleetwide"))
    assert rep_sub["verdict"] == "blocked_ingest_violation"
    assert "subset_presented_whole_refused" in rep_sub["refusals"]

    # Probe 2: declared > present (non-whole scope) and declared < present => not exactly_once.
    rep_gt = csi.evaluate_stream_ingest(**_std_bundle(declared_total_partitions=3, declared_scope="subset_run"))
    assert rep_gt["verdict"] == "at_least_once_partial"
    rep_lt = csi.evaluate_stream_ingest(**_std_bundle(declared_total_partitions=1, declared_scope="subset_run"))
    assert rep_lt["verdict"] == "at_least_once_partial"

    # Duplicate partition record never inflates count.
    b_dp = _std_bundle()
    dup_rec = copy.deepcopy(b_dp["partition_offsets"][0])
    dup_rec["entry_id"] = "po-0-dup"
    dup_rec["partition_seal"] = csi.compute_partition_seal(dup_rec)
    b_dp["partition_offsets"].append(dup_rec)
    rep_dp = csi.evaluate_stream_ingest(**b_dp)
    assert rep_dp["verdict"] == "blocked_ingest_violation"
    assert rep_dp["denominator"]["unique_partition_count"] == 2
    assert rep_dp["denominator"]["duplicate_partition_record_count"] == 1

    # Probe 3: label-only idempotent sink evidence & alias/skip/TODO modes => blocked.
    for bad_mode in ("none", "skip", "TODO", "n/a", "deterministic-key-upsert", "DETERMINISTIC_KEY_UPSERT"):
        rep_bm = csi.evaluate_stream_ingest(**_std_bundle(idempotency_mode=bad_mode))
        assert rep_bm["verdict"] == "blocked_ingest_violation", bad_mode
        assert "label_only_idempotency_refused" in rep_bm["refusals"]
    rep_nd = csi.evaluate_stream_ingest(**_std_bundle(sink_key_digest=None))
    assert rep_nd["verdict"] == "blocked_ingest_violation"
    assert "label_only_idempotency_refused" in rep_nd["refusals"]

    # Bounded trigger label with no bound shape => blocked.
    rep_nb = csi.evaluate_stream_ingest(
        **_std_bundle(max_messages_bound=None, max_duration_bound=None, snapshot_utc=None)
    )
    assert rep_nb["verdict"] == "blocked_ingest_violation"
    assert "bounded_trigger_without_bound_shape_refused" in rep_nb["refusals"]

    # Probe 4: degenerate sink-key count (None, 0, 1 over 98 rows) & dropped quarantine with failures present.
    for bad_uk in (None, 0, 1):
        rep_uk = csi.evaluate_stream_ingest(**_std_bundle(unique_sink_key_count=bad_uk))
        assert rep_uk["verdict"] == "blocked_ingest_violation", bad_uk
        assert "degenerate_sink_key_count_refused" in rep_uk["refusals"]
    rep_dq = csi.evaluate_stream_ingest(**_std_bundle(sink_failures=5, sink_quar=2))
    assert rep_dq["verdict"] == "blocked_ingest_violation"
    assert "dropped_quarantine_refused" in rep_dq["refusals"]

    # Probe 5: checkpoint-after recorded before sink write, wrong source digest, resume mismatch.
    rep_ord = csi.evaluate_stream_ingest(**_std_bundle(after_recorded_at="2026-12-28T14:02:00Z", write_completed_at=T_WRITE))
    assert rep_ord["verdict"] == "blocked_ingest_violation"
    assert "checkpoint_before_sink_write_refused" in rep_ord["refusals"]

    b_dig = _std_bundle()
    b_dig["checkpoints"][2]["checkpoint_digest"] = csi.compute_checkpoint_digest(
        source_id="other-source", partition_offsets={"p0": 60, "p1": 70}
    )
    b_dig["checkpoints"][2]["checkpoint_seal"] = csi.compute_checkpoint_seal(b_dig["checkpoints"][2])
    rep_dig = csi.evaluate_stream_ingest(**b_dig)
    assert rep_dig["verdict"] == "blocked_ingest_violation"
    assert "checkpoint_digest_binding_mismatch_refused" in rep_dig["refusals"]

    rep_res = csi.evaluate_stream_ingest(**_std_bundle(prior_p0=5, p0_before=10))
    assert rep_res["verdict"] == "blocked_ingest_violation"
    assert "resume_checkpoint_mismatch_refused" in rep_res["refusals"]

    # Forgery / missing seal / re-sealed verdict flip rejected; no-source clearly labelled.
    noseal = copy.deepcopy(rep_res)
    del noseal["evaluation_seal"]
    with pytest.raises(csi.StreamIngestFailure):
        csi.export_stream_ingest_kg_triples(noseal)

    flip = copy.deepcopy(rep_res)
    flip["verdict"] = "exactly_once_verified"
    flip["derived_delivery_guarantee"] = "exactly_once"
    flip["claim_blocked"] = False
    flip["partial"] = False
    flip["evaluation_seal"] = csi.compute_evaluation_seal(flip)
    with pytest.raises(csi.StreamIngestFailure, match="rederivation_mismatch"):
        csi.export_stream_ingest_kg_triples(flip)

    b_ok = _std_bundle()
    rep_ok = csi.evaluate_stream_ingest(**b_ok)
    assert csi.verify_stream_ingest(rep_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert csi.project_to_portal_hub(rep_ok)["source_binding_verified"] is False
    kg_nosrc = csi.export_stream_ingest_kg_triples(rep_ok)
    assert kg_nosrc["export_verification"] == "seal_and_shape_only_not_source_rederived"
    kg_src = csi.export_stream_ingest_kg_triples(rep_ok, verify_source=b_ok)
    assert kg_src["export_verification"] == "source_rederived"


def test_medallion8_item0_residual_regressions_and_benign_boundaries() -> None:
    # (1) Bound values enforced — never shape-presence only.
    rep_msg_over = csi.evaluate_stream_ingest(**_std_bundle(max_messages_bound=50))
    assert rep_msg_over["verdict"] == "blocked_ingest_violation"
    assert "max_messages_bound_exceeded_refused" in rep_msg_over["refusals"]

    rep_dur_over = csi.evaluate_stream_ingest(**_std_bundle(max_duration_bound=60))
    assert rep_dur_over["verdict"] == "blocked_ingest_violation"
    assert "max_duration_bound_exceeded_refused" in rep_dur_over["refusals"]

    rep_snap_after = csi.evaluate_stream_ingest(**_std_bundle(snapshot_utc="2026-12-28T14:07:00Z"))
    assert rep_snap_after["verdict"] == "blocked_ingest_violation"
    assert "snapshot_after_run_stop_refused" in rep_snap_after["refusals"]

    # Benign boundary controls: values exactly at bounds still verify.
    rep_at_bounds = csi.evaluate_stream_ingest(
        **_std_bundle(max_messages_bound=100, max_duration_bound=360, snapshot_utc=T_STOP)
    )
    assert rep_at_bounds["verdict"] == "exactly_once_verified"
    assert rep_at_bounds["claim_blocked"] is False

    # (2) Placeholder/degenerate sink-key schema and degenerate/all-zero digests never verify.
    for bad_schema in ("x", "ab", "aaa", "TODO:offset", "TBD:pk", "FIXME:key", "lorem ipsum", "placeholder_key"):
        rep_bs = csi.evaluate_stream_ingest(**_std_bundle(sink_key_schema=bad_schema))
        assert rep_bs["verdict"] == "blocked_ingest_violation", bad_schema
        assert "degenerate_sink_key_schema_refused" in rep_bs["refusals"]
        assert "label_only_idempotency_refused" in rep_bs["refusals"]

    for bad_dig in (
        "sha256:" + "0" * 64,
        "sha256:" + "a" * 64,
        "sha256:" + "01" * 32,
        "sha256:" + "deadbeef" * 8,
    ):
        rep_bd = csi.evaluate_stream_ingest(**_std_bundle(sink_key_digest=bad_dig))
        assert rep_bd["verdict"] == "blocked_ingest_violation", bad_dig
        assert "degenerate_sink_key_digest_refused" in rep_bd["refusals"]
        assert "label_only_idempotency_refused" in rep_bd["refusals"]

    # Benign control: normal composite schema + real digest verifies.
    rep_clean = csi.evaluate_stream_ingest(**_std_bundle(sink_key_schema="event_id:tenant_key:seq"))
    assert rep_clean["verdict"] == "exactly_once_verified"

    # (3a) failure_count absent or 0 with quarantine > 0 is blocked.
    for bad_fc in (None, 0):
        rep_fc = csi.evaluate_stream_ingest(**_std_bundle(sink_quar=2, sink_failures=bad_fc))
        assert rep_fc["verdict"] == "blocked_ingest_violation", bad_fc
        assert "quarantine_without_failure_count_refused" in rep_fc["refusals"]

    # (3b) Ghost zero sink batch never verifies.
    b_ghost = _std_bundle()
    b_ghost["sink_batches"].append(
        csi.build_sink_batch_record(
            sink_batch_id="sb-ghost-run-a1",
            run_id="run-a1",
            source_id="src-events-a1",
            idempotency_mode="deterministic_key_upsert",
            idempotent_claimed=True,
            sink_key_schema="source_id:partition_id:offset",
            sink_key_digest=SINK_DIG,
            unique_sink_key_count=0,
            messages_written=0,
            messages_quarantined=0,
            failure_count=0,
            write_completed_at_utc=T_WRITE,
            recorded_at_utc=T_REC,
        )
    )
    rep_ghost = csi.evaluate_stream_ingest(**b_ghost)
    assert rep_ghost["verdict"] == "blocked_ingest_violation"
    assert "ghost_zero_sink_refused" in rep_ghost["refusals"]
