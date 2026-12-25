"""Tests for pure-stdlib gov_core.task_workspace isolated workspaces & full negative-test matrix."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
FIXTURES_DIR = HARNESS_ROOT / "fixtures"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (  # noqa: E402
    TASK_WORKSPACE_REPORT_SCHEMA,
    TASK_WORKSPACE_SCHEMA,
    TargetFailure,
    WorkspaceBudgets,
    compute_manifest_seal,
    compute_packet_seal,
    compute_workspace_receipt_seal,
    create_task_workspace,
    diff_task_workspace,
    discard_task_workspace,
    evaluate_change_packet,
    evaluate_task_workspace_manifest,
    inspect_gov_bundle,
    promote_task_workspace,
    restore_task_workspace,
    run_task_workspace_manifest,
    verify_workspace_manifest,
    verify_workspace_receipt,
)

NOW_UTC = "2026-12-25T15:00:00Z"


def _make_sample_root(base: Path, name: str = "root") -> Path:
    root = base / name
    (root / "sub").mkdir(parents=True, exist_ok=True)
    (root / "alpha.txt").write_text("alpha v1\n", encoding="utf-8", newline="\n")
    (root / "beta.txt").write_text("beta v1\n", encoding="utf-8", newline="\n")
    (root / "sub" / "gamma.txt").write_text("gamma v1\n", encoding="utf-8", newline="\n")
    return root


def _simulate_or_create_symlink(target: Path, link: Path, monkeypatch: pytest.MonkeyPatch, *, is_dir: bool = False) -> bool:
    """Create a real OS symlink when permitted; otherwise monkeypatch os link checks deterministically."""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=is_dir)
        return True
    except OSError:
        if is_dir:
            link.mkdir(parents=True, exist_ok=True)
        else:
            link.write_text("# symlink placeholder\n", encoding="utf-8")
        orig_islink = os.path.islink
        orig_readlink = os.readlink
        orig_realpath = os.path.realpath
        link_norm = os.path.normcase(os.path.abspath(str(link)))
        target_str = str(target)

        def _fake_islink(p: object) -> bool:
            if os.path.normcase(os.path.abspath(os.fspath(p))) == link_norm:
                return True
            return orig_islink(p)

        def _fake_readlink(p: object) -> str:
            if os.path.normcase(os.path.abspath(os.fspath(p))) == link_norm:
                return target_str
            return orig_readlink(p)

        def _fake_realpath(p: object) -> str:
            if os.path.normcase(os.path.abspath(os.fspath(p))) == link_norm:
                return orig_realpath(target_str)
            return orig_realpath(p)

        monkeypatch.setattr(os.path, "islink", _fake_islink)
        monkeypatch.setattr(os, "readlink", _fake_readlink)
        monkeypatch.setattr(os.path, "realpath", _fake_realpath)
        return False


def test_roundtrip_snapshot_mutate_diff_promote_restore_discard(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(
        root,
        ws,
        root_id="root-01",
        task_id="task-01",
        workspace_id="ws-01",
        actor="agent-alpha",
        now_utc=NOW_UTC,
    )
    orig_tree = created["manifest"]["tree_sha256"]
    assert created["sandbox_claim"] is False
    assert created["coverage"]["status"] == "complete"
    assert created["coverage"]["absence_claimable"] is True
    assert created["receipt"]["action"] == "create"
    assert created["receipt"]["sandbox_claim"] is False

    # Mutate freely in isolated work/ copy; live root stays untouched.
    (ws / "work" / "alpha.txt").write_text("alpha v2\n", encoding="utf-8", newline="\n")
    (ws / "work" / "unowned.txt").write_text("scratch\n", encoding="utf-8", newline="\n")
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"
    assert not (root / "unowned.txt").exists()

    diff = diff_task_workspace(ws, now_utc=NOW_UTC)
    assert diff["diff_scope"] == "git_unified_only"
    assert diff["diff_complete"] is True
    assert diff["modified"] == ["alpha.txt"]
    assert diff["added"] == ["unowned.txt"]
    assert "diff --git a/alpha.txt b/alpha.txt" in diff["diff_text"]

    # Promote ONLY owned list (alpha.txt); unowned.txt must NOT sync to root.
    promoted = promote_task_workspace(
        ws,
        root,
        owned_files=["alpha.txt"],
        actor="agent-alpha",
        receipt=created["receipt"],
        now_utc=NOW_UTC,
    )
    assert promoted["promoted_files"] == ["alpha.txt"]
    assert promoted["unpromoted_workspace_changes"] == ["unowned.txt"]
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v2\n"
    assert not (root / "unowned.txt").exists()
    assert promoted["receipt"]["action"] == "promote"

    # Restore bound to promote receipt -> root tree hash equals original snapshot.
    restored = restore_task_workspace(
        ws,
        root,
        receipt=promoted["receipt"],
        actor="agent-alpha",
        now_utc=NOW_UTC,
    )
    assert restored["restored_tree_sha256"] == orig_tree
    assert restored["tree_verified_full"] is True
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"
    assert restored["receipt"]["action"] == "restore"

    # Discard removes work/ and baseline/ without touching root.
    discarded = discard_task_workspace(ws, actor="agent-alpha", now_utc=NOW_UTC)
    assert discarded["status"] == "discarded"
    assert not (ws / "work").exists()
    assert not (ws / "baseline").exists()
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"
    assert discarded["receipt"]["action"] == "discard"


def test_diff_is_change_packet_compatible(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    create_task_workspace(root, ws, root_id="root-cp", task_id="task-cp", now_utc=NOW_UTC)
    (ws / "work" / "alpha.txt").write_text("alpha updated\n", encoding="utf-8", newline="\n")
    diff = diff_task_workspace(ws, now_utc=NOW_UTC)
    diff_file = tmp_path / "ws.diff"
    diff_file.write_text(diff["diff_text"], encoding="utf-8", newline="\n")

    spec = {
        "packet_id": "pkt-from-ws",
        "label": "Packet built from workspace diff",
        "declared_status": None,
        "fail_on_overclaim": True,
        "require_packet_seal": True,
        "files_root": "ws/work",
        "diff_file": "ws.diff",
        "diff_sha256": diff["diff_sha256"],
        "receipt_files": [],
        "files": diff["files"],
        "tests": [],
        "claims": [{"claim_id": "c1", "text": "alpha updated", "files": ["alpha.txt"], "tests": [], "receipts": []}],
    }
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=tmp_path)
    env = evaluate_change_packet(spec, base_dir=tmp_path)
    data = env["facets"]["change_packet"]["data"]
    assert data["diff"]["verified"] is True
    assert data["seal_verified"] is True


def test_pipeline_manifest_kg_triples_cli_and_limitations() -> None:
    manifest_path = FIXTURES_DIR / "task_workspace_manifest.json"
    report = run_task_workspace_manifest(manifest_path)
    assert report["schema"] == TASK_WORKSPACE_REPORT_SCHEMA
    assert report["workspace_id"] == "task-ws-01"
    assert report["roundtrip_verified"] is True
    assert report["discarded"] is True
    assert report["sandbox_claim"] is False
    assert report["receipt_count"] == 4
    assert report["kg_triples_count"] >= 20
    assert inspect_gov_bundle(report["bundle"], verify=True)["case_id"] == "task-ws-01"

    # Ensure KG triples record sandbox_claim=false and all lifecycle receipts.
    triples = report["kg_triples"]["triples"]
    preds = {(t["predicate"], t["object"]) for t in triples}
    assert ("has_sandbox_claim", "false") in preds
    assert ("has_roundtrip_verified", "true") in preds
    assert ("has_receipt_action", "create") in preds
    assert ("has_receipt_action", "promote") in preds
    assert ("has_receipt_action", "restore") in preds
    assert ("has_receipt_action", "discard") in preds

    # Ensure CARD.md and envelope limitations explicitly state NOT a sandbox/container & unkeyed seals.
    spec = json.loads(manifest_path.read_text(encoding="utf-8"))
    env = evaluate_task_workspace_manifest(spec, base_dir=manifest_path.parent)
    assert env["facets"]["task_workspace"]["data"]["schema"] == TASK_WORKSPACE_SCHEMA
    lims_text = " ".join(env["limitations"]).lower()
    assert "not a security sandbox or container" in lims_text
    assert "unkeyed sha-256" in lims_text

    card_text = (HARNESS_ROOT / "CARD.md").read_text(encoding="utf-8").lower()
    assert "not a security sandbox or container" in card_text
    assert "unkeyed sha-256" in card_text

    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "task-workspace", str(manifest_path), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_out = json.loads(proc.stdout)
    assert cli_out["workspace_id"] == "task-ws-01"
    assert cli_out["roundtrip_verified"] is True


def test_matrix_missing_empty_null_and_empty_root_unknown(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    # Missing, empty, null, and non-directory roots refused.
    for bad_root in (None, "", "   ", tmp_path / "does_not_exist"):
        with pytest.raises(TargetFailure):
            create_task_workspace(bad_root, ws, root_id="r", task_id="t")  # type: ignore[arg-type]
    reg_file = tmp_path / "plain.txt"
    reg_file.write_text("hi\n", encoding="utf-8")
    with pytest.raises(TargetFailure):
        create_task_workspace(reg_file, ws, root_id="r", task_id="t")

    # Missing, empty, null manifests refused.
    for bad_manifest in (None, {}, {"schema": "wrong/1"}):
        with pytest.raises(TargetFailure):
            verify_workspace_manifest(bad_manifest)

    # Empty root snapshot is unknown coverage; absence NOT claimable.
    empty_root = tmp_path / "empty_root"
    empty_root.mkdir()
    created = create_task_workspace(empty_root, tmp_path / "ws_empty", root_id="r-empty", task_id="t-empty", now_utc=NOW_UTC)
    assert created["empty_root"] is True
    assert created["coverage"]["status"] == "unknown"
    assert created["coverage"]["absence_claimable"] is False

    # Missing/empty promote file list refused.
    root = _make_sample_root(tmp_path)
    ws_p = tmp_path / "ws_p"
    c2 = create_task_workspace(root, ws_p, root_id="r-p", task_id="t-p", now_utc=NOW_UTC)
    (ws_p / "work" / "alpha.txt").write_text("changed\n", encoding="utf-8")
    for bad_list in (None, []):
        with pytest.raises(TargetFailure):
            promote_task_workspace(ws_p, root, owned_files=bad_list, receipt=c2["receipt"], now_utc=NOW_UTC)


@pytest.mark.parametrize(
    "bad_path",
    [
        "../secret.txt",
        "sub/../../escape.txt",
        "%2e%2e%2fsecret.txt",
        "%2E%2E/secret.txt",
        "sub%5cfile.txt",
        "sub\\file.txt",
        "..\\secret.txt",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "a\x00b.txt",
        "a//b.txt",
        "./alpha.txt",
    ],
)
def test_matrix_path_traversal_encoded_backslash_and_absolute_refused(tmp_path: Path, bad_path: str) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-path", task_id="t-path", now_utc=NOW_UTC)
    with pytest.raises(TargetFailure) as exc:
        promote_task_workspace(ws, root, owned_files=[bad_path], receipt=created["receipt"], now_utc=NOW_UTC)
    assert exc.value.failure_kind in ("access", "malformed")


def test_matrix_symlink_escape_loop_and_hardlink_aliasing_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Symlink escape outside root
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    r_esc = _make_sample_root(tmp_path, "r_esc")
    _simulate_or_create_symlink(outside, r_esc / "escape.txt", monkeypatch, is_dir=False)
    with pytest.raises(TargetFailure) as exc_esc:
        create_task_workspace(r_esc, tmp_path / "ws_esc", root_id="r-esc", task_id="t-esc", now_utc=NOW_UTC)
    assert "symlink_escape" in exc_esc.value.reason

    # 2. Symlink loop (self-pointing)
    r_loop = _make_sample_root(tmp_path, "r_loop")
    loop_path = r_loop / "self_loop"
    _simulate_or_create_symlink(loop_path, loop_path, monkeypatch, is_dir=False)
    with pytest.raises(TargetFailure) as exc_loop:
        create_task_workspace(r_loop, tmp_path / "ws_loop", root_id="r-loop", task_id="t-loop", now_utc=NOW_UTC)
    assert "symlink_loop" in exc_loop.value.reason

    # 3. Hardlink aliasing
    r_hl = _make_sample_root(tmp_path, "r_hl")
    src_file = r_hl / "alpha.txt"
    hl_file = r_hl / "alpha_alias.txt"
    try:
        os.link(src_file, hl_file)
    except OSError:
        hl_file.write_text("alias\n", encoding="utf-8")
        orig_lstat = os.lstat
        hl_norm = os.path.normcase(os.path.abspath(str(hl_file)))

        def _fake_lstat(p: object) -> object:
            st = orig_lstat(p)
            if os.path.normcase(os.path.abspath(os.fspath(p))) == hl_norm:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, 2, st.st_uid, st.st_gid, st.st_size, st.st_atime, st.st_mtime, st.st_ctime))
            return st

        monkeypatch.setattr(os, "lstat", _fake_lstat)
    with pytest.raises(TargetFailure) as exc_hl:
        create_task_workspace(r_hl, tmp_path / "ws_hl", root_id="r-hl", task_id="t-hl", now_utc=NOW_UTC)
    assert "hardlink_alias" in exc_hl.value.reason


def test_matrix_symlinked_subdir_inside_ignored_dir_counts_partial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _make_sample_root(tmp_path, "r_ign")
    hidden_real = root / "real_hidden"
    hidden_real.mkdir()
    (hidden_real / "secret_mod.py").write_text("x = 1\n", encoding="utf-8")
    link_dir = root / ".venv" / "linked_sub"
    _simulate_or_create_symlink(hidden_real, link_dir, monkeypatch, is_dir=True)
    # If monkeypatched as a real dir on Windows without symlink privilege, place a file inside to confirm it is NOT traversed.
    if not os.path.islink(link_dir):
        (link_dir / "never_traverse.py").write_text("y = 2\n", encoding="utf-8")

    created = create_task_workspace(root, tmp_path / "ws_ign", root_id="r-ign", task_id="t-ign", now_utc=NOW_UTC)
    manifest = created["manifest"]
    assert manifest["coverage"]["status"] == "partial"
    assert manifest["coverage"]["absence_claimable"] is False
    assert manifest["skipped_count"] >= 1
    reasons = {(sk["path"], sk["reason"]) for sk in manifest["skipped_entries"]}
    assert (".venv/linked_sub", "ignored_dir_symlink_subdir") in reasons
    assert ".venv/linked_sub/never_traverse.py" not in {sk["path"] for sk in manifest["skipped_entries"]}


def test_matrix_forged_resealed_manifest_and_tampered_workspace_file(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-m", task_id="t-m", now_utc=NOW_UTC)
    manifest_path = ws / "snapshot_manifest.json"
    orig_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1. Forged manifest seal
    forged = copy.deepcopy(orig_manifest)
    forged["file_count"] = 999
    with pytest.raises(TargetFailure) as exc_forged:
        verify_workspace_manifest(forged)
    assert exc_forged.value.failure_kind == "integrity"

    # 2. Re-sealed inconsistent manifest (counts/coverage edited AND seal recomputed)
    inconsistent = copy.deepcopy(orig_manifest)
    inconsistent["file_count"] = orig_manifest["file_count"] + 1
    inconsistent["manifest_seal"] = compute_manifest_seal(inconsistent)
    with pytest.raises(TargetFailure) as exc_inc:
        verify_workspace_manifest(inconsistent)
    assert exc_inc.value.failure_kind == "integrity"

    # 3. Tampered baseline file caught on diff/promote/restore
    (ws / "baseline" / "alpha.txt").write_text("tampered!\n", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_diff:
        diff_task_workspace(ws, now_utc=NOW_UTC)
    assert "tampered" in exc_diff.value.reason.lower()
    with pytest.raises(TargetFailure):
        promote_task_workspace(ws, root, owned_files=["alpha.txt"], receipt=created["receipt"], now_utc=NOW_UTC)
    with pytest.raises(TargetFailure):
        restore_task_workspace(ws, root, receipt=created["receipt"], now_utc=NOW_UTC)

    # Restore baseline and test tampered workspace file vs expected_work_hashes
    (ws / "baseline" / "alpha.txt").write_text("alpha v1\n", encoding="utf-8", newline="\n")
    with pytest.raises(TargetFailure) as exc_wt:
        diff_task_workspace(ws, expected_work_hashes={"alpha.txt": "0" * 64}, now_utc=NOW_UTC)
    assert "tampered_workspace_file" in exc_wt.value.reason


def test_matrix_receipt_replay_expiry_wrong_root_wrong_task_and_flipped_policy(tmp_path: Path) -> None:
    root_a = _make_sample_root(tmp_path, "root_a")
    root_b = _make_sample_root(tmp_path, "root_b")
    ws_a = tmp_path / "ws_a"
    created = create_task_workspace(root_a, ws_a, root_id="root-a", task_id="task-a", now_utc=NOW_UTC)
    rec = created["receipt"]

    # Mutate root_a, restore once (succeeds), replay same receipt -> rejected!
    (root_a / "alpha.txt").write_text("changed\n", encoding="utf-8")
    restore_task_workspace(ws_a, root_a, receipt=rec, force=True, now_utc=NOW_UTC)
    with pytest.raises(TargetFailure) as exc_replay:
        restore_task_workspace(ws_a, root_a, receipt=rec, now_utc=NOW_UTC)
    assert "receipt_replay_rejected" in exc_replay.value.reason

    # Expired receipt rejected
    with pytest.raises(TargetFailure) as exc_exp:
        verify_workspace_receipt(rec, now_utc="2027-01-01T00:00:00Z")
    assert "receipt_expired" in exc_exp.value.reason

    # Wrong-root receipt rejected (both via root_dir and root_id)
    with pytest.raises(TargetFailure) as exc_wr:
        restore_task_workspace(ws_a, root_b, receipt=rec, now_utc=NOW_UTC)
    assert "wrong_root_receipt" in exc_wr.value.reason

    # Wrong-task receipt rejected
    with pytest.raises(TargetFailure) as exc_wt:
        verify_workspace_receipt(rec, expected_task_id="other-task", now_utc=NOW_UTC)
    assert "wrong_task_receipt" in exc_wt.value.reason

    # Receipt with flipped policy field (both un-resealed and re-sealed against different manifest policy)
    flipped = copy.deepcopy(rec)
    flipped["policy"]["max_files"] = 99999
    with pytest.raises(TargetFailure) as exc_fp1:
        verify_workspace_receipt(flipped, now_utc=NOW_UTC)
    assert exc_fp1.value.failure_kind == "integrity"

    flipped["receipt_seal"] = compute_workspace_receipt_seal(flipped)
    with pytest.raises(TargetFailure) as exc_fp2:
        verify_workspace_receipt(flipped, expected_policy=created["manifest"]["policy"], now_utc=NOW_UTC)
    assert "policy_mismatch" in exc_fp2.value.reason


def test_matrix_promote_file_list_errors(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-pf", task_id="t-pf", now_utc=NOW_UTC)
    (ws / "work" / "alpha.txt").write_text("alpha v2\n", encoding="utf-8")
    (ws / "work" / "extra.txt").write_text("extra\n", encoding="utf-8")

    # Duplicate entries rejected
    with pytest.raises(TargetFailure):
        promote_task_workspace(ws, root, owned_files=["alpha.txt", "alpha.txt"], receipt=created["receipt"], now_utc=NOW_UTC)

    # Unchanged / undeclared file rejected
    with pytest.raises(TargetFailure) as exc_un:
        promote_task_workspace(ws, root, owned_files=["beta.txt"], receipt=created["receipt"], now_utc=NOW_UTC)
    assert "undeclared_or_unchanged_promote_file" in exc_un.value.reason

    # Unowned modification rejected when strict_owned_only=True
    with pytest.raises(TargetFailure) as exc_so:
        promote_task_workspace(
            ws,
            root,
            owned_files=["alpha.txt"],
            strict_owned_only=True,
            receipt=created["receipt"],
            now_utc=NOW_UTC,
        )
    assert "unowned_workspace_modifications" in exc_so.value.reason

    # File deleted in workspace but not declared deleted -> blocked!
    (ws / "work" / "beta.txt").unlink()
    with pytest.raises(TargetFailure) as exc_del:
        promote_task_workspace(ws, root, owned_files=["alpha.txt"], receipt=created["receipt"], now_utc=NOW_UTC)
    assert "undeclared_workspace_deletion" in exc_del.value.reason


def test_matrix_restore_conflict_without_force_and_overwrite_with_strict_force(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-cf", task_id="t-cf", now_utc=NOW_UTC)
    # External actor modifies root after snapshot
    (root / "alpha.txt").write_text("concurrent human edit\n", encoding="utf-8")

    # Without force -> conflict surfaced, root NOT overwritten
    with pytest.raises(TargetFailure) as exc_cf:
        restore_task_workspace(ws, root, receipt=created["receipt"], force=False, now_utc=NOW_UTC)
    assert exc_cf.value.failure_kind == "conflict"
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "concurrent human edit\n"

    # With strict bool force=True -> restores snapshot and records forced conflict paths
    res = restore_task_workspace(ws, root, receipt=created["receipt"], force=True, now_utc=NOW_UTC)
    assert res["forced"] is True
    assert "alpha.txt" in res["conflicted_paths"]
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"


def test_matrix_type_coercion_rejected(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-tc", task_id="t-tc", now_utc=NOW_UTC)

    # String/int bools refused for force, strict_owned_only, ephemeral_copy
    for bad_bool in ("true", "false", 1, 0, None):
        with pytest.raises(TargetFailure):
            restore_task_workspace(ws, root, receipt=created["receipt"], force=bad_bool, now_utc=NOW_UTC)  # type: ignore[arg-type]
        with pytest.raises(TargetFailure):
            promote_task_workspace(ws, root, owned_files=["alpha.txt"], strict_owned_only=bad_bool, receipt=created["receipt"], now_utc=NOW_UTC)  # type: ignore[arg-type]

    # NaN, Infinity, negative, zero, float, numeric-string budgets refused
    for bad_budget in (float("nan"), float("inf"), float("-inf"), -1, 0, 1.5, "10", True):
        with pytest.raises(TargetFailure):
            WorkspaceBudgets(max_files=bad_budget)  # type: ignore[arg-type]
        with pytest.raises(TargetFailure):
            WorkspaceBudgets(max_bytes=bad_budget)  # type: ignore[arg-type]
        with pytest.raises(TargetFailure):
            WorkspaceBudgets(max_age_seconds=bad_budget)  # type: ignore[arg-type]

    # Strict JSON rejects NaN/Infinity in pipeline manifest
    bad_json = tmp_path / "nan_manifest.json"
    bad_json.write_text('{"workspace_id":"w","task_id":"t","root_id":"r","root_dir":".","budgets":{"max_files":NaN}}\n', encoding="utf-8")
    with pytest.raises(TargetFailure):
        run_task_workspace_manifest(bad_json)


def test_matrix_budget_overflow_blocks_promote_allows_partial_restore(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws_trunc"
    created = create_task_workspace(
        root,
        ws,
        root_id="r-b",
        task_id="t-b",
        budgets=WorkspaceBudgets(max_files=1),
        now_utc=NOW_UTC,
    )
    assert created["truncated"] is True
    assert created["promote_allowed"] is False
    assert created["coverage"]["status"] == "partial"
    assert created["coverage"]["absence_claimable"] is False

    # Promote is blocked on truncated partial snapshot
    (ws / "work" / "alpha.txt").write_text("alpha v2\n", encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_pb:
        promote_task_workspace(ws, root, owned_files=["alpha.txt"], receipt=created["receipt"], now_utc=NOW_UTC)
    assert "promote_blocked_partial_snapshot" in exc_pb.value.reason

    # Partial restore still works for declared captured file and does NOT delete uncaptured files
    (root / "alpha.txt").write_text("mutated\n", encoding="utf-8")
    restored = restore_task_workspace(ws, root, receipt=created["receipt"], force=True, now_utc=NOW_UTC)
    assert restored["restore_scope"] == "declared_partial_only"
    assert restored["declared_files_verified"] is True
    assert restored["tree_verified_full"] is False
    assert restored["absence_claimable"] is False
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"
    assert (root / "beta.txt").read_text(encoding="utf-8") == "beta v1\n"


def test_matrix_unknown_keys_and_duplicate_json_keys_rejected(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-uk", task_id="t-uk", now_utc=NOW_UTC)

    bad_manifest = copy.deepcopy(created["manifest"])
    bad_manifest["typo_key"] = 123
    with pytest.raises(TargetFailure):
        verify_workspace_manifest(bad_manifest)

    bad_receipt = copy.deepcopy(created["receipt"])
    bad_receipt["typo_key"] = 123
    with pytest.raises(TargetFailure):
        verify_workspace_receipt(bad_receipt)

    dup = tmp_path / "dup.json"
    dup.write_text('{"workspace_id":"a","workspace_id":"b","task_id":"t","root_id":"r","root_dir":"."}\n', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_dup:
        run_task_workspace_manifest(dup)
    assert exc_dup.value.failure_kind == "conflict"


def test_matrix_case_and_unicode_normalization_collisions_detected(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    ws = tmp_path / "ws"
    created = create_task_workspace(root, ws, root_id="r-col", task_id="t-col", now_utc=NOW_UTC)

    # Simulate case collision via manifest entry + re-seal
    m_case = copy.deepcopy(created["manifest"])
    m_case["files"]["Alpha.txt"] = copy.deepcopy(m_case["files"]["alpha.txt"])
    m_case["file_count"] = len(m_case["files"])
    m_case["total_bytes"] = sum(v["size_bytes"] for v in m_case["files"].values())
    m_case["manifest_seal"] = compute_manifest_seal(m_case)
    with pytest.raises(TargetFailure) as exc_case:
        verify_workspace_manifest(m_case)
    assert "case_sensitivity" in exc_case.value.reason

    # Simulate Unicode NFC vs NFD collision via manifest entry + re-seal
    nfc = "caf\u00e9.txt"
    nfd = "cafe\u0301.txt"
    m_uni = copy.deepcopy(created["manifest"])
    m_uni["files"][nfc] = copy.deepcopy(m_uni["files"]["alpha.txt"])
    m_uni["files"][nfd] = copy.deepcopy(m_uni["files"]["alpha.txt"])
    m_uni["file_count"] = len(m_uni["files"])
    m_uni["total_bytes"] = sum(v["size_bytes"] for v in m_uni["files"].values())
    m_uni["manifest_seal"] = compute_manifest_seal(m_uni)
    with pytest.raises(TargetFailure) as exc_uni:
        verify_workspace_manifest(m_uni)
    assert "unicode_normalization" in exc_uni.value.reason


def test_matrix_workspace_self_inclusion_refused(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path)
    # Workspace dir inside root
    with pytest.raises(TargetFailure) as exc_in:
        create_task_workspace(root, root / ".workspace", root_id="r-self", task_id="t-self")
    assert "workspace_self_inclusion" in exc_in.value.reason

    # Workspace dir equal to root
    with pytest.raises(TargetFailure) as exc_eq:
        create_task_workspace(root, root, root_id="r-self", task_id="t-self")
    assert "workspace_self_inclusion" in exc_eq.value.reason

    # Root inside workspace dir
    with pytest.raises(TargetFailure) as exc_wrap:
        create_task_workspace(root, tmp_path, root_id="r-self", task_id="t-self")
    assert "root_inside_workspace" in exc_wrap.value.reason


def test_matrix_max_bytes_overflow_blocks_promote_allows_partial_restore(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path, "r_bytes")
    ws = tmp_path / "ws_bytes"
    # alpha.txt is 9 bytes ("alpha v1\n"), beta.txt is 8 bytes ("beta v1\n"); budget 10 bytes fits only 1 file.
    created = create_task_workspace(
        root,
        ws,
        root_id="r-bytes",
        task_id="t-bytes",
        budgets=WorkspaceBudgets(max_bytes=10, max_file_bytes=10),
        now_utc=NOW_UTC,
    )
    assert created["truncated"] is True
    assert "max_bytes_exceeded" in created["manifest"]["truncation_reasons"]
    assert created["promote_allowed"] is False
    assert created["coverage"]["status"] == "partial"
    assert created["coverage"]["absence_claimable"] is False

    (ws / "work" / "alpha.txt").write_text("x\n", encoding="utf-8", newline="\n")
    with pytest.raises(TargetFailure) as exc_pb:
        promote_task_workspace(ws, root, owned_files=["alpha.txt"], receipt=created["receipt"], now_utc=NOW_UTC)
    assert "promote_blocked_partial_snapshot" in exc_pb.value.reason

    (root / "alpha.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    restored = restore_task_workspace(ws, root, receipt=created["receipt"], force=True, now_utc=NOW_UTC)
    assert restored["restore_scope"] == "declared_partial_only"
    assert restored["declared_files_verified"] is True
    assert restored["tree_verified_full"] is False
    assert restored["absence_claimable"] is False
    assert (root / "alpha.txt").read_text(encoding="utf-8") == "alpha v1\n"
    assert (root / "beta.txt").read_text(encoding="utf-8") == "beta v1\n"


def test_explicit_delete_files_promote_and_restore(tmp_path: Path) -> None:
    root = _make_sample_root(tmp_path, "r_del")
    ws = tmp_path / "ws_del"
    created = create_task_workspace(root, ws, root_id="r-del", task_id="t-del", now_utc=NOW_UTC)
    orig_tree = created["manifest"]["tree_sha256"]

    (ws / "work" / "beta.txt").unlink()
    promoted = promote_task_workspace(
        ws,
        root,
        owned_files=[],
        delete_files=["beta.txt"],
        actor="agent-del",
        receipt=created["receipt"],
        now_utc=NOW_UTC,
    )
    assert promoted["deleted_files"] == ["beta.txt"]
    assert promoted["receipt"]["deleted_files"] == ["beta.txt"]
    assert not (root / "beta.txt").exists()

    restored = restore_task_workspace(ws, root, receipt=promoted["receipt"], actor="agent-del", now_utc=NOW_UTC)
    assert restored["restored_tree_sha256"] == orig_tree
    assert (root / "beta.txt").read_text(encoding="utf-8") == "beta v1\n"


def test_cli_lifecycle_binary_diff_and_contained_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Contained in-root symlink is recorded as a link and never followed/copied.
    sym_root = _make_sample_root(tmp_path, "r_sym")
    _simulate_or_create_symlink(sym_root / "alpha.txt", sym_root / "alpha_link.txt", monkeypatch, is_dir=False)
    sym_ws = tmp_path / "ws_sym"
    sym_created = create_task_workspace(sym_root, sym_ws, root_id="r-sym", task_id="t-sym", now_utc=NOW_UTC)
    assert "alpha_link.txt" in sym_created["manifest"]["symlinks"]
    assert "alpha_link.txt" not in sym_created["manifest"]["files"]
    assert not (sym_ws / "work" / "alpha_link.txt").exists()

    # 2. Binary file diff is honestly marked out of scope.
    bin_root = _make_sample_root(tmp_path, "r_bin")
    bin_ws = tmp_path / "ws_bin"
    create_task_workspace(bin_root, bin_ws, root_id="r-bin", task_id="t-bin", now_utc=NOW_UTC)
    (bin_ws / "work" / "blob.bin").write_bytes(b"\x00\x01\x02\xff")
    bdiff = diff_task_workspace(bin_ws, now_utc=NOW_UTC)
    assert bdiff["diff_complete"] is False
    assert bdiff["binary_diff_out_of_scope"] is True
    assert bdiff["binary_files"] == ["blob.bin"]
    assert "blob.bin" not in bdiff["diff_text"]

    # 3. Direct CLI lifecycle smoke: create -> diff -> promote -> restore -> discard.
    cli_root = _make_sample_root(tmp_path, "r_cli")
    cli_ws = tmp_path / "ws_cli"
    r_create = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "workspace-create", str(cli_root), "--workspace-dir", str(cli_ws), "--root-id", "r-cli", "--task-id", "t-cli", "--actor", "cli-agent"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert r_create.returncode == 0, r_create.stderr
    orig_tree = json.loads(r_create.stdout)["manifest"]["tree_sha256"]

    (cli_ws / "work" / "alpha.txt").write_text("alpha cli v2\n", encoding="utf-8", newline="\n")
    r_diff = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "workspace-diff", str(cli_ws)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert r_diff.returncode == 0, r_diff.stderr
    assert json.loads(r_diff.stdout)["modified"] == ["alpha.txt"]

    promote_rec_path = tmp_path / "promote_receipt.json"
    r_promote = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "workspace-promote", str(cli_ws), "--root-dir", str(cli_root), "--file", "alpha.txt", "--actor", "cli-agent"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert r_promote.returncode == 0, r_promote.stderr
    promote_rec = json.loads(r_promote.stdout)["receipt"]
    promote_rec_path.write_text(json.dumps(promote_rec, indent=2) + "\n", encoding="utf-8")
    assert (cli_root / "alpha.txt").read_text(encoding="utf-8") == "alpha cli v2\n"

    r_restore = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "workspace-restore", str(cli_ws), "--root-dir", str(cli_root), "--receipt", str(promote_rec_path), "--actor", "cli-agent"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert r_restore.returncode == 0, r_restore.stderr
    assert json.loads(r_restore.stdout)["restored_tree_sha256"] == orig_tree

    r_discard = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "workspace-discard", str(cli_ws), "--actor", "cli-agent"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert r_discard.returncode == 0, r_discard.stderr
    assert json.loads(r_discard.stdout)["status"] == "discarded"
    assert not (cli_ws / "work").exists()
    assert not (cli_ws / "baseline").exists()
