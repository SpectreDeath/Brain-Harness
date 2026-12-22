"""CDC-lite declared-root watcher & automatic receipt staleness invalidation tests."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
PORTAL_TOOLS = REPO_ROOT / "harness-portal-hub" / "_tools"
if str(PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(PORTAL_TOOLS))

from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.root_watch import (  # noqa: E402
    check_receipt_freshness_against_roots,
    load_roots_map,
    poll_root_changes,
    snapshot_root,
)
from portal_core.connections import bind_connection, bind_root, list_connections, verify_connection  # noqa: E402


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
    bind_root(ws, root_id="ext_case_a", root_path=ext_root, registry_path=reg_path, max_files=10, max_bytes=65536)
    bind_connection(ws, name="case-a", target_path="case_a.json", root_id="ext_case_a", registry_path=reg_path)
    assert list_connections(ws, registry_path=reg_path)["root_count"] == 1

    roots_map = load_roots_map(reg_path)
    state_file = ws / ".compose_state" / "root_watch.json"

    # Initial verified run -> receipt is FRESH
    ver1 = verify_connection(ws, "conn:case-a", registry_path=reg_path)
    receipt_1 = _make_receipt("ext_case_a", "case_a.json", ver1["sha256"], receipt_id="compb:run1")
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
    bind_connection(ws, name="case-a", target_path="case_a.json", root_id="ext_case_a", registry_path=reg_path)
    ver2 = verify_connection(ws, "conn:case-a", registry_path=reg_path)
    receipt_2 = _make_receipt("ext_case_a", "case_a.json", ver2["sha256"], receipt_id="compb:run2")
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
