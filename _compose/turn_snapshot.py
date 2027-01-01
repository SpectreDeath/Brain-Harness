"""Turn snapshot and diff review store (Item 1, kilo #5).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Snapshot store lives **outside the repo** (refuses any store path inside ``workspace_root``
  or ``.git/``). Agent tools can never write into the snapshot store.
* Coverage denominator declared on EVERY snapshot: ``text_captured``, ``binary``, ``symlink``,
  ``secret_named`` (content NEVER copied into store or diff!), ``ignored`` (content NEVER
  copied!), ``oversized`` (counted with size, demotes verdict, never crashes).
* Diff badges (``files_changed``, ``lines_added``, ``lines_removed``) are derived strictly
  from the snapshot pair — never model-reported counts. Mismatch with model claims is named.
* Revert restores pre-turn snapshot ONLY if current tree digest matches expected post-turn
  digest (drift refuses ``snapshot_tree_drifted`` unless explicit override); cross-run/repo
  replay refuses; routes through ``permission_evaluator`` (Plan/Ask cannot revert!).
* Tamper-evident SHA-256 ``snapshot_seal`` (``snap:<sha256>``), registered in
  ``record_binding_guard.FAVOURABLE_SURFACE_REGISTRY``, ``absence_claimable: False``.
"""

from __future__ import annotations

import difflib
import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any

from . import agents_registry as ar
from . import permission_evaluator as pe
from .path_guards import is_secret_file_path
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.turn_snapshot/1"
SEAL_PREFIX = "snap:"
DEFAULT_MAX_FILES = 2000
DEFAULT_MAX_FILE_BYTES = 512 * 1024
IGNORED_PARTS = frozenset({".git", "__pycache__", ".pytest_cache", "node_modules", ".ruff_cache", ".mypy_cache"})
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,79}$")


