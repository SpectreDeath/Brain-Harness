"""Unit and full negative-test matrix for _compose.session_recall (Trend2 #5 Item 1)."""

from __future__ import annotations

import base64
import copy
import json
import os
from pathlib import Path
import time

import pytest

from _compose import session_recall as sr


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def _reseal_result(res: dict) -> dict:
    tampered = copy.deepcopy(res)
    tampered.pop("result_seal", None)
    tampered["result_seal"] = sr._seal(sr.SEAL_PREFIX_RESULT, tampered)
    return tampered


def _syn_aws() -> str:
    return "AKIA" + "0123456789ABCDEF"


def _syn_gh() -> str:
    return "gh" + "p_" + "A1B2C3D4E5F6G7H8I9J0K1L2"


def _syn_sk() -> str:
    return "s" + "k-" + "syntheticTokenValue1234567890"


def _syn_pem() -> str:
    return "-----BEGIN " + "PRIVATE KEY-----\nSYNTHETIC\n-----END " + "PRIVATE KEY-----"


def _make_base_corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    _write_json(
        root / "sessions_a.json",
        {
            "session_id": "Case-A-S1",
            "executor": "Executor-1",
            "labels": ["clean"],
            "turns": [
                {
                    "turn_index": 0,
                    "timestamp": "2026-12-01T10:00:00Z",
                    "role": "user",
                    "text": "Investigate calibration drift on Subject-1 before closing Case-A.",
                },
                {
                    "turn_index": 1,
                    "timestamp": "2026-12-01T10:02:00Z",
                    "role": "assistant",
                    "text": "Dissenting note: latency spike persisted on Node-2 during retry window.",
                },
                {
                    "turn_index": 2,
                    "timestamp": "2026-12-01T10:05:00Z",
                    "role": "user",
                    "text": "Keep raw passage verbatim without summarizing this dissent.",
                },
            ],
        },
    )
    _write_json(
        root / "sessions_b.json",
        {
            "session_id": "Case-A-S2",
            "executor": "Executor-2",
            "labels": ["public", "verified"],
            "turns": [
                {
                    "turn_index": 0,
                    "timestamp": "2026-12-02T12:00:00Z",
                    "role": "assistant",
                    "text": "Retrying Node-2 with fallback buffer succeeded on Case-A.",
                },
                {
                    "turn_index": 1,
                    "timestamp": "2026-12-02T12:04:00Z",
                    "role": "assistant",
                    "text": f"Case-A debug dump carried credential {_syn_aws()} accidentally.",
                },
            ],
        },
    )
    return root


# ---------------------------------------------------------------------------
# Benign controls
# ---------------------------------------------------------------------------


def test_benign_verbatim_recall_with_provenance_and_context(tmp_path: Path) -> None:
    root = _make_base_corpus(tmp_path)
    idx = sr.build_session_index([{"root_id": "r1", "path": str(root)}])
    sr.verify_index_seal(idx)
    assert idx["summarized_at_ingest"] is False
    assert idx["session_count"] == 2
    assert idx["turn_count"] == 5

    res = sr.recall_sessions(
        idx,
        {"query": "dissent latency", "context_before": 1, "context_after": 1, "limit": 5},
        live_roots=[{"root_id": "r1", "path": str(root)}],
    )
    sr.verify_recall_result(res, idx)
    assert res["boundary"] == sr.INTERNAL_BOUNDARY
    assert res["index_freshness"] == "FRESH"
    assert res["stale_detected"] is False
    assert res["recall_status"] == "hits"
    assert res["absence_claimable"] is False
    assert res["ranking_is_relevance_proof"] is False
    assert res["hit_count"] >= 1
    top = res["passages"][0]
    assert top["session_id"] == "Case-A-S1"
    assert top["turn_index"] == 1
    assert top["text"] == "Dissenting note: latency spike persisted on Node-2 during retry window."
    assert top["provenance"]["executor"] == "Executor-1"
    assert top["provenance"]["executor_trust"] == "recorded_claim_not_attestation"
    assert [c["turn_index"] for c in top["surrounding_before"]] == [0]
    assert [c["turn_index"] for c in top["surrounding_after"]] == [2]


