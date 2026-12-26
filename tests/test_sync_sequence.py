"""Core unit tests & full negative-test matrix for Strata #6 monotonic anti-replay sequence guard."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import sync_sequence as ss  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
ISSUED = "2026-12-26T11:30:00Z"
FUTURE_TS = "2026-12-27T12:00:00Z"

HASH_1 = "sha256:" + ("1" * 64)
HASH_2 = "sha256:" + ("2" * 64)
HASH_3 = "sha256:" + ("3" * 64)
HASH_ALT = "sha256:" + ("9" * 64)


def _state_at_5(**overrides) -> dict:
    kw = dict(
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        last_accepted_sequence=5,
        last_accepted_hash=HASH_2,
        last_accepted_artifact_id="art-v5",
        recorded_versions=[
            {"sequence": 3, "content_hash": HASH_1, "artifact_id": "art-v3"},
            {"sequence": 5, "content_hash": HASH_2, "artifact_id": "art-v5"},
        ],
        updated_at_utc=ISSUED,
    )
    kw.update(overrides)
    return ss.build_guard_state(**kw)


def _art(aid: str, seq: int | None, chash: str | None, **overrides) -> dict:
    kw = dict(
        artifact_id=aid,
        channel="chan-mount-a",
        sequence=seq,
        content_hash=chash,
        issued_at_utc=ISSUED,
        source_surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
    )
    kw.update(overrides)
    return ss.build_artifact_record(**kw)


# ---------------------------------------------------------------------------
# 1. Core transitions: forward, replay, downgrade, conflict, explicit rollback
# ---------------------------------------------------------------------------


def test_forward_replay_downgrade_conflict_and_explicit_rollback() -> None:
    st = _state_at_5()

    # Forward accept (6 > 5)
    r_fwd = ss.evaluate_sync_sequence(
        case_id="case-fwd",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v6", 6, HASH_3)],
    )
    assert r_fwd["verdict"] == "accepted_forward"
    assert r_fwd["accepted_count"] == 1
    assert r_fwd["resulting_state"]["last_accepted_sequence"] == 6
    assert r_fwd["resulting_state"]["last_accepted_hash"] == HASH_3
    assert len(r_fwd["resulting_state"]["recorded_versions"]) == 3
    assert r_fwd["absence_claimable"] is False

    # Replay refused (5 == 5, same hash)
    r_rep = ss.evaluate_sync_sequence(
        case_id="case-rep",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v5-dup", 5, HASH_2, declared_label="latest")],
    )
    assert r_rep["verdict"] == "refused_replay"
    assert r_rep["refused_replay_count"] == 1
    assert r_rep["resulting_state"]["last_accepted_sequence"] == 5
    assert r_rep["label_contradicts_shape"] is True

    # Downgrade refused (4 < 5, even labelled "latest"/"current")
    r_down = ss.evaluate_sync_sequence(
        case_id="case-down",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v4", 4, HASH_1, declared_label="current")],
    )
    assert r_down["verdict"] == "refused_downgrade"
    assert r_down["refused_downgrade_count"] == 1
    assert r_down["resulting_state"]["last_accepted_sequence"] == 5
    assert r_down["label_contradicts_shape"] is True

    # Equal sequence, different hash -> conflict surfaced!
    r_conf = ss.evaluate_sync_sequence(
        case_id="case-conf",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v5-alt", 5, HASH_ALT, declared_label="verified")],
    )
    assert r_conf["verdict"] == "conflict_equal_seq_diff_hash"
    assert r_conf["conflict_count"] == 1
    assert r_conf["resulting_state"]["last_accepted_hash"] == HASH_2
    assert r_conf["label_contradicts_shape"] is True

    # Explicit rollback to recorded v3 (seq=3, HASH_1) with reason & seal.
    rb_req = ss.build_rollback_request(
        rollback_id="rb-to-v3",
        channel="chan-mount-a",
        target_sequence=3,
        target_hash=HASH_1,
        reason="operator-selected-known-good-v3",
        explicit_version_selection=True,
        requested_at_utc=ISSUED,
        source_surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
    )
    r_rb = ss.evaluate_sync_sequence(
        case_id="case-rb",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        rollback_requests=[rb_req],
    )
    assert r_rb["verdict"] == "rollback_recorded"
    assert r_rb["rollback_count"] == 1
    assert r_rb["resulting_state"]["last_accepted_sequence"] == 3
    assert r_rb["resulting_state"]["last_accepted_hash"] == HASH_1
    assert r_rb["resulting_state"]["last_rollback_id"] == "rb-to-v3"
    assert len(r_rb["resulting_state"]["recorded_versions"]) == 2
    assert len(r_rb["rollback_receipts"]) == 1
    assert r_rb["rollback_receipts"][0]["absence_claimable"] is False


# ---------------------------------------------------------------------------
# 2. Missing / empty / null & state loss / explicit re-bootstrap
# ---------------------------------------------------------------------------


def test_missing_empty_null_and_state_loss_unknown() -> None:
    r_empty = ss.evaluate_sync_sequence()
    assert r_empty["verdict"] == "incomplete"
    assert r_empty["absence_claimable"] is False

    # Missing sequence/hash/channel -> unknown, never accepted!
    st = _state_at_5()
    r_miss = ss.evaluate_sync_sequence(
        case_id="case-miss",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[
            _art("art-noseq", None, HASH_3, declared_label="latest"),
            _art("art-nohash", 6, None, declared_label="verified"),
        ],
    )
    assert r_miss["verdict"] == "unknown"
    assert r_miss["unknown_count"] == 2
    assert r_miss["accepted_count"] == 0
    assert r_miss["label_contradicts_shape"] is True

    # State deleted / null -> unknown, NEVER resets to 0!
    r_lost = ss.evaluate_sync_sequence(
        case_id="case-lost-state",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=None,
        artifacts=[_art("art-v1", 1, HASH_1)],
    )
    assert r_lost["verdict"] == "unknown"
    assert r_lost["unknown_count"] == 1
    assert r_lost["resulting_state"] is None

    # Explicit re-bootstrap declared with reason -> bootstrapped_explicit!
    r_boot = ss.evaluate_sync_sequence(
        case_id="case-rebootstrap",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=None,
        artifacts=[_art("art-v1", 1, HASH_1)],
        rebootstrap_declared=True,
        rebootstrap_reason="initial-channel-bootstrap",
    )
    assert r_boot["verdict"] == "bootstrapped_explicit"
    assert r_boot["bootstrapped_count"] == 1
    assert r_boot["resulting_state"]["last_accepted_sequence"] == 1


# ---------------------------------------------------------------------------
# 3. Type coercion, extreme bounds, homoglyphs & policy flips
# ---------------------------------------------------------------------------


def test_type_coercion_bounds_and_policy_flips_blocked() -> None:
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.validate_policy({"require_monotonic_sequence": "false"})
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.validate_policy({"allow_downgrade": "false"})
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.validate_policy({"max_sequence_jump": True})
    with pytest.raises(ss.SyncSequenceFailure, match="out_of_bounds"):
        ss.validate_policy({"max_sequence_jump": 10**400})
    with pytest.raises(ss.SyncSequenceFailure, match="out_of_bounds"):
        ss.validate_policy({"max_sequence_jump": 0})
    with pytest.raises(ss.SyncSequenceFailure, match="out_of_bounds"):
        ss.validate_policy({"max_sequence_jump": -5})
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.build_artifact_record(artifact_id="a1", channel="c1", sequence=True, content_hash=HASH_1)
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.build_artifact_record(artifact_id="a1", channel="c1", sequence=1.5, content_hash=HASH_1)  # type: ignore[arg-type]
    with pytest.raises(ss.SyncSequenceFailure, match="type_error"):
        ss.build_artifact_record(artifact_id="a1", channel="c1", sequence="5", content_hash=HASH_1)  # type: ignore[arg-type]
    with pytest.raises(ss.SyncSequenceFailure, match="out_of_bounds"):
        ss.build_artifact_record(artifact_id="a1", channel="c1", sequence=-1, content_hash=HASH_1)
    with pytest.raises(ss.SyncSequenceFailure, match="out_of_bounds"):
        ss.build_artifact_record(artifact_id="a1", channel="c1", sequence=10**400, content_hash=HASH_1)
    with pytest.raises(ss.SyncSequenceFailure, match="non_finite_json"):
        ss.strict_loads('{"x": NaN}')
    with pytest.raises(ss.SyncSequenceFailure, match="duplicate_json_key"):
        ss.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(ss.SyncSequenceFailure, match="invalid_identifier"):
        ss.build_artifact_record(artifact_id="art-\u0430", channel="c1", sequence=1, content_hash=HASH_1)

    for bad_key in ("allow_any", "skip_sequence", "trust_latest", "ignore_conflict"):
        with pytest.raises(ss.SyncSequenceFailure, match="unknown_policy_key"):
            ss.validate_policy({bad_key: True})
    for field in ("max_sequence_jump", "max_record_age_seconds", "require_monotonic_sequence"):
        with pytest.raises(ss.SyncSequenceFailure, match="null_policy_field"):
            ss.validate_policy({field: None})
    for field, bad_val in (
        ("require_monotonic_sequence", False),
        ("allow_downgrade", True),
        ("allow_replay", True),
        ("allow_silent_rollback", True),
        ("require_explicit_rollback_reason", False),
        ("require_recorded_rollback_target", False),
    ):
        with pytest.raises(ss.SyncSequenceFailure, match="policy_floor_violation"):
            ss.validate_policy({field: bad_val})


# ---------------------------------------------------------------------------
# 4. Rollback abuse, forgery, replay & no-source audit cross-checks
# ---------------------------------------------------------------------------


def test_rollback_abuse_forgery_replay_and_no_source_crosschecks() -> None:
    st = _state_at_5()

    # Silent rewind (explicit_version_selection=False or no reason) refused!
    rb_silent = ss.build_rollback_request(
        rollback_id="rb-silent",
        channel="chan-mount-a",
        target_sequence=3,
        target_hash=HASH_1,
        reason=None,
        explicit_version_selection=False,
        requested_at_utc=ISSUED,
        declared_label="latest",
        source_surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
    )
    r_sil = ss.evaluate_sync_sequence(
        case_id="case-rb-silent",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        rollback_requests=[rb_silent],
    )
    assert r_sil["verdict"] == "refused_rollback"
    assert r_sil["refused_rollback_count"] == 1
    assert r_sil["resulting_state"]["last_accepted_sequence"] == 5
    assert r_sil["label_contradicts_shape"] is True

    # Rollback to unrecorded version refused!
    rb_unrec = ss.build_rollback_request(
        rollback_id="rb-unrec",
        channel="chan-mount-a",
        target_sequence=2,
        target_hash=HASH_ALT,
        reason="try-unrecorded-v2",
        explicit_version_selection=True,
        requested_at_utc=ISSUED,
        source_surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
    )
    r_unr = ss.evaluate_sync_sequence(
        case_id="case-rb-unrec",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        rollback_requests=[rb_unrec],
    )
    assert r_unr["verdict"] == "refused_rollback"
    assert r_unr["record_audits"][0]["status"] == "refused_rollback_unrecorded"

    # Missing/null artifact_seal -> unknown_unsealed, never accepted!
    for mode in ("missing", "null"):
        art = _art("art-noseal", 6, HASH_3, declared_label="latest")
        if mode == "missing":
            del art["artifact_seal"]
        else:
            art["artifact_seal"] = None
        r_us = ss.evaluate_sync_sequence(
            case_id=f"case-noseal-{mode}",
            channel="chan-mount-a",
            surface="knowledge_image_mount",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            prior_state=st,
            artifacts=[art],
        )
        assert r_us["verdict"] == "unknown"
        assert r_us["accepted_count"] == 0
        assert r_us["unknown_count"] == 1
        assert r_us["label_contradicts_shape"] is True

    # Forged state seal rejected!
    bad_st = copy.deepcopy(st)
    bad_st["last_accepted_sequence"] = 1
    with pytest.raises(ss.SyncSequenceFailure, match="forged_state_seal"):
        ss.evaluate_sync_sequence(
            case_id="case-bad-st",
            channel="chan-mount-a",
            surface="knowledge_image_mount",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            prior_state=bad_st,
            artifacts=[_art("art-v2", 2, HASH_3)],
        )

    # Cross-channel / cross-surface / cross-capability / future replay rejected!
    with pytest.raises(ss.SyncSequenceFailure, match="cross_channel_replay"):
        ss.evaluate_sync_sequence(
            case_id="c-xch",
            channel="chan-mount-b",
            surface="knowledge_image_mount",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            prior_state=st,
        )
    with pytest.raises(ss.SyncSequenceFailure, match="cross_surface_replay"):
        ss.evaluate_sync_sequence(
            case_id="c-xsurf",
            channel="chan-mount-a",
            surface="residency_profile",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            prior_state=st,
        )
    with pytest.raises(ss.SyncSequenceFailure, match="cross_capability_replay"):
        ss.evaluate_sync_sequence(
            case_id="c-xcap",
            channel="chan-mount-a",
            surface="knowledge_image_mount",
            fleet_id="fleet-gov-1",
            capability_id="cap-other",
            as_of_utc=AS_OF,
            prior_state=_state_at_5(capability_id="cap-a"),
        )
    with pytest.raises(ss.SyncSequenceFailure, match="future_timestamp"):
        ss.evaluate_sync_sequence(
            case_id="c-future",
            channel="chan-mount-a",
            surface="knowledge_image_mount",
            fleet_id="fleet-gov-1",
            as_of_utc=AS_OF,
            prior_state=st,
            artifacts=[_art("art-fut", 6, HASH_3, issued_at_utc=FUTURE_TS)],
        )

    # Source verification, no-source verification, KG export, and forged re-sealed summary rejection!
    src = dict(
        case_id="case-verify-1",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v6", 6, HASH_3)],
    )
    rep = ss.evaluate_sync_sequence(**src)
    assert ss.verify_sync_sequence_receipt(rep, **src)["verified"] is True
    assert ss.verify_sync_sequence_receipt(rep)["verification_mode"] == "unverifiable_no_source_records"
    kg = ss.export_sync_sequence_kg_triples(rep, verify_source=src)
    assert any(t["predicate"] == "sync_seq_verdict" and t["object"] == "accepted_forward" for t in kg["triples"])

    # Missing seal on KG export raises SyncSequenceFailure, NEVER raw KeyError!
    with pytest.raises(ss.SyncSequenceFailure, match="missing_report_fields"):
        ss.export_sync_sequence_kg_triples({"case_id": "minimal", "verdict": "accepted_forward"})

    # Re-sealed summary flip rejected on ALL no-source surfaces!
    for mut in (
        lambda r: r.update({"accepted_count": 99}),
        lambda r: r.update({"verdict": "refused_downgrade"}),
        lambda r: r.update({"rollback_count": 5}),
    ):
        forged = copy.deepcopy(rep)
        mut(forged)
        forged["evaluation_seal"] = ss.compute_evaluation_seal(forged)
        for fn in (
            ss.verify_sync_sequence_receipt,
            ss.export_sync_sequence_kg_triples,
            ss.project_to_knowledge_image_mount_guard,
            ss.project_to_residency_profile_guard,
        ):
            with pytest.raises(ss.SyncSequenceFailure, match="rederivation_mismatch"):
                fn(forged)


def test_boundary_floor_and_card_parity() -> None:
    pol = ss.validate_policy(
        {
            "max_sequence_jump": ss.MAX_SEQUENCE_JUMP_FLOOR,
            "max_record_age_seconds": ss.MAX_RECORD_AGE_FLOOR,
        }
    )
    st = _state_at_5()
    rep = ss.evaluate_sync_sequence(
        case_id="case-floor",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st,
        artifacts=[_art("art-v6", 6, HASH_3)],
        policy=pol,
        declared_scope="whole_fleet",
    )
    assert rep["verdict"] == "accepted_forward"
    assert rep["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in rep["contradictions"]

    # Determinism: shuffled recorded_versions order yields identical guard state seal & evaluation seal.
    st_rev = _state_at_5(
        recorded_versions=[
            {"sequence": 5, "content_hash": HASH_2, "artifact_id": "art-v5"},
            {"sequence": 3, "content_hash": HASH_1, "artifact_id": "art-v3"},
        ]
    )
    assert st_rev["state_seal"] == st["state_seal"]
    rep_rev = ss.evaluate_sync_sequence(
        case_id="case-floor",
        channel="chan-mount-a",
        surface="knowledge_image_mount",
        fleet_id="fleet-gov-1",
        as_of_utc=AS_OF,
        prior_state=st_rev,
        artifacts=[_art("art-v6", 6, HASH_3)],
        policy=pol,
        declared_scope="whole_fleet",
    )
    assert rep_rev["evaluation_seal"] == rep["evaluation_seal"]

    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.sync_sequence",
        "conflict_equal_seq_diff_hash",
        "absence_claimable: false",
        "live_drive_notes_sync",
        "live_fleet_registry_sync",
        "live_signed_remote_feed",
    ):
        assert marker in c1