def _compute_contents_sha256(contents: dict[str, str]) -> str:
    return _sha256_text(json.dumps(contents, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def compute_snapshot_seal(snap: dict[str, Any]) -> str:
    body = {k: v for k, v in snap.items() if k not in ("snapshot_seal", "_contents")}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + _sha256_text(canon)


def default_snapshot_store_dir(workspace_root: Path) -> Path:
    repo_hash = _sha256_text(str(workspace_root.resolve()))[:16]
    return Path(tempfile.gettempdir()) / "harnesses_turn_snapshots" / repo_hash


def validate_store_dir(workspace_root: Path, store_dir: Path) -> tuple[bool, str | None]:
    root = workspace_root.resolve()
    resolved = store_dir.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return True, None
    return False, "snapshot_store_inside_repo_refused"


def _is_binary_bytes(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def _is_ignored(rel: Path) -> bool:
    return any(part in IGNORED_PARTS for part in rel.parts)


def capture_snapshot(
    workspace_root: Path,
    *,
    run_id: str,
    turn_id: str,
    agent: str = "code",
    agent_definition_digest: str = "",
    config_sha256: str = "",
    store_dir: Path | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> dict[str, Any]:
    """Capture a bounded, secret-safe workspace snapshot stored outside the repo."""
    if not isinstance(run_id, str) or not _SAFE_ID_RX.match(run_id) or ".." in run_id or not isinstance(turn_id, str) or not _SAFE_ID_RX.match(turn_id) or ".." in turn_id:
        bad: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked",
            "reason": "invalid_snapshot_id",
            "run_id": str(run_id)[:80] if isinstance(run_id, str) else "",
            "turn_id": str(turn_id)[:80] if isinstance(turn_id, str) else "",
            "repo_root": str(workspace_root.resolve()),
            "tree_digest": "",
            "contents_sha256": _compute_contents_sha256({}),
            "denominator": {"total_seen": 0, "text_captured": 0, "binary": 0, "symlink": 0, "secret_named": 0, "ignored": 0, "oversized": 0, "reconciled": True},
            "entries": {},
            "absence_claimable": False,
            "_contents": {},
        }
        bad["snapshot_seal"] = compute_snapshot_seal(bad)
        return bad
    root = workspace_root.resolve()
    target_store = store_dir if store_dir is not None else default_snapshot_store_dir(root)
    ok_store, store_err = validate_store_dir(root, target_store)
    if not ok_store:
        res: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked",
            "reason": store_err or "snapshot_store_invalid",
            "run_id": run_id,
            "turn_id": turn_id,
            "repo_root": str(root),
            "tree_digest": "",
            "denominator": {"total_seen": 0, "text_captured": 0, "binary": 0, "symlink": 0, "secret_named": 0, "ignored": 0, "oversized": 0, "reconciled": True},
            "entries": {},
            "absence_claimable": False,
            "_contents": {},
        }
        res["snapshot_seal"] = compute_snapshot_seal(res)
        return res

    entries: dict[str, dict[str, Any]] = {}
    contents: dict[str, str] = {}
    counts = {"total_seen": 0, "text_captured": 0, "binary": 0, "symlink": 0, "secret_named": 0, "ignored": 0, "oversized": 0}
    truncated = False

    try:
        all_paths = sorted(root.rglob("*"))
    except OSError as exc:
        err_res: dict[str, Any] = {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "unknown",
            "reason": f"snapshot_scan_failed:{type(exc).__name__}",
            "run_id": run_id,
            "turn_id": turn_id,
            "repo_root": str(root),
            "tree_digest": "",
            "denominator": {**counts, "reconciled": True},
            "entries": {},
            "absence_claimable": False,
            "_contents": {},
        }
        err_res["snapshot_seal"] = compute_snapshot_seal(err_res)
        return err_res

    for p in all_paths:
        rel = p.relative_to(root)
        rel_s = rel.as_posix()
        if _is_ignored(rel):
            if p.is_file() or p.is_symlink():
                counts["total_seen"] += 1
                counts["ignored"] += 1
                entries[rel_s] = {"kind": "ignored"}
            continue
        if p.is_dir() and not p.is_symlink():
            continue
        if counts["total_seen"] >= max_files:
            truncated = True
            break
        counts["total_seen"] += 1
        if p.is_symlink():
            counts["symlink"] += 1
            try:
                tgt = str(p.readlink()) if hasattr(p, "readlink") else ""
            except OSError:
                tgt = ""
            entries[rel_s] = {"kind": "symlink", "target": tgt}
            continue
        if is_secret_file_path(rel, block_git_dir=True):
            # Content NEVER copied into snapshot store or diff.
            counts["secret_named"] += 1
            entries[rel_s] = {"kind": "secret_named"}
            continue
        try:
            st = p.stat()
            size = st.st_size
            mode = st.st_mode & 0o777
        except OSError:
            counts["oversized"] += 1
            entries[rel_s] = {"kind": "unreadable"}
            continue
        if size > max_file_bytes:
            counts["oversized"] += 1
            entries[rel_s] = {"kind": "oversized", "size": size, "mode": mode}
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            counts["oversized"] += 1
            entries[rel_s] = {"kind": "unreadable"}
            continue
        f_sha = _sha256_bytes(raw)
        if _is_binary_bytes(raw):
            counts["binary"] += 1
            entries[rel_s] = {"kind": "binary", "sha256": f_sha, "size": size, "mode": mode}
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            counts["binary"] += 1
            entries[rel_s] = {"kind": "binary", "sha256": f_sha, "size": size, "mode": mode}
            continue
        counts["text_captured"] += 1
        entries[rel_s] = {"kind": "text", "sha256": f_sha, "size": size, "mode": mode}
        contents[rel_s] = text

    reconciled = (
        counts["text_captured"] + counts["binary"] + counts["symlink"]
        + counts["secret_named"] + counts["ignored"] + counts["oversized"]
    ) == counts["total_seen"]
    tree_digest = _sha256_text(json.dumps(entries, sort_keys=True, separators=(",", ":")))

    cand_verdict = "partial" if (truncated or counts["oversized"] > 0) else "complete"
    if cand_verdict == "complete":
        cand_verdict, _r, _l, _red = guard_favourable_verdict(
            surface="turn_snapshot",
            candidate_verdict=cand_verdict,
            records={"run_id": run_id, "turn_id": turn_id, "tree_digest": tree_digest, "reconciled": reconciled},
            declared_label=None,
            unknown_verdict="unknown",
            blocked_verdict="blocked",
            require_non_empty=True,
            check_text_polarity=False,
        )

    snap: dict[str, Any] = {
        "schema": SCHEMA,
        "ok": True,
        "verdict": cand_verdict,
        "reason": "file_count_bound_hit" if truncated else ("oversized_files_present" if counts["oversized"] > 0 else None),
        "run_id": run_id,
        "turn_id": turn_id,
        "repo_root": str(root),
        "agent": agent,
        "agent_definition_digest": agent_definition_digest,
        "config_sha256": config_sha256,
        "tree_digest": tree_digest,
        "contents_sha256": _compute_contents_sha256(contents),
        "denominator": {**counts, "reconciled": reconciled},
        "entries": entries,
        "absence_claimable": False,
        "_contents": contents,
    }
    snap["snapshot_seal"] = compute_snapshot_seal(snap)

    # Persist metadata outside the repo (best effort; secret content never in entries).
    try:
        target_store.mkdir(parents=True, exist_ok=True)
        meta_path = target_store / f"{run_id}_{turn_id}.json"
        meta = {k: v for k, v in snap.items() if k != "_contents"}
        meta_path.write_text(json.dumps(meta, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    except OSError:
        snap["verdict"] = "partial"
        snap["reason"] = "snapshot_persist_failed"
        snap["snapshot_seal"] = compute_snapshot_seal(snap)

    return snap


def verify_snapshot(snap: dict[str, Any]) -> tuple[bool, str | None]:
    if not isinstance(snap, dict):
        return False, "snapshot_not_object"
    if snap.get("absence_claimable") is not False:
        return False, "absence_claimable_must_be_false"
    if snap.get("snapshot_seal") != compute_snapshot_seal(snap):
        return False, "snapshot_seal_mismatch"
    if "contents_sha256" in snap and isinstance(snap.get("_contents"), dict):
        if _compute_contents_sha256(snap["_contents"]) != snap["contents_sha256"]:
            return False, "snapshot_content_digest_mismatch"
    return True, None


def diff_snapshots(
    pre: dict[str, Any],
    post: dict[str, Any],
    *,
    model_claimed_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Derive file-by-file diff and +/− line counts strictly from the snapshot pair."""
    ok_pre, err_pre = verify_snapshot(pre)
    ok_post, err_post = verify_snapshot(post)
    if not ok_pre or not ok_post:
        return {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked",
            "reason": err_pre or err_post or "snapshot_seal_mismatch",
            "files_changed": 0,
            "lines_added": 0,
            "lines_removed": 0,
            "files": [],
            "absence_claimable": False,
        }

    pre_e = pre.get("entries") or {}
    post_e = post.get("entries") or {}
    pre_c = pre.get("_contents") or {}
    post_c = post.get("_contents") or {}
    all_keys = sorted(set(pre_e.keys()) | set(post_e.keys()))

    files: list[dict[str, Any]] = []
    added_total = 0
    removed_total = 0
    for k in all_keys:
        e1 = pre_e.get(k)
        e2 = post_e.get(k)
        if e1 == e2:
            continue
        if (e1 and e1.get("kind") == "secret_named") or (e2 and e2.get("kind") == "secret_named"):
            files.append({"path": k, "kind": "secret_named", "status": "excluded_secret", "diff": ""})
            continue
        if (e1 and e1.get("kind") == "ignored") or (e2 and e2.get("kind") == "ignored"):
            files.append({"path": k, "kind": "ignored", "status": "ignored_changed", "diff": ""})
            continue
        if (e1 and e1.get("kind") in ("binary", "oversized")) or (e2 and e2.get("kind") in ("binary", "oversized")):
            cls = (e2 or e1 or {}).get("kind", "binary")
            files.append({"path": k, "kind": cls, "status": "modified_non_text", "size": (e2 or e1 or {}).get("size"), "diff": ""})
            continue
        if (e1 and e1.get("kind") == "symlink") or (e2 and e2.get("kind") == "symlink"):
            files.append({"path": k, "kind": "symlink", "status": "symlink_changed", "diff": ""})
            continue
        t1 = pre_c.get(k, "")
        t2 = post_c.get(k, "")
        ud = list(difflib.unified_diff(t1.splitlines(keepends=True), t2.splitlines(keepends=True), fromfile=f"a/{k}", tofile=f"b/{k}"))
        add_n = sum(1 for ln in ud if ln.startswith("+") and not ln.startswith("+++"))
        rem_n = sum(1 for ln in ud if ln.startswith("-") and not ln.startswith("---"))
        added_total += add_n
        removed_total += rem_n
        status = "added" if e1 is None else ("deleted" if e2 is None else ("mode_changed" if t1 == t2 else "modified"))
        files.append({"path": k, "kind": "text", "status": status, "lines_added": add_n, "lines_removed": rem_n, "diff": "".join(ud)[:8000]})

    mismatch = False
    if isinstance(model_claimed_counts, dict):
        if (
            model_claimed_counts.get("files_changed") != len(files)
            or model_claimed_counts.get("lines_added") != added_total
            or model_claimed_counts.get("lines_removed") != removed_total
        ):
            mismatch = True

    return {
        "schema": SCHEMA,
        "ok": True,
        "verdict": "complete",
        "pre_tree_digest": pre.get("tree_digest"),
        "post_tree_digest": post.get("tree_digest"),
        "files_changed": len(files),
        "lines_added": added_total,
        "lines_removed": removed_total,
        "model_count_mismatch": mismatch,
        "files": files,
        "absence_claimable": False,
    }


def revert_to_snapshot(
    workspace_root: Path,
    pre: dict[str, Any],
    post: dict[str, Any],
    *,
    permission_rules: list[dict[str, Any]] | None = None,
    agent_record: dict[str, Any] | None = None,
    allow_drift_override: bool = False,
) -> dict[str, Any]:
    """Revert workspace to ``pre`` snapshot iff current tree matches ``post`` (evaluated via permission_evaluator)."""
    root = workspace_root.resolve()
    combined = ar.intersect_agent_permissions(agent_record, permission_rules or [])
    perm = pe.evaluate_permission(tool="snapshot_revert", rules=combined, data_class="general")
    if perm["decision"] != "allow":
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": f"revert_{perm['reason_code']}", "permission_decision": perm, "absence_claimable": False}

    ok_pre, err_pre = verify_snapshot(pre)
    ok_post, err_post = verify_snapshot(post)
    if not ok_pre or not ok_post:
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": err_pre or err_post or "snapshot_seal_mismatch", "absence_claimable": False}
    if pre.get("run_id") != post.get("run_id") or pre.get("repo_root") != str(root) or post.get("repo_root") != str(root):
        return {"schema": SCHEMA, "ok": False, "verdict": "blocked", "reason": "snapshot_replay_repo_or_run_mismatch", "absence_claimable": False}

    cur = capture_snapshot(root, run_id=str(post.get("run_id") or ""), turn_id="check_drift")
    if cur.get("tree_digest") != post.get("tree_digest") and allow_drift_override is not True:
        return {
            "schema": SCHEMA,
            "ok": False,
            "verdict": "blocked",
            "reason": "snapshot_tree_drifted",
            "expected_post_digest": post.get("tree_digest"),
            "current_digest": cur.get("tree_digest"),
            "absence_claimable": False,
        }

    pre_e = pre.get("entries") or {}
    post_e = post.get("entries") or {}
    pre_c = pre.get("_contents") or {}
    reverted: list[str] = []
    unrestored_non_text: list[str] = []
    hash_mismatches: list[str] = []
    for k, e in sorted(post_e.items()):
        if e.get("kind") in ("binary", "oversized", "symlink") and pre_e.get(k) != e:
            unrestored_non_text.append(k)
            continue
        if e.get("kind") != "text":
            continue
        if k not in pre_e:
            p = root / k
            if p.is_file() and not p.is_symlink():
                p.unlink()
                reverted.append(k)
    for k, e in sorted(pre_e.items()):
        if e.get("kind") in ("binary", "oversized", "symlink") and post_e.get(k) != e:
            if k not in unrestored_non_text:
                unrestored_non_text.append(k)
            continue
        if e.get("kind") != "text":
            continue
        if post_e.get(k) != e and k in pre_c:
            p = root / k
            p.parent.mkdir(parents=True, exist_ok=True)
            raw_bytes = pre_c[k].encode("utf-8")
            p.write_bytes(raw_bytes)
            if e.get("sha256") and _sha256_bytes(raw_bytes) != e["sha256"]:
                hash_mismatches.append(k)
            reverted.append(k)

    verdict = "partial" if (unrestored_non_text or hash_mismatches) else "complete"
    reason = "restore_hash_mismatch" if hash_mismatches else ("non_text_entries_unrestored" if unrestored_non_text else None)
    return {
        "schema": SCHEMA,
        "ok": len(hash_mismatches) == 0,
        "verdict": verdict,
        "reason": reason,
        "reverted_files": sorted(set(reverted)),
        "unrestored_non_text": sorted(set(unrestored_non_text)),
        "hash_mismatches": sorted(set(hash_mismatches)),
        "pre_tree_digest": pre.get("tree_digest"),
        "post_tree_digest": post.get("tree_digest"),
        "permission_decision": perm,
        "absence_claimable": False,
    }


def turn_snapshot_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": "complete", "files_changed": 1, "lines_added": 2, "lines_removed": 1, "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "files_changed": 1, "lines_added": 0, "lines_removed": 0, "reason": "oversized_files_present", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "files_changed": 0, "lines_added": 0, "lines_removed": 0, "reason": "snapshot_scan_failed:OSError", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "files_changed": 0, "lines_added": 0, "lines_removed": 0, "reason": "snapshot_tree_drifted", "absence_claimable": False},
        },
    }