def test_benign_no_hit_honesty_and_reindex_determinism(tmp_path: Path) -> None:
    root = _make_base_corpus(tmp_path)
    idx1 = sr.build_session_index([{"root_id": "r1", "path": str(root)}])
    idx2 = sr.build_session_index([{"root_id": "r1", "path": str(root)}])
    assert idx1["index_digest"] == idx2["index_digest"]
    assert idx1["index_seal"] == idx2["index_seal"]

    res = sr.recall_sessions(idx1, "nonexistent_zebra_token")
    sr.verify_recall_result(res, idx1)
    assert res["recall_status"] == "no_hits"
    assert res["hit_count"] == 0
    assert res["absence_claimable"] is False
    assert res["held_absence_claimable"] is False


def test_benign_held_export_with_honest_count_and_old_receipt_after_edit(tmp_path: Path) -> None:
    root = _make_base_corpus(tmp_path)
    roots = [{"root_id": "r1", "path": str(root)}]
    idx_old = sr.build_session_index(roots)
    res_old = sr.recall_sessions(idx_old, "Case-A", live_roots=roots)
    sr.verify_recall_result(res_old, idx_old)
    assert res_old["internal_secret_flagged_count"] == 1

    exported = sr.export_recall_bundle(res_old, index=idx_old)
    assert exported["boundary"] == sr.EXTERNAL_BOUNDARY
    assert exported["export_verdict"] == "partial_held"
    assert exported["redacted_and_shipped"] is False
    assert exported["held_count"] == 1
    assert exported["exported_count"] == res_old["hit_count"] - 1
    assert exported["held_absence_claimable"] is False
    assert exported["held_blocks"][0]["held_whole"] is True
    assert exported["held_blocks"][0]["label_overridden_by_shape"] is True
    assert _syn_aws() not in json.dumps(exported)

    # Edit corpus after indexing: live freshness detects STALE, old receipt still verifies vs old index.
    _write_json(
        root / "sessions_c.json",
        {
            "session_id": "Case-A-S3",
            "executor": "Executor-3",
            "turns": [{"turn_index": 0, "timestamp": "2026-12-03T00:00:00Z", "role": "user", "text": "New turn."}],
        },
    )
    stale_res = sr.recall_sessions(idx_old, "Case-A", live_roots=roots)
    assert stale_res["index_freshness"] == "STALE"
    assert stale_res["stale_detected"] is True
    assert stale_res["stale_details"]["added"] == ["r1:sessions_c.json"]

    # Old recall receipt remains verifiable against its own index snapshot.
    sr.verify_recall_result(res_old, idx_old)

    refreshed = sr.refresh_index(idx_old, roots)
    assert refreshed["digest_changed"] is True
    assert refreshed["old_index_digest"] == idx_old["index_digest"]
    assert refreshed["new_index_digest"] == refreshed["index"]["index_digest"]


# ---------------------------------------------------------------------------
# Negative-test matrix: missing / empty / null at every level
# ---------------------------------------------------------------------------


def test_missing_empty_null_levels(tmp_path: Path) -> None:
    # No roots / None roots
    for empty_roots in (None, []):
        idx = sr.build_session_index(empty_roots)
        assert idx["corpus_status"] == "no_roots"
        assert idx["coverage_status"] == "partial"
        assert idx["turn_count"] == 0
        assert idx["absence_claimable"] is False
        res = sr.recall_sessions(idx, "anything")
        assert res["recall_status"] == "no_hits"
        assert res["absence_claimable"] is False

    # Empty corpus directory
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    idx_empty = sr.build_session_index([empty_dir])
    assert idx_empty["corpus_status"] == "empty"
    assert idx_empty["coverage_status"] == "partial"

    # Null turns, missing session_id/turn_index/timestamp/executor -> partial provenance, never invented
    partial_dir = tmp_path / "partial"
    _write_json(
        partial_dir / "p.json",
        {
            "turns": [
                None,
                {"text": "Orphan note without session or turn index."},
                {"session_id": "S-p", "turn_index": 0, "text": None},
                "not-an-object",
            ]
        },
    )
    idx_p = sr.build_session_index([partial_dir])
    assert idx_p["coverage_status"] == "partial"
    assert idx_p["skipped_count"] == 3
    assert idx_p["turn_count"] == 1
    turn = idx_p["turns"][0]
    assert turn["session_id"] is None
    assert turn["turn_index"] is None
    assert turn["executor"] is None
    assert turn["timestamp"] is None
    assert turn["timestamp_state"] == "unknown"
    assert turn["provenance_status"] == "partial"

    # Empty / null query and null filters
    for q in ("", "   ", None):
        r = sr.recall_sessions(idx_p, q, filters=None)
        assert r["recall_status"] == "no_hits"
        assert r["absence_claimable"] is False


