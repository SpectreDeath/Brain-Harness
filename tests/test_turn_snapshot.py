"""Tests for Item 1 (kilo #5): _compose/turn_snapshot.py negative-test matrix."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import agents_registry as ar  # noqa: E402
from _compose import turn_snapshot as ts  # noqa: E402


def test_snapshot_store_inside_repo_refused(tmp_path: Path) -> None:
    snap = ts.capture_snapshot(tmp_path, run_id="r1", turn_id="t1", store_dir=tmp_path / ".snapshots")
    assert snap["ok"] is False
    assert snap["verdict"] == "blocked"
    assert snap["reason"] == "snapshot_store_inside_repo_refused"


def test_snapshot_denominator_secret_exclusion_binary_and_oversized(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    store = tmp_path / "store"
    repo.mkdir()
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8", newline="\n")
    (repo / "credentials.txt").write_text("TOP_SECRET_RAW_VALUE", encoding="utf-8")
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02\x03")
    (repo / "big.txt").write_text("A" * 1024, encoding="utf-8")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "x.pyc").write_bytes(b"\x00\x00")

    snap = ts.capture_snapshot(repo, run_id="r1", turn_id="t0", store_dir=store, max_file_bytes=256)
    d = snap["denominator"]
    assert d["reconciled"] is True
    assert d["text_captured"] == 1
    assert d["secret_named"] == 1
    assert d["binary"] == 1
    assert d["oversized"] == 1
    assert d["ignored"] == 1
    assert d["total_seen"] == 5
    # Oversized demotes verdict to partial
    assert snap["verdict"] == "partial"
    assert snap["reason"] == "oversized_files_present"
    # Secret content NEVER appears in snapshot store metadata or _contents
    assert "TOP_SECRET_RAW_VALUE" not in (store / "r1_t0.json").read_text(encoding="utf-8")
    assert "credentials.txt" not in snap["_contents"]


def test_snapshot_diff_zero_changes_mismatch_and_seal_tamper(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    store = tmp_path / "store"
    repo.mkdir()
    (repo / "app.py").write_text("a = 1\nb = 2\n", encoding="utf-8", newline="\n")

    pre = ts.capture_snapshot(repo, run_id="r1", turn_id="t0", store_dir=store)
    same = ts.capture_snapshot(repo, run_id="r1", turn_id="t1", store_dir=store)
    empty_diff = ts.diff_snapshots(pre, same)
    assert empty_diff["ok"] is True and empty_diff["files_changed"] == 0 and empty_diff["verdict"] == "complete"

    (repo / "app.py").write_text("a = 1\nb = 99\nc = 3\n", encoding="utf-8", newline="\n")
    (repo / "new.txt").write_text("hello\n", encoding="utf-8", newline="\n")
    post = ts.capture_snapshot(repo, run_id="r1", turn_id="t2", store_dir=store)
    diff = ts.diff_snapshots(pre, post, model_claimed_counts={"files_changed": 1, "lines_added": 0, "lines_removed": 0})
    assert diff["ok"] is True
    assert diff["files_changed"] == 2
    assert diff["model_count_mismatch"] is True

    # Tampered seal rejected
    tampered = dict(post)
    tampered["verdict"] = "blocked"
    bad_diff = ts.diff_snapshots(pre, tampered)
    assert bad_diff["ok"] is False and bad_diff["reason"] == "snapshot_seal_mismatch"


def test_revert_drift_plan_ask_deny_and_replay_guard(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    store = tmp_path / "store"
    repo.mkdir()
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8", newline="\n")
    pre = ts.capture_snapshot(repo, run_id="r1", turn_id="t0", store_dir=store)

    (repo / "app.py").write_text("X = 2\n", encoding="utf-8", newline="\n")
    (repo / "created.txt").write_text("temp\n", encoding="utf-8", newline="\n")
    post = ts.capture_snapshot(repo, run_id="r1", turn_id="t1", store_dir=store)

    # Plan/Ask cannot revert even with session allow
    agents = ar.load_agents()["agents"]
    allow_revert = [{"decision": "allow", "tool": "snapshot_revert"}]
    for ag_name in ("plan", "ask"):
        r_deny = ts.revert_to_snapshot(repo, pre, post, permission_rules=allow_revert, agent_record=agents[ag_name])
        assert r_deny["ok"] is False and r_deny["verdict"] == "blocked"

    # Cross-run replay refused
    other_post = dict(post, run_id="r_other")
    other_post["snapshot_seal"] = ts.compute_snapshot_seal(other_post)
    r_rep = ts.revert_to_snapshot(repo, pre, other_post, permission_rules=allow_revert)
    assert r_rep["ok"] is False and r_rep["reason"] == "snapshot_replay_repo_or_run_mismatch"

    # External drift refuses revert
    (repo / "app.py").write_text("X = 999\n", encoding="utf-8", newline="\n")
    r_drift = ts.revert_to_snapshot(repo, pre, post, permission_rules=allow_revert)
    assert r_drift["ok"] is False and r_drift["reason"] == "snapshot_tree_drifted"

    # Restore exact post state -> revert succeeds cleanly
    (repo / "app.py").write_text("X = 2\n", encoding="utf-8", newline="\n")
    r_ok = ts.revert_to_snapshot(repo, pre, post, permission_rules=allow_revert)
    assert r_ok["ok"] is True
    assert (repo / "app.py").read_text(encoding="utf-8") == "X = 1\n"
    assert not (repo / "created.txt").exists()


def test_turn_snapshot_fixture_honest() -> None:
    fx = ts.turn_snapshot_fixture()
    assert set(fx["cases"].keys()) == {"complete", "partial", "unknown", "blocked"}
    for name, case in fx["cases"].items():
        assert case["verdict"] == name
        assert case["absence_claimable"] is False
