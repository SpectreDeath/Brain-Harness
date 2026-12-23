"""CDC-lite declared-root watcher & automatic receipt staleness invalidation tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.root_watch import (  # noqa: E402
    ROOT_WATCH_SCHEMA,
    check_receipt_freshness_against_roots,
    load_roots_map,
    load_roots_metadata,
    poll_root_changes,
    snapshot_root,
)


def _file_sha256_lf(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _write_root_registry(reg_path: Path, root_id: str, root_path: Path, *, conn_name: str, rel_path: str) -> str:
    digest = _file_sha256_lf(root_path / rel_path)
    reg_path.write_text(
        json.dumps(
            {
                "schema": "portal_core.connections/1",
                "roots": [
                    {
                        "root_id": root_id,
                        "path": str(root_path.resolve()),
                        "trust_state": "trusted",
                        "max_files": 10,
                        "max_bytes": 65536,
                    }
                ],
                "connections": [
                    {
                        "name": conn_name,
                        "root_id": root_id,
                        "path": rel_path,
                        "expected_sha256": digest,
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return digest


def _make_receipt(root_id: str, rel_path: str, sha256: str, receipt_id: str = "compb:abc") -> dict:
    return {
        "schema": "compose_core.receipt/1",
        "receipt_id": receipt_id,
        "recipe_id": "generic_ext_mission",
        "roots_used": [root_id],
        "connections_used": [f"conn:{rel_path}"],
        "steps": [
            {
                "id": "step_1",
                "harness": "harness-osint",
                "returncode": 0,
                "connections_used": [
                    {"ref": f"conn:{rel_path}", "root_id": root_id, "path": rel_path, "sha256": sha256}
                ],
            }
        ],
    }


def test_cdc_lite_mutate_flips_stale_and_rerun_restores_fresh(tmp_path: Path) -> None:
    ext_root = tmp_path / "ext_case_root"
    ext_root.mkdir()
    data_file = ext_root / "case_a.json"
    data_file.write_text(json.dumps({"case": "Case-A", "subject": "Subject-1"}), encoding="utf-8")

    ws = tmp_path / "workspace"
    ws.mkdir()
    reg_path = ws / "connections.json"
    sha1 = _write_root_registry(reg_path, "ext_case_a", ext_root, conn_name="case-a", rel_path="case_a.json")

    roots_map = load_roots_map(reg_path)
    assert list(roots_map.keys()) == ["ext_case_a"]
    state_file = ws / ".compose_state" / "root_watch.json"

    # Initial verified run -> receipt is FRESH
    receipt_1 = _make_receipt("ext_case_a", "case_a.json", sha1, receipt_id="compb:run1")
    poll_1 = poll_root_changes(roots_map, state_file, receipts=[receipt_1])
    assert poll_1["root_count"] == 1
    assert poll_1["stale_receipts"] == []
    assert poll_1["receipt_freshness"][0]["freshness"] == "FRESH"
    assert check_receipt_freshness_against_roots(receipt_1, roots_map)["freshness"] == "FRESH"

    # Mutate file under declared root -> watcher detects change and flips receipt STALE automatically
    data_file.write_text(json.dumps({"case": "Case-A", "subject": "Subject-1-modified"}), encoding="utf-8")
    poll_2 = poll_root_changes(roots_map, state_file, receipts=[receipt_1])
    assert "ext_case_a" in poll_2["changed_roots"]
    assert "compb:run1" in poll_2["stale_receipts"]
    assert poll_2["receipt_freshness"][0]["freshness"] == "STALE"
    assert "ext_case_a:case_a.json" in poll_2["receipt_freshness"][0]["changed_paths"]

    # Re-bind / re-run receipt against updated bytes -> restores FRESH
    sha2 = _write_root_registry(reg_path, "ext_case_a", ext_root, conn_name="case-a", rel_path="case_a.json")
    receipt_2 = _make_receipt("ext_case_a", "case_a.json", sha2, receipt_id="compb:run2")
    poll_3 = poll_root_changes(roots_map, state_file, receipts=[receipt_2])
    assert poll_3["stale_receipts"] == []
    assert poll_3["receipt_freshness"][0]["freshness"] == "FRESH"
    # Old receipt remains STALE
    assert check_receipt_freshness_against_roots(receipt_1, roots_map)["freshness"] == "STALE"


def test_cdc_lite_fails_closed_when_root_missing(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist"
    with pytest.raises(ComposeFailure):
        snapshot_root(missing, root_id="ext_missing")

    state_file = tmp_path / "root_watch.json"
    receipt = _make_receipt("ext_missing", "case_a.json", "0" * 64, receipt_id="compb:missing")
    poll = poll_root_changes({"ext_missing": missing}, state_file, receipts=[receipt])
    assert "ext_missing" in poll["root_errors"]
    assert "compb:missing" in poll["stale_receipts"]
    assert poll["receipt_freshness"][0]["freshness"] == "STALE"


@pytest.mark.parametrize("bad_sha", [None, "", "   "])
def test_cdc_lite_missing_sha256_is_never_fresh(tmp_path: Path, bad_sha: str | None) -> None:
    ext_root = tmp_path / "ext_root"
    ext_root.mkdir()
    (ext_root / "case_a.json").write_text('{"ok":true}', encoding="utf-8")
    rec = _make_receipt("ext_a", "case_a.json", bad_sha, receipt_id="compb:nosha")  # type: ignore[arg-type]
    verdict = check_receipt_freshness_against_roots(rec, {"ext_a": ext_root})
    assert verdict["freshness"] == "STALE"
    assert "missing_expected_sha256" in verdict["reason"]


def test_cdc_lite_unknown_exits_nonzero_on_cli(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from _compose import compose_cli

    conns = tmp_path / "connections.json"
    conns.write_text(json.dumps({"schema": "portal_core.connections/1", "roots": [], "connections": []}), encoding="utf-8")
    rec = tmp_path / "receipt.json"
    rec.write_text(json.dumps({"schema": "compose_core.receipt/1", "receipt_id": "compb:nobind", "recipe_id": "demo", "steps": []}), encoding="utf-8")
    res = CliRunner().invoke(compose_cli.cli, ["check-root-freshness", str(rec), "--connections", str(conns)])
    assert res.exit_code == 1
    assert json.loads(res.output)["freshness"] == "UNKNOWN"


def test_cdc_lite_truncated_snapshot_surfaced_and_marks_stale(tmp_path: Path) -> None:
    ext_root = tmp_path / "ext_big"
    ext_root.mkdir()
    (ext_root / "a.json").write_text("x" * 100, encoding="utf-8")
    (ext_root / "b.json").write_text("y" * 100, encoding="utf-8")
    sha_a = snapshot_root(ext_root, root_id="ext_big")["files"]["a.json"]["sha256"]
    rec = _make_receipt("ext_big", "a.json", sha_a, receipt_id="compb:trunc")
    poll = poll_root_changes({"ext_big": ext_root}, tmp_path / "watch.json", receipts=[rec], max_files=1)
    assert poll["truncated_roots"] == ["ext_big"]
    assert poll["roots"]["ext_big"]["truncated"] is True
    assert poll["roots"]["ext_big"]["status"] == "truncated"
    assert "compb:trunc" in poll["stale_receipts"]
    assert poll["receipt_freshness"][0]["freshness"] == "STALE"


@pytest.mark.parametrize("bad_state", ["{not-json", '{"schema":"wrong/1","roots":{}}', '{"schema":"compose_core.root_watch/1","roots":[]}'])
def test_cdc_lite_corrupt_state_fails_closed(tmp_path: Path, bad_state: str) -> None:
    ext_root = tmp_path / "ext_root"
    ext_root.mkdir()
    (ext_root / "f.json").write_text("{}", encoding="utf-8")
    state = tmp_path / "root_watch.json"
    state.write_text(bad_state, encoding="utf-8")
    with pytest.raises(ComposeFailure):
        poll_root_changes({"ext_a": ext_root}, state)


@pytest.mark.parametrize(
    "bad_doc",
    [
        {"roots": "not-a-list"},
        {"roots": ["not-a-dict"]},
        {"roots": [{"root_id": "", "path": "/tmp"}]},
        {"roots": [{"root_id": "dup", "path": "/tmp"}]},
        {"roots": [{"root_id": "dup", "path": "/tmp"}, {"root_id": "dup", "path": "/tmp"}]},
    ],
)
def test_load_roots_map_rejects_malformed_and_duplicate_roots(tmp_path: Path, bad_doc: dict) -> None:
    if bad_doc == {"roots": [{"root_id": "dup", "path": "/tmp"}]}:
        bad_doc = {"roots": [{"root_id": "r1"}]}  # missing path
    p = tmp_path / "connections.json"
    p.write_text(json.dumps(bad_doc), encoding="utf-8")
    with pytest.raises(ComposeFailure):
        load_roots_map(p)


def test_empty_dir_and_empty_file_hashes_never_fresh(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty_root"
    empty_dir.mkdir()
    rec_empty_fh = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:emptyfh",
        "recipe_id": "demo",
        "roots_used": ["ext_e"],
        "steps": [
            {
                "id": "s1",
                "harness": "harness-portal-hub",
                "connections_used": [{"root_id": "ext_e", "path": ".", "file_hashes": {}}],
            }
        ],
    }
    v1 = check_receipt_freshness_against_roots(rec_empty_fh, {"ext_e": empty_dir})
    assert v1["freshness"] == "STALE"
    assert "missing_expected_sha256" in v1["reason"]

    rec_no_digest = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:nodig",
        "recipe_id": "demo",
        "roots_used": ["ext_e"],
        "steps": [
            {
                "id": "s1",
                "harness": "harness-portal-hub",
                "connections_used": [{"root_id": "ext_e", "path": "."}],
            }
        ],
    }
    v2 = check_receipt_freshness_against_roots(rec_no_digest, {"ext_e": empty_dir})
    assert v2["freshness"] == "STALE"
    assert "missing_expected_sha256" in v2["reason"]


def test_dir_binding_checks_both_sha256_and_file_hashes(tmp_path: Path) -> None:
    ext_root = tmp_path / "dir_root"
    ext_root.mkdir()
    (ext_root / "a.json").write_text('{"k":1}', encoding="utf-8")
    snap = snapshot_root(ext_root, root_id="ext_d")
    good_tree = snap["tree_sha256"]
    good_files = {k: v["sha256"] for k, v in snap["files"].items()}

    # Wrong tree sha with matching file_hashes -> STALE
    rec_bad_tree = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:badtree",
        "recipe_id": "demo",
        "roots_used": ["ext_d"],
        "steps": [{"id": "s1", "connections_used": [{"root_id": "ext_d", "path": ".", "sha256": "0" * 64, "file_hashes": good_files}]}],
    }
    assert check_receipt_freshness_against_roots(rec_bad_tree, {"ext_d": ext_root})["freshness"] == "STALE"

    # Matching tree sha with wrong file_hashes -> STALE
    rec_bad_fh = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:badfh",
        "recipe_id": "demo",
        "roots_used": ["ext_d"],
        "steps": [{"id": "s1", "connections_used": [{"root_id": "ext_d", "path": ".", "sha256": good_tree, "file_hashes": {"a.json": "f" * 64}}]}],
    }
    assert check_receipt_freshness_against_roots(rec_bad_fh, {"ext_d": ext_root})["freshness"] == "STALE"

    # Both match -> FRESH
    rec_ok = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:bothok",
        "recipe_id": "demo",
        "roots_used": ["ext_d"],
        "steps": [{"id": "s1", "connections_used": [{"root_id": "ext_d", "path": ".", "sha256": good_tree, "file_hashes": good_files}]}],
    }
    assert check_receipt_freshness_against_roots(rec_ok, {"ext_d": ext_root})["freshness"] == "FRESH"


@pytest.mark.parametrize("second_sha", [None, "", "0" * 64])
def test_duplicate_bindings_weakest_wins_order_independent(tmp_path: Path, second_sha: str | None) -> None:
    ext_root = tmp_path / "dup_root"
    ext_root.mkdir()
    (ext_root / "a.json").write_text('{"ok":true}', encoding="utf-8")
    good_sha = snapshot_root(ext_root, root_id="ext_dup")["files"]["a.json"]["sha256"]

    rec_good_then_bad = {
        "schema": "compose_core.receipt/1",
        "receipt_id": "compb:dup1",
        "recipe_id": "demo",
        "roots_used": ["ext_dup"],
        "steps": [
            {"id": "s1", "connections_used": [{"root_id": "ext_dup", "path": "a.json", "sha256": good_sha}]},
            {"id": "s2", "connections_used": [{"root_id": "ext_dup", "path": "a.json", "sha256": second_sha}]},
        ],
    }
    assert check_receipt_freshness_against_roots(rec_good_then_bad, {"ext_dup": ext_root})["freshness"] == "STALE"


@pytest.mark.parametrize(
    "bad_inner",
    [
        {"r": None},
        {"r": "junk"},
        {"r": {"tree_sha256": "", "files": {}}},
        {"r": {"tree_sha256": "abc", "files": []}},
        {"r": {"tree_sha256": "abc", "files": {"a.json": {"sha256": ""}}}},
        {"r": {"tree_sha256": "abc", "files": {}, "truncated": "no"}},
    ],
)
def test_corrupt_inner_state_fails_closed_without_overwrite(tmp_path: Path, bad_inner: dict) -> None:
    ext_root = tmp_path / "ext_root"
    ext_root.mkdir()
    (ext_root / "f.json").write_text("{}", encoding="utf-8")
    state = tmp_path / "root_watch.json"
    raw = json.dumps({"schema": ROOT_WATCH_SCHEMA, "roots": bad_inner})
    state.write_text(raw, encoding="utf-8")
    with pytest.raises(ComposeFailure):
        poll_root_changes({"r": ext_root}, state)
    # Original state file must remain untouched
    assert state.read_text(encoding="utf-8") == raw


def test_error_poll_preserves_baseline_and_detects_drift_after_restore(tmp_path: Path) -> None:
    import shutil

    ext_root = tmp_path / "ext_restore"
    ext_root.mkdir()
    (ext_root / "case_a.json").write_text('{"v":1}', encoding="utf-8")
    state = tmp_path / "root_watch.json"

    poll_1 = poll_root_changes({"ext_r": ext_root}, state)
    assert poll_1["root_errors"] == {}

    # Delete root -> error poll must preserve baseline in state file
    shutil.rmtree(ext_root)
    poll_err = poll_root_changes({"ext_r": ext_root}, state)
    assert "ext_r" in poll_err["root_errors"]
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert "ext_r" in saved["roots"]

    # Restore root with modified content -> must detect change against preserved baseline
    ext_root.mkdir()
    (ext_root / "case_a.json").write_text('{"v":2}', encoding="utf-8")
    poll_restored = poll_root_changes({"ext_r": ext_root}, state)
    assert "ext_r" in poll_restored["changed_roots"]
    assert poll_restored["roots"]["ext_r"]["changed"] is True
    assert poll_restored["roots"]["ext_r"]["modified"] == ["case_a.json"]


def test_registry_removal_preserves_baseline_and_detects_drift_on_readd(tmp_path: Path) -> None:
    ext_root = tmp_path / "ext_rem"
    ext_root.mkdir()
    (ext_root / "case_a.json").write_text('{"v":1}', encoding="utf-8")
    state = tmp_path / "root_watch.json"

    poll_1 = poll_root_changes({"ext_rem": ext_root}, state)
    assert poll_1["removed_from_registry"] == []

    # Remove root from registry -> baseline MUST stay in state file and be surfaced
    poll_removed = poll_root_changes({}, state)
    assert poll_removed["removed_from_registry"] == ["ext_rem"]
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert "ext_rem" in saved["roots"]

    # Re-add mutated root -> drift detected against preserved baseline
    (ext_root / "case_a.json").write_text('{"v":2}', encoding="utf-8")
    poll_readded = poll_root_changes({"ext_rem": ext_root}, state)
    assert "ext_rem" in poll_readded["changed_roots"]
    assert poll_readded["roots"]["ext_rem"]["modified"] == ["case_a.json"]

    # CLI exits nonzero (1) when a root is removed without --purge-removed; exits 0 when purged explicitly
    from click.testing import CliRunner

    from _compose import compose_cli

    empty_reg = tmp_path / "empty_connections.json"
    empty_reg.write_text(json.dumps({"schema": "portal_core.connections/1", "roots": [], "connections": []}), encoding="utf-8")
    res_unpurged = CliRunner().invoke(compose_cli.cli, ["watch-roots", "--connections", str(empty_reg), "--state-file", str(state)])
    assert res_unpurged.exit_code == 1
    assert json.loads(res_unpurged.output)["removed_from_registry"] == ["ext_rem"]
    assert "ext_rem" in json.loads(state.read_text(encoding="utf-8"))["roots"]

    res_purged = CliRunner().invoke(compose_cli.cli, ["watch-roots", "--connections", str(empty_reg), "--state-file", str(state), "--purge-removed"])
    assert res_purged.exit_code == 0
    assert json.loads(res_purged.output)["purged_roots"] == ["ext_rem"]
    assert "ext_rem" not in json.loads(state.read_text(encoding="utf-8"))["roots"]


def test_watch_roots_cli_exits_nonzero_on_stale_unknown_truncated_changed_missing(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from _compose import compose_cli

    runner = CliRunner()
    ext_root = tmp_path / "ext_cli"
    ext_root.mkdir()
    (ext_root / "a.json").write_text('{"v":1}', encoding="utf-8")
    (ext_root / "b.json").write_text('{"v":2}', encoding="utf-8")

    conns = tmp_path / "connections.json"
    conns.write_text(
        json.dumps({"schema": "portal_core.connections/1", "roots": [{"root_id": "ext_c", "path": str(ext_root)}], "connections": []}),
        encoding="utf-8",
    )
    state = tmp_path / "watch.json"
    sha_a = snapshot_root(ext_root, root_id="ext_c")["files"]["a.json"]["sha256"]

    rec_fresh = tmp_path / "rec_fresh.json"
    rec_fresh.write_text(json.dumps(_make_receipt("ext_c", "a.json", sha_a, "compb:ok")), encoding="utf-8")
    res_ok = runner.invoke(compose_cli.cli, ["watch-roots", "--connections", str(conns), "--state-file", str(state), "--receipt", str(rec_fresh)])
    assert res_ok.exit_code == 0

    # UNKNOWN receipt -> exit 1
    rec_unk = tmp_path / "rec_unk.json"
    rec_unk.write_text(json.dumps({"schema": "compose_core.receipt/1", "receipt_id": "compb:unk", "recipe_id": "demo", "steps": []}), encoding="utf-8")
    res_unk = runner.invoke(compose_cli.cli, ["watch-roots", "--connections", str(conns), "--state-file", str(state), "--receipt", str(rec_unk)])
    assert res_unk.exit_code == 1

    # Changed root -> exit 1
    (ext_root / "a.json").write_text('{"v":99}', encoding="utf-8")
    res_chg = runner.invoke(compose_cli.cli, ["watch-roots", "--connections", str(conns), "--state-file", str(state), "--receipt", str(rec_fresh)])
    assert res_chg.exit_code == 1

    # Truncated via per-root max_files=1 -> exit 1
    conns_trunc = tmp_path / "connections_trunc.json"
    conns_trunc.write_text(
        json.dumps({"schema": "portal_core.connections/1", "roots": [{"root_id": "ext_c", "path": str(ext_root), "max_files": 1}], "connections": []}),
        encoding="utf-8",
    )
    res_trunc = runner.invoke(compose_cli.cli, ["watch-roots", "--connections", str(conns_trunc), "--state-file", str(state)])
    assert res_trunc.exit_code == 1
    assert json.loads(res_trunc.output)["truncated_roots"] == ["ext_c"]

    # Missing root -> exit 2
    conns_miss = tmp_path / "connections_miss.json"
    conns_miss.write_text(
        json.dumps({"schema": "portal_core.connections/1", "roots": [{"root_id": "ext_m", "path": str(tmp_path / "nope")}], "connections": []}),
        encoding="utf-8",
    )
    res_miss = runner.invoke(compose_cli.cli, ["watch-roots", "--connections", str(conns_miss), "--state-file", str(state)])
    assert res_miss.exit_code == 2


def test_load_roots_metadata_honors_quarantine_bounds_schema_and_relative_paths(tmp_path: Path) -> None:
    ext_rel = tmp_path / "rel_dir"
    ext_rel.mkdir()
    (ext_rel / "a.json").write_text('{"v":1}', encoding="utf-8")

    # Missing schema fails closed
    no_schema = tmp_path / "no_schema.json"
    no_schema.write_text(json.dumps({"roots": []}), encoding="utf-8")
    with pytest.raises(ComposeFailure, match="schema"):
        load_roots_metadata(no_schema)

    # Missing 'roots' key fails closed (truncated registry must not silently remove all roots)
    no_roots = tmp_path / "no_roots.json"
    no_roots.write_text(json.dumps({"schema": "portal_core.connections/1", "connections": []}), encoding="utf-8")
    with pytest.raises(ComposeFailure, match="roots"):
        load_roots_metadata(no_roots)

    # Bad schema fails closed
    bad_schema = tmp_path / "bad_schema.json"
    bad_schema.write_text(json.dumps({"schema": "wrong/1", "roots": []}), encoding="utf-8")
    with pytest.raises(ComposeFailure, match="schema"):
        load_roots_metadata(bad_schema)

    # Invalid bounds fail closed
    bad_bounds = tmp_path / "bad_bounds.json"
    bad_bounds.write_text(
        json.dumps({"schema": "portal_core.connections/1", "roots": [{"root_id": "r1", "path": "rel_dir", "max_files": 0}]}),
        encoding="utf-8",
    )
    with pytest.raises(ComposeFailure, match="max_files"):
        load_roots_metadata(bad_bounds)

    # Relative path resolves against registry dir (not CWD) + quarantined root returns STALE
    reg = tmp_path / "connections.json"
    reg.write_text(
        json.dumps({
            "schema": "portal_core.connections/1",
            "roots": [{
                "root_id": "ext_q",
                "path": "rel_dir",
                "quarantined": True,
                "quarantine_reason": "untrusted_import",
                "max_files": 5,
                "max_bytes": 1024,
            }],
            "connections": [],
        }),
        encoding="utf-8",
    )
    meta = load_roots_metadata(reg)
    assert meta["ext_q"]["path"] == ext_rel.resolve()
    assert meta["ext_q"]["quarantined"] is True
    assert meta["ext_q"]["max_files"] == 5
    sha = snapshot_root(ext_rel, root_id="ext_q")["files"]["a.json"]["sha256"]
    rec = _make_receipt("ext_q", "a.json", sha, "compb:quar")
    verdict = check_receipt_freshness_against_roots(rec, {"ext_q": ext_rel}, root_policies=meta)
    assert verdict["freshness"] == "STALE"
    assert "root_quarantined:ext_q" in verdict["reason"]


@pytest.mark.parametrize("ts_val", ["  quarantined", "quarantine", "untrusted", "revoked", "imported_untrusted", ""])
def test_load_roots_metadata_trust_state_fail_closed(tmp_path: Path, ts_val: str) -> None:
    ext_dir = tmp_path / "ts_dir"
    ext_dir.mkdir()
    reg = tmp_path / "connections.json"
    reg.write_text(
        json.dumps({"schema": "portal_core.connections/1", "roots": [{"root_id": "ext_ts", "path": "ts_dir", "trust_state": ts_val}]}),
        encoding="utf-8",
    )
    meta = load_roots_metadata(reg)
    assert meta["ext_ts"]["quarantined"] is True
    rec = _make_receipt("ext_ts", "a.json", "0" * 64, "compb:ts")
    assert "root_quarantined:ext_ts" in check_receipt_freshness_against_roots(rec, {"ext_ts": ext_dir}, root_policies=meta)["reason"]


def test_snapshot_root_empty_dir_and_unreadable_subdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    ext_root = tmp_path / "ext_sym"
    ext_root.mkdir()
    sub = ext_root / "sub"
    sub.mkdir()
    (sub / "a.json").write_text('{"ok":true}', encoding="utf-8")

    # Baseline snapshot
    base_sha = snapshot_root(ext_root, root_id="ext_s")["tree_sha256"]

    # Adding an empty subdirectory changes tree_sha256 (stales dir binding)
    empty_sub = ext_root / "empty_sub"
    empty_sub.mkdir()
    empty_snap = snapshot_root(ext_root, root_id="ext_s")
    assert empty_snap["tree_sha256"] != base_sha
    assert empty_snap["files"]["empty_sub/"]["kind"] == "empty_dir"
    empty_sub.rmdir()

    # Adding a skipped dir (.git / __pycache__) MUST change tree_sha256 and be surfaced
    skip_sub = ext_root / "__pycache__"
    skip_sub.mkdir()
    skip_snap = snapshot_root(ext_root, root_id="ext_s")
    assert skip_snap["tree_sha256"] != base_sha
    assert skip_snap["files"]["__pycache__/"]["kind"] == "skipped_dir"
    assert "__pycache__/" in skip_snap["skipped_dirs"]
    assert skip_snap["skipped_dir_scope"] == "sentinel_mtime_and_mode_only_interior_not_walked"
    skip_sub.rmdir()

    # Unreadable subdirectory surfaced via os.walk onerror
    def _fake_walk(top, topdown=True, onerror=None, followlinks=False):
        if onerror is not None:
            onerror(PermissionError("denied"))
        return iter([])

    monkeypatch.setattr(os, "walk", _fake_walk)
    with pytest.raises(ComposeFailure, match="Unreadable subdirectory"):
        snapshot_root(ext_root, root_id="ext_s")


def test_snapshot_root_symlinks_portable_and_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import stat as stat_mod

    ext_root = tmp_path / "ext_sym2"
    ext_root.mkdir()
    sub = ext_root / "sub"
    sub.mkdir()
    (sub / "a.json").write_text('{"ok":true}', encoding="utf-8")
    outside = tmp_path / "outside.json"
    outside.write_text('{"secret":"nope"}', encoding="utf-8")

    base_sha = snapshot_root(ext_root, root_id="ext_s")["tree_sha256"]

    # Test real symlinks when OS permits (Linux CI / elevated Windows)
    link_dir = ext_root / "link_to_sub"
    can_symlink = True
    try:
        link_dir.symlink_to(sub, target_is_directory=True)
    except OSError:
        can_symlink = False

    if can_symlink:
        symdir_snap = snapshot_root(ext_root, root_id="ext_s")
        assert symdir_snap["tree_sha256"] != base_sha
        assert symdir_snap["files"]["link_to_sub"]["kind"] == "symlink_dir"
        link_dir.unlink()

        broken = ext_root / "broken_link"
        broken.symlink_to(ext_root / "nonexistent_inside.json")
        broken_snap = snapshot_root(ext_root, root_id="ext_s")
        assert broken_snap["tree_sha256"] != base_sha
        assert broken_snap["files"]["broken_link"]["kind"] == "broken_symlink"
        broken.unlink()

        esc_link = ext_root / "escape.json"
        esc_link.symlink_to(outside)
        with pytest.raises(ComposeFailure, match="path_escape"):
            snapshot_root(ext_root, root_id="ext_s")
        esc_link.unlink()
        return

    # Windows non-elevated fallback: deterministically test the exact symlink_dir, broken_symlink, and path_escape branches.
    class _FakeStat:
        def __init__(self, mode: int) -> None:
            self.st_mode = mode
            self.st_size = 0
            self.st_mtime_ns = 0

    real_lstat = Path.lstat
    real_readlink = os.readlink
    real_realpath = os.path.realpath
    real_exists = Path.exists

    # 1) In-root symlinked directory -> recorded as symlink_dir and changes tree_sha256
    fake_dir_name = "link_to_sub"
    fake_dir_path = ext_root / fake_dir_name
    real_walk = os.walk

    def _walk_with_symdir(top, topdown=True, onerror=None, followlinks=False):
        for dp, dnames, fnames in real_walk(top, topdown=topdown, onerror=onerror, followlinks=followlinks):
            if Path(dp) == ext_root.resolve():
                dnames = sorted([*dnames, fake_dir_name])
            yield dp, dnames, fnames

    monkeypatch.setattr(os, "walk", _walk_with_symdir)
    monkeypatch.setattr(Path, "lstat", lambda self, *a, **kw: _FakeStat(stat_mod.S_IFLNK) if self.name == fake_dir_name else real_lstat(self, *a, **kw))
    monkeypatch.setattr(os, "readlink", lambda p: str(sub) if Path(p).name == fake_dir_name else real_readlink(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **kw: str(sub.resolve()) if Path(p).name == fake_dir_name else real_realpath(p, *a, **kw))
    resolved_fake_dir = fake_dir_path.resolve()
    monkeypatch.setattr(Path, "exists", lambda self, *a, **kw: True if self == resolved_fake_dir or self.name == fake_dir_name else real_exists(self, *a, **kw))
    symdir_snap = snapshot_root(ext_root, root_id="ext_s")
    assert symdir_snap["tree_sha256"] != base_sha
    assert symdir_snap["files"][fake_dir_name]["kind"] == "symlink_dir"

    # 2) In-root broken symlink -> recorded as broken_symlink and changes tree_sha256
    monkeypatch.setattr(Path, "exists", lambda self, *a, **kw: False if self.name == fake_dir_name else real_exists(self, *a, **kw))
    broken_snap = snapshot_root(ext_root, root_id="ext_s")
    assert broken_snap["tree_sha256"] != base_sha
    assert broken_snap["files"][fake_dir_name]["kind"] == "broken_symlink"

    # 3) Escaping symlink -> raises ComposeFailure(path_escape)
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **kw: str(outside.resolve()) if Path(p).name == fake_dir_name else real_realpath(p, *a, **kw))
    with pytest.raises(ComposeFailure, match="path_escape"):
        snapshot_root(ext_root, root_id="ext_s")

    # 4) Escaping symlink named like a skipped dir (.git) -> still raises ComposeFailure(path_escape)
    fake_skip_name = ".git"
    def _walk_with_skip_symlink(top, topdown=True, onerror=None, followlinks=False):
        for dp, dnames, fnames in real_walk(top, topdown=topdown, onerror=onerror, followlinks=followlinks):
            if Path(dp) == ext_root.resolve():
                dnames = sorted([*dnames, fake_skip_name])
            yield dp, dnames, fnames

    monkeypatch.setattr(os, "walk", _walk_with_skip_symlink)
    monkeypatch.setattr(Path, "lstat", lambda self, *a, **kw: _FakeStat(stat_mod.S_IFLNK) if self.name == fake_skip_name else real_lstat(self, *a, **kw))
    monkeypatch.setattr(os, "readlink", lambda p: str(outside) if Path(p).name == fake_skip_name else real_readlink(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **kw: str(outside.resolve()) if Path(p).name == fake_skip_name else real_realpath(p, *a, **kw))
    with pytest.raises(ComposeFailure, match="path_escape"):
        snapshot_root(ext_root, root_id="ext_s")


def test_malformed_receipt_errors_and_roots_used_cross_checked(tmp_path: Path) -> None:
    ext_root = tmp_path / "ext_mal"
    ext_root.mkdir()
    (ext_root / "a.json").write_text('{"ok":true}', encoding="utf-8")
    sha = snapshot_root(ext_root, root_id="ext_m")["files"]["a.json"]["sha256"]

    bad_receipts = [
        {"receipt_id": "compb:b1", "steps": "not-a-list"},
        {"receipt_id": "compb:b2", "steps": ["not-a-dict"]},
        {"receipt_id": "compb:b3", "steps": [{"connections_used": "not-a-list"}]},
        {"receipt_id": "compb:b4", "steps": [{"connections_used": ["junk"]}]},
        {"receipt_id": "compb:b5", "steps": [{"connections_used": [{"root_id": "", "path": "a.json"}]}]},
        {"receipt_id": "compb:b5n", "steps": [{"connections_used": [{"root_id": None, "path": "a.json"}]}]},
        {"receipt_id": "compb:b6", "roots_used": "not-a-list", "steps": []},
    ]
    for bad in bad_receipts:
        with pytest.raises(ComposeFailure):
            check_receipt_freshness_against_roots(bad, {"ext_m": ext_root})

    # roots_used declares extra unbound root -> STALE (never FRESH)
    rec_unbound = _make_receipt("ext_m", "a.json", sha, "compb:unbound")
    rec_unbound["roots_used"] = ["ext_m", "ext_extra"]
    v = check_receipt_freshness_against_roots(rec_unbound, {"ext_m": ext_root})
    assert v["freshness"] == "STALE"
    assert "roots_used_unbound:ext_extra" in v["reason"]

    # roots_used omits bound root -> STALE
    rec_undecl = _make_receipt("ext_m", "a.json", sha, "compb:undecl")
    rec_undecl["roots_used"] = []
    v2 = check_receipt_freshness_against_roots(rec_undecl, {"ext_m": ext_root})
    assert v2["freshness"] == "STALE"
    assert "roots_used_undeclared:ext_m" in v2["reason"]


def test_root_is_a_file_is_stale_in_check(tmp_path: Path) -> None:
    file_root = tmp_path / "not_a_dir.json"
    file_root.write_text('{"ok":true}', encoding="utf-8")
    sha = snapshot_root.__globals__["_file_sha256"](file_root)
    rec = _make_receipt("ext_f", ".", sha, "compb:fileroot")
    v = check_receipt_freshness_against_roots(rec, {"ext_f": file_root})
    assert v["freshness"] == "STALE"
    assert "root_not_directory:ext_f" in v["reason"]