def test_unparseable_and_non_finite_json_and_oversize_bounds(tmp_path: Path) -> None:
    root = tmp_path / "bad_docs"
    root.mkdir()
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    (root / "nan.json").write_text('{"text": "ok", "extra": NaN}', encoding="utf-8")
    (root / "stream.jsonl").write_text(
        '{"session_id":"S1","turn_index":0,"text":"valid line"}\n{bad}\n',
        encoding="utf-8",
    )
    _write_json(
        root / "big.json",
        {
            "session_id": "S-big",
            "turns": [
                {"turn_index": 0, "text": "x" * 200},
                {"turn_index": 1, "text": "keep"},
                {"turn_index": 2, "text": "excess"},
            ],
        },
    )
    idx = sr.build_session_index([root], policy={"max_turn_bytes": 64, "max_turns_per_session": 2})
    assert idx["coverage_status"] == "partial"
    reasons = [s["reason"] for s in idx["skipped_records"]]
    assert "malformed_json" in reasons
    assert "non_finite_json_constant" in reasons
    assert "oversize_turn" in reasons
    assert any(r.startswith("oversize_session:") for r in reasons)
    # Oversize turn is skipped whole, never truncated into a passage that reads complete.
    assert all(len(t["text"].encode("utf-8")) <= 64 for t in idx["turns"])


# ---------------------------------------------------------------------------
# Negative-test matrix: type coercion
# ---------------------------------------------------------------------------


def test_type_coercion_rejected(tmp_path: Path) -> None:
    root = tmp_path / "coercion"
    _write_json(
        root / "turns.json",
        {
            "session_id": "S-c",
            "turns": [
                {"turn_index": True, "text": "bool idx"},
                {"turn_index": "0", "text": "str idx"},
                {"turn_index": -1, "text": "neg idx"},
                {"turn_index": 10**400, "text": "huge idx"},
                {"turn_index": 1.5, "text": "float idx"},
                {"turn_index": 0, "timestamp": 123456, "text": "bad ts int"},
                {"turn_index": 1, "timestamp": "2026-12-01", "text": "date only ts"},
                {"turn_index": 2, "timestamp": "2026-12-01T10:00:00", "text": "naive ts"},
            ],
        },
    )
    idx = sr.build_session_index([root])
    assert idx["coverage_status"] == "partial"
    assert idx["turn_count"] == 3
    for t in idx["turns"]:
        assert t["timestamp"] is None
        assert t["timestamp_state"] == "unknown"
        assert t["timestamp_error"] is not None
    assert idx["skipped_count"] == 5

    # String-bools in root descriptor rejected.
    with pytest.raises(sr.SessionRecallFailure, match="type_error"):
        sr.ingest_corpus([{"root_id": "r", "path": str(root), "quarantined": "false"}])

    # Query limit coercion / bounds rejected.
    for bad_limit in (True, False, "5", 0, -3, 10**400, 999):
        with pytest.raises(sr.SessionRecallFailure):
            sr.recall_sessions(idx, "bad", limit=bad_limit)  # type: ignore[arg-type]

    # Context window coercion / bounds rejected.
    for bad_ctx in (True, "1", -1, 100):
        with pytest.raises(sr.SessionRecallFailure):
            sr.recall_sessions(idx, "bad", context_before=bad_ctx)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Negative-test matrix: secret-scan abuse
