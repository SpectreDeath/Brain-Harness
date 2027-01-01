"""Permanent negative tests for Kilo #7 Item 0 (kilo #6 residuals)."""

from __future__ import annotations

import math
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import context_compaction as cc  # noqa: E402
from _compose import edit_protocol as ep  # noqa: E402
from _compose import path_guards as pg  # noqa: E402


def test_item02_compaction_defaults_closed_and_blocks_external_investigation() -> None:
    turns = [{"role": "user", "content": "data"}]
    # Absent permission_rules defaults to ask (unknown), headless = deny (blocked)
    r_ask = cc.compact_history(turns, summary_payload=None, permission_rules=None, headless=False)
    assert r_ask["ok"] is False and r_ask["verdict"] == "unknown"
    assert r_ask["permission_decision"]["decision"] == "ask"
    r_hl = cc.compact_history(turns, summary_payload=None, permission_rules=None, headless=True)
    assert r_hl["ok"] is False and r_hl["verdict"] == "blocked"
    assert r_hl["permission_decision"]["decision"] == "deny"
    # Investigation to external NON-may-train endpoint STILL blocked!
    r_ext = cc.compact_history(
        turns, summary_payload=None, endpoint="custom-external-ep", may_train=False, data_class="investigation",
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
    )
    assert r_ext["ok"] is False and r_ext["verdict"] == "blocked"
    assert r_ext["reason"] == "investigation_external_absolute_deny"


def test_item03_diff_filter_quoted_plain_rename_and_headerless() -> None:
    for s in ("auth.yaml", "auth.toml", "session_id.txt", "cookie_jar.json"):
        assert pg.is_secret_file_path(Path(s)) is True, s

    quoted = 'diff --git "a/auth.json" "b/auth.json"\n@@ -1 +1 @@\n-SECRET_Q\n+SECRET_Q2\n'
    assert "SECRET_Q" not in pg.filter_secret_diff_hunks(quoted)

    plain = "--- a/auth.yaml\n+++ b/auth.yaml\n@@ -1 +1 @@\n-PLAIN_SECRET\n+NEW\n"
    assert "PLAIN_SECRET" not in pg.filter_secret_diff_hunks(plain)

    headerless = "@@ -1 +1 @@\n-MYSTERY_BODY\n"
    assert "MYSTERY_BODY" not in pg.filter_secret_diff_hunks(headerless)
    assert "UNKNOWN_DIFF_HEADER" in pg.filter_secret_diff_hunks(headerless)


def test_item04_patch_unlock_rejects_missing_run_id() -> None:
    no_id_rows = [
        {"called_endpoint": "kilo-auto-free", "task_class": "diff-edit", "outcome": "completed", "pass": "true"}
        for _ in range(12)
    ]
    res = ep.is_patch_envelope_unlocked(no_id_rows, "kilo-auto-free")
    assert res["unlocked"] is False
    assert res["diff_passes"] == 0
    assert res["skipped_no_run_id"] == 12


def test_item05_and_06_summary_unverified_sections_redaction_and_malformed_inputs() -> None:
    # NaN / inf / <=0 / string thresholds return unknown
    for bad_t in (math.nan, math.inf, 0, -0.5, 1.5, "0.75", True):
        assert cc.check_compaction_threshold(500, 1000, threshold_pct=bad_t)["status"] == "unknown", bad_t

    # Non-dict turn fails closed instead of crashing
    r_bad = cc.compact_history(["not a dict"], summary_payload=None)
    assert r_bad["ok"] is False and r_bad["verdict"] == "unknown" and r_bad["reason"] == "malformed_turn"

    # Unbound invented decision + secret-shaped literal in summary demotes & redacts
    s = {
        "goal": "",
        "constraints": [],
        "progress": "",
        "decisions": ["invented decision sk-secretliteral999999"],
        "next_steps": [],
    }
    res = cc.compact_history(
        [{"role": "user", "content": "hi"}],
        summary_payload=s,
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
    )
    assert res["ok"] is True
    assert res["verdict"] == "partial"
    assert "decisions" in res["unverified_sections"]
    assert res["secret_redactions_count"] == 1
    assert "sk-secretliteral999999" not in str(res["summary"])
    assert res["seal_kind"] == "unkeyed_sha256_tamper_evident"