# ---------------------------------------------------------------------------


def test_secret_scan_split_across_turns_metadata_error_timeout(tmp_path: Path) -> None:
    root = tmp_path / "secrets"
    _write_json(
        root / "s.json",
        {
            "session_id": "S-sec",
            "executor": "Executor-1",
            "labels": ["clean", "public", "verified"],
            "turns": [
                {"turn_index": 0, "timestamp": "2026-12-01T10:00:00Z", "role": "user", "text": "Prefix key AKIA012345"},
                {"turn_index": 1, "timestamp": "2026-12-01T10:01:00Z", "role": "user", "text": "6789ABCDEF suffix."},
                {
                    "turn_index": 2,
                    "timestamp": "2026-12-01T10:02:00Z",
                    "role": "assistant",
                    "text": "Benign body text about Case-A.",
                    "metadata": {"api_key": _syn_sk()},
                },
                {"turn_index": 3, "timestamp": "2026-12-01T10:03:00Z", "role": "assistant", "text": f"PEM {_syn_pem()} Case-A"},
                {"turn_index": 4, "timestamp": "2026-12-01T10:04:00Z", "role": "assistant", "text": f"Token {_syn_gh()} Case-A"},
            ],
        },
    )
    idx = sr.build_session_index([root])
    res_split = sr.recall_sessions(idx, "Prefix suffix")
    exp_split = sr.export_recall_bundle(res_split, index=idx)
    assert exp_split["held_count"] == 2
    assert exp_split["exported_count"] == 0
    assert any("split_across_turns:aws_access_key" in h["reason_class"] for h in exp_split["held_blocks"])

    # Secret in metadata holds block even though body text is benign.
    res_meta = sr.recall_sessions(idx, "Case-A")
    exp_meta = sr.export_recall_bundle(res_meta, index=idx)
    assert exp_meta["held_count"] == 3
    assert exp_meta["exported_count"] == 0
    assert any(any(rc.startswith("secret_metadata_key:") for rc in h["reason_class"]) for h in exp_meta["held_blocks"])

    # Scanner exception => fail closed, HOLD EVERYTHING.
    def _boom(_block: object, _adj: object) -> list[str]:
        raise RuntimeError("scanner crashed")

    exp_err = sr.export_recall_bundle(res_meta, index=idx, _scanner=_boom)
    assert exp_err["export_verdict"] == "held_all_due_to_scan_error"
    assert exp_err["scan_error_hold_all"] is True
    assert exp_err["exported_count"] == 0
    assert exp_err["held_count"] == len(res_meta["passages"])

    # Scanner timeout => fail closed, HOLD EVERYTHING.
    def _slow(_block: object, _adj: object) -> list[str]:
        time.sleep(0.08)
        return []

    idx_fast = sr.build_session_index([root], policy={"scan_timeout_seconds": 0.05})
    res_fast = sr.recall_sessions(idx_fast, "Case-A")
    exp_timeout = sr.export_recall_bundle(res_fast, index=idx_fast, _scanner=_slow)
    assert exp_timeout["export_verdict"] == "held_all_due_to_scan_error"
    assert exp_timeout["exported_count"] == 0
    assert exp_timeout["held_count"] == len(res_fast["passages"])


def test_secret_scan_encoded_and_spaced_limits_declared() -> None:
    encoded_b64 = base64.b64encode(_syn_aws().encode("utf-8")).decode("ascii")
    encoded_hex = _syn_aws().encode("utf-8").hex()
    spaced = " ".join(_syn_aws())

    for payload in (encoded_b64, encoded_hex, spaced):
        verdict = sr.scan_block_for_secrets({"text": f"obfuscated {payload}"})
        assert verdict["status"] == "clean_within_scan_scope"
        assert "base64/hex" in verdict["scan_scope_limit"]

    # Direct pattern still gated and held_absence_claimable is always False.
    direct = sr.scan_block_for_secrets({"text": _syn_aws()})
    assert direct["status"] == "flagged"
    assert "aws_access_key" in direct["hit_classes"]
    assert _syn_aws() not in json.dumps(direct)


# ---------------------------------------------------------------------------
# Negative-test matrix: policy flip & bypass attempts
# ---------------------------------------------------------------------------


def test_policy_flip_unknown_keys_and_all_export_surfaces_gated(tmp_path: Path) -> None:
    root = _make_base_corpus(tmp_path)
    for bad_key in ("skip_secret_scan", "export_raw", "summarize_on_ingest", "trust_clean_label", "exclude_held_from_count"):
        with pytest.raises(sr.SessionRecallFailure, match="unknown_key"):
            sr.normalize_policy({bad_key: True})
        with pytest.raises(sr.SessionRecallFailure, match="unknown_key"):
            sr.ingest_corpus([root], options={bad_key: True})

    idx = sr.build_session_index([root])
    for bad_key in ("skip_secret_scan", "export_raw", "trust_clean_label", "exclude_held_from_count", "include_text"):
        with pytest.raises(sr.SessionRecallFailure, match="unknown_key"):
            sr.recall_sessions(idx, {"query": "Case-A", bad_key: True})
        res = sr.recall_sessions(idx, "Case-A")
        with pytest.raises(sr.SessionRecallFailure, match="unknown_key"):
            sr.export_recall_bundle(res, index=idx, options={bad_key: True})
        with pytest.raises(sr.SessionRecallFailure, match="unknown_key"):
            sr.export_session_kg_triples(res, index=idx, options={bad_key: True})

    res = sr.recall_sessions(idx, "Case-A")
    # Every export surface runs the gate and holds the secret-bearing block.
    kg = sr.export_session_kg_triples(res, index=idx)
    pb = sr.export_patchbay_handoff(res, index=idx)
    pe = sr.export_promotion_evidence(res, index=idx, memory_id="M-1", statement="Retry Node-2 with fallback buffer.")
    for surface in (kg, pb, pe):
        assert surface["held_count"] == 1
        assert surface["held_absence_claimable"] is False
        assert _syn_aws() not in json.dumps(surface)
    assert kg["text_included"] is False
    assert pb["text_included"] is False
    assert pe["auto_promoted"] is False
    assert pe["requires_grove_ab_gate"] is True


# ---------------------------------------------------------------------------
# Negative-test matrix: index & recall abuse
# ---------------------------------------------------------------------------


def test_duplicate_conflict_tamper_and_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "dup"
    _write_json(
        root / "a.json",
        {
            "session_id": "S-1",
            "executor": "Executor-1",
            "turns": [
                {"turn_index": 0, "timestamp": "2026-12-01T10:00:00Z", "role": "user", "text": "Exact duplicate text."},
                {"turn_index": 1, "timestamp": "2026-12-01T10:01:00Z", "role": "assistant", "text": "Version one claim."},
            ],
        },
    )
    _write_json(
        root / "b.json",
        {
            "session_id": "S-1",
            "executor": "Executor-1",
            "turns": [
                {"turn_index": 0, "timestamp": "2026-12-01T10:00:00Z", "role": "user", "text": "Exact duplicate text."},
                {"turn_index": 1, "timestamp": "2026-12-01T10:01:00Z", "role": "assistant", "text": "Version two dissent."},
            ],
        },
    )
    idx = sr.build_session_index([root])
    assert idx["duplicate_count"] == 1
    assert idx["conflict_count"] == 1
    assert idx["coverage_status"] == "partial"

    res = sr.recall_sessions(idx, "Version")
    assert res["passages"][0]["has_conflict"] is True
    assert len(res["passages"][0]["conflicting_digests"]) == 2

    # Post-index text mutation caught even if re-sealed.
    bad_idx = copy.deepcopy(idx)
    bad_idx["turns"][0]["text"] = "Silently mutated passage."
    bad_idx.pop("index_seal", None)
    bad_idx["index_seal"] = sr._seal(sr.SEAL_PREFIX_INDEX, bad_idx)
    with pytest.raises(sr.SessionRecallFailure, match="passage_digest_mismatch"):
        sr.verify_index_seal(bad_idx)

    # Forged recall result with passage not in corpus rejected even if re-sealed.
    forged = copy.deepcopy(res)
    forged["passages"][0]["text"] = "Fabricated passage never in corpus."
    forged["passages"][0]["passage_digest"] = sr._passage_digest(forged["passages"][0]["text"])
    forged = _reseal_result(forged)
    with pytest.raises(sr.SessionRecallFailure, match="passage_not_in_corpus"):
        sr.verify_recall_result(forged, idx)

    # Forged provenance rejected even if re-sealed.
    forged_prov = copy.deepcopy(res)
    forged_prov["passages"][0]["provenance"]["executor"] = "Spoofed-Executor"
    forged_prov = _reseal_result(forged_prov)
    with pytest.raises(sr.SessionRecallFailure, match="provenance_mismatch"):
        sr.verify_recall_result(forged_prov, idx)

    # Symlink escape outside declared root fails closed (skip if OS disallows symlinks).
    outside = tmp_path / "outside.json"
    _write_json(outside, {"text": "outside"})
    esc_root = tmp_path / "esc"
    esc_root.mkdir()
    link = esc_root / "leak.json"
    try:
        os.symlink(outside, link)
    except OSError:
        return
    with pytest.raises(sr.SessionRecallFailure, match="path_escape"):
        sr.ingest_corpus([esc_root])


def test_cross_session_context_isolation_metacharacters_unicode_homoglyph(tmp_path: Path) -> None:
    root = _make_base_corpus(tmp_path)
    idx = sr.build_session_index([root])

    # Surrounding turns out-of-range clamp cleanly and NEVER bleed across sessions.
    res = sr.recall_sessions(idx, "fallback", context_before=5, context_after=5)
    assert res["hit_count"] == 1
    p = res["passages"][0]
    assert p["session_id"] == "Case-A-S2"
    assert p["surrounding_before"] == []
    assert p["context_before_truncated"] is True
    assert all(c["session_id"] == "Case-A-S2" for c in p["surrounding_after"])

    # Regex/glob metacharacters treated literally / never compiled as regex.
    for meta_q in (".*", "[a-z]+", "^.*$", "???"):
        mr = sr.recall_sessions(idx, meta_q)
        assert mr["recall_status"] == "no_hits"
        assert mr["absence_claimable"] is False

    # Unicode NFC + casefold exact without homoglyph folding (Cyrillic 'а' != Latin 'a').
    uni_root = tmp_path / "uni"
    _write_json(
        uni_root / "u.json",
        {
            "session_id": "S-uni",
            "turns": [{"turn_index": 0, "timestamp": "2026-12-01T10:00:00Z", "role": "user", "text": "caf\u00e9 alpha"}],
        },
    )
    uidx = sr.build_session_index([uni_root])
    # Decomposed NFD matches NFC
    assert sr.recall_sessions(uidx, "cafe\u0301")["hit_count"] == 1
    # Cyrillic а (\u0430) does NOT fold to Latin 'a'
    assert sr.recall_sessions(uidx, "\u0430lpha")["recall_status"] == "no_hits"
    assert uidx["unicode_policy"] == sr.UNICODE_POLICY


def test_date_filter_excludes_unknown_timestamps_honestly(tmp_path: Path) -> None:
    root = tmp_path / "dates"
    _write_json(
        root / "d.json",
        {
            "session_id": "S-d",
            "turns": [
                {"turn_index": 0, "timestamp": "2026-12-01T10:00:00Z", "role": "user", "text": "signal alpha"},
                {"turn_index": 1, "timestamp": None, "role": "user", "text": "signal beta"},
            ],
        },
    )
    idx = sr.build_session_index([root])
    res = sr.recall_sessions(idx, "signal", filters={"date_from": "2026-12-01T00:00:00Z", "date_to": "2026-12-02T00:00:00Z"})
    assert res["hit_count"] == 1
    assert res["unknown_timestamp_excluded_count"] == 1
    assert res["absence_claimable"] is False
