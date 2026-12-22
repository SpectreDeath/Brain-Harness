"""Pure-stdlib CDC-lite watcher for declared external roots and automatic receipt freshness invalidation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import os
from pathlib import Path
import stat
from typing import Any

from .io_guard import ComposeFailure, atomic_write_json, canonical_json, sha256_hex, utc_now_iso

ROOT_WATCH_SCHEMA = "compose_core.root_watch/1"
CONNECTIONS_SCHEMA = "portal_core.connections/1"
DEFAULT_MAX_FILES = 2000
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
_SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "node_modules"})
_TRUSTED_STATES = frozenset({"local_trusted", "workspace_or_trusted_root", "trusted"})
_TEXT_EXTS = frozenset({".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".py", ".yaml", ".yml", ".har", ".dialog"})


def _file_sha256(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in _TEXT_EXTS:
        raw = raw.replace(b"\r\n", b"\n")
    return sha256_hex(raw)


def _is_nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def _validate_root_snapshot(root_id: str, snap: Any, state_path: Path) -> dict[str, Any]:
    if not isinstance(snap, dict):
        raise ComposeFailure(
            "malformed",
            f"Invalid root snapshot for {root_id!r} in {state_path}: expected object",
            operation="poll_root_changes",
        )
    if not _is_nonempty_str(snap.get("tree_sha256")):
        raise ComposeFailure(
            "malformed",
            f"Missing or invalid tree_sha256 for {root_id!r} in {state_path}",
            operation="poll_root_changes",
        )
    files = snap.get("files")
    if not isinstance(files, dict):
        raise ComposeFailure(
            "malformed",
            f"Invalid files map for {root_id!r} in {state_path}: expected object",
            operation="poll_root_changes",
        )
    for rel, meta in files.items():
        if not _is_nonempty_str(rel) or not isinstance(meta, dict) or not _is_nonempty_str(meta.get("sha256")):
            raise ComposeFailure(
                "malformed",
                f"Malformed file entry {rel!r} under root {root_id!r} in {state_path}",
                operation="poll_root_changes",
            )
    if "truncated" in snap and not isinstance(snap["truncated"], bool):
        raise ComposeFailure(
            "malformed",
            f"Invalid truncated flag for {root_id!r} in {state_path}: expected bool",
            operation="poll_root_changes",
        )
    return snap


def load_roots_metadata(connections_path: str | Path) -> dict[str, dict[str, Any]]:
    """Load validated declared-root entries (path, quarantine, bounds) from ``connections.json``.

    Fails closed on bad schema, non-list ``roots``, malformed entries, invalid bounds,
    or duplicate ``root_id`` values. Relative root paths resolve against the registry directory.
    """
    p = Path(connections_path)
    if not p.is_file():
        raise ComposeFailure("access", f"Connections registry not found: {p}", operation="load_roots_map")
    reg_dir = p.resolve().parent
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ComposeFailure("malformed", f"Invalid connections registry {p}: {exc}", operation="load_roots_map") from exc
    if not isinstance(doc, dict):
        raise ComposeFailure("malformed", f"Connections registry must be a JSON object: {p}", operation="load_roots_map")
    if doc.get("schema") != CONNECTIONS_SCHEMA:
        raise ComposeFailure(
            "malformed",
            f"Unsupported or missing connections registry schema {doc.get('schema')!r} in {p}; expected {CONNECTIONS_SCHEMA!r}",
            operation="load_roots_map",
        )
    if "roots" not in doc or not isinstance(doc["roots"], list):
        raise ComposeFailure("malformed", f"Registry 'roots' key must be present and a list in {p}", operation="load_roots_map")
    roots_raw = doc["roots"]

    out: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(roots_raw):
        if not isinstance(item, dict):
            raise ComposeFailure("malformed", f"Malformed root entry at index {idx} in {p}", operation="load_roots_map")
        raw_id = item.get("root_id")
        raw_path = item.get("path")
        if not _is_nonempty_str(raw_id):
            raise ComposeFailure("malformed", f"Missing or invalid root_id at index {idx} in {p}", operation="load_roots_map")
        if not _is_nonempty_str(raw_path):
            raise ComposeFailure("malformed", f"Missing or invalid path for root {raw_id!r} in {p}", operation="load_roots_map")
        rid = raw_id.strip()
        if rid in out:
            raise ComposeFailure("malformed", f"Duplicate root_id {rid!r} in {p}", operation="load_roots_map")

        quarantined = item.get("quarantined", False)
        if not isinstance(quarantined, bool):
            raise ComposeFailure("malformed", f"Invalid quarantined flag for root {rid!r} in {p}", operation="load_roots_map")
        trust_state = item.get("trust_state")
        if trust_state is not None and not isinstance(trust_state, str):
            raise ComposeFailure("malformed", f"Invalid trust_state for root {rid!r} in {p}", operation="load_roots_map")
        if isinstance(trust_state, str):
            ts_norm = trust_state.strip().lower()
            if ts_norm not in _TRUSTED_STATES:
                quarantined = True
        q_reason = str(item.get("quarantine_reason") or (trust_state.strip() if isinstance(trust_state, str) and trust_state.strip() else "quarantined")) if quarantined else None

        raw_max_files = item.get("max_files")
        if raw_max_files is not None and not _is_pos_int(raw_max_files):
            raise ComposeFailure("malformed", f"Invalid max_files for root {rid!r} in {p}", operation="load_roots_map")
        raw_max_bytes = item.get("max_bytes")
        if raw_max_bytes is not None and not _is_pos_int(raw_max_bytes):
            raise ComposeFailure("malformed", f"Invalid max_bytes for root {rid!r} in {p}", operation="load_roots_map")

        cand_path = Path(raw_path.strip())
        resolved_path = cand_path if cand_path.is_absolute() else (reg_dir / cand_path)
        out[rid] = {
            "root_id": rid,
            "path": Path(os.path.realpath(str(resolved_path))),
            "quarantined": quarantined,
            "quarantine_reason": q_reason,
            "trust_state": trust_state,
            "max_files": int(raw_max_files) if raw_max_files is not None else DEFAULT_MAX_FILES,
            "max_bytes": int(raw_max_bytes) if raw_max_bytes is not None else DEFAULT_MAX_BYTES,
        }
    return out


def load_roots_map(connections_path: str | Path) -> dict[str, Path]:
    """Load ``{root_id: Path}`` from a ``connections.json`` registry."""
    meta = load_roots_metadata(connections_path)
    return {rid: entry["path"] for rid, entry in meta.items()}


def _check_symlink_contained(link_path: Path, real_root: Path, root_id: str, rel: str) -> str:
    raw_target = os.readlink(link_path)
    # Check resolved target containment without following escaping links into content hashing.
    resolved_target = Path(os.path.realpath(str(link_path)))
    if not resolved_target.is_relative_to(real_root):
        raise ComposeFailure(
            "access",
            f"path_escape:{root_id}:{rel}: symlink points outside declared root",
            operation="snapshot_root",
        )
    return raw_target


def snapshot_root(
    root_path: str | Path,
    *,
    root_id: str = "root",
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Snapshot a declared external root directory deterministically (stdlib only).

    Fails closed if the root does not exist, is not a directory, contains unreadable
    subdirectories/files, or has symlinks escaping the declared root.
    Records symlinked dirs, broken symlinks, special entries (FIFOs/sockets/devices),
    and empty subdirectories so adding/modifying them always changes ``tree_sha256``.
    """
    rp = Path(root_path)
    try:
        real_root = Path(os.path.realpath(str(rp)))
        if not real_root.exists():
            raise ComposeFailure("access", f"Declared root {root_id!r} does not exist: {rp}", operation="snapshot_root")
        if not real_root.is_dir():
            raise ComposeFailure("access", f"Declared root {root_id!r} is not a directory: {rp}", operation="snapshot_root")
        _ = next(iter(real_root.iterdir()), None)
    except ComposeFailure:
        raise
    except OSError as exc:
        raise ComposeFailure("access", f"Declared root {root_id!r} is unreadable: {exc}", operation="snapshot_root") from exc

    files: dict[str, dict[str, Any]] = {}
    digest_pairs: list[list[str]] = []
    skipped_dirs: list[str] = []
    total_bytes = 0
    truncated = False

    def _on_walk_error(exc: OSError) -> None:
        raise ComposeFailure(
            "access",
            f"Unreadable subdirectory under declared root {root_id!r}: {exc}",
            operation="snapshot_root",
        ) from exc

    def _add_sentinel(rel: str, kind: str, payload: str) -> bool:
        nonlocal truncated
        if len(files) >= max_files:
            truncated = True
            return False
        digest = sha256_hex(f"{kind}:{payload}".encode("utf-8"))
        files[rel] = {"sha256": digest, "size_bytes": 0, "mtime_ns": 0, "kind": kind}
        digest_pairs.append([rel, digest])
        return True

    for dirpath, dirnames, filenames in os.walk(real_root, topdown=True, onerror=_on_walk_error, followlinks=False):
        dp = Path(dirpath)
        kept_dirs: list[str] = []
        non_skipped_children = 0

        for dname in sorted(dirnames):
            dpath = dp / dname
            rel = dpath.relative_to(real_root).as_posix()
            if dname in _SKIP_DIRS:
                try:
                    sst = dpath.lstat()
                except OSError as exc:
                    raise ComposeFailure("access", f"Unreadable skipped dir under declared root {root_id!r}: {dpath}: {exc}", operation="snapshot_root") from exc
                if stat.S_ISLNK(sst.st_mode):
                    # Symlinks named like skipped dirs (e.g. .git, __pycache__) MUST still pass containment check.
                    raw_target = _check_symlink_contained(dpath, real_root, root_id, rel)
                    if not dpath.exists():
                        if not _add_sentinel(rel, "broken_symlink", raw_target):
                            truncated = True
                            break
                    elif not _add_sentinel(rel, "symlink_dir", raw_target):
                        truncated = True
                        break
                    continue
                rel_skip = f"{rel}/"
                skipped_dirs.append(rel_skip)
                if not _add_sentinel(rel_skip, "skipped_dir", f"{dname}:{sst.st_mtime_ns}:{sst.st_mode}"):
                    truncated = True
                    break
                continue
            non_skipped_children += 1
            try:
                lst = dpath.lstat()
            except OSError as exc:
                raise ComposeFailure("access", f"Unreadable entry under declared root {root_id!r}: {dpath}: {exc}", operation="snapshot_root") from exc
            if stat.S_ISLNK(lst.st_mode):
                raw_target = _check_symlink_contained(dpath, real_root, root_id, rel)
                if not dpath.exists():
                    if not _add_sentinel(rel, "broken_symlink", raw_target):
                        truncated = True
                        break
                else:
                    if not _add_sentinel(rel, "symlink_dir", raw_target):
                        truncated = True
                        break
            else:
                kept_dirs.append(dname)

        if truncated:
            dirnames[:] = []
            break

        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            non_skipped_children += 1
            fpath = dp / fname
            rel = fpath.relative_to(real_root).as_posix()
            try:
                lst = fpath.lstat()
            except OSError as exc:
                raise ComposeFailure("access", f"Unreadable entry under declared root {root_id!r}: {fpath}: {exc}", operation="snapshot_root") from exc

            if stat.S_ISLNK(lst.st_mode):
                raw_target = _check_symlink_contained(fpath, real_root, root_id, rel)
                if not fpath.exists():
                    if not _add_sentinel(rel, "broken_symlink", raw_target):
                        break
                    continue
                if fpath.is_dir():
                    if not _add_sentinel(rel, "symlink_dir", raw_target):
                        break
                    continue
                if not fpath.is_file():
                    if not _add_sentinel(rel, "special", str(lst.st_mode)):
                        break
                    continue
                # In-root symlink to a regular file: record as symlink sentinel (not followed as duplicate content)
                if not _add_sentinel(rel, "symlink_file", raw_target):
                    break
                continue

            if not stat.S_ISREG(lst.st_mode):
                if not _add_sentinel(rel, "special", str(lst.st_mode)):
                    break
                continue

            if len(files) >= max_files:
                truncated = True
                break
            if total_bytes + lst.st_size > max_bytes:
                truncated = True
                break
            try:
                digest = _file_sha256(fpath)
            except OSError as exc:
                raise ComposeFailure("access", f"Unreadable file under declared root {root_id!r}: {fpath}: {exc}", operation="snapshot_root") from exc
            files[rel] = {
                "sha256": digest,
                "size_bytes": int(lst.st_size),
                "mtime_ns": int(lst.st_mtime_ns),
            }
            digest_pairs.append([rel, digest])
            total_bytes += int(lst.st_size)

        if truncated:
            dirnames[:] = []
            break

        if dp != real_root and non_skipped_children == 0:
            rel_dir = f"{dp.relative_to(real_root).as_posix()}/"
            if not _add_sentinel(rel_dir, "empty_dir", ""):
                dirnames[:] = []
                break

    digest_pairs.sort(key=lambda pair: pair[0])
    tree_sha = sha256_hex(canonical_json(digest_pairs))
    return {
        "root_id": root_id,
        "tree_sha256": tree_sha,
        "file_count": len(files),
        "total_bytes": total_bytes,
        "truncated": truncated,
        "skipped_dirs": sorted(skipped_dirs),
        "skipped_dir_scope": "sentinel_mtime_and_mode_only_interior_not_walked",
        "files": files,
    }


def diff_root_snapshots(old: Mapping[str, Any] | None, new: Mapping[str, Any]) -> dict[str, Any]:
    """Compare two ``snapshot_root`` outputs and classify added, modified, and removed paths."""
    old_files = dict((old or {}).get("files") or {})
    new_files = dict(new.get("files") or {})
    old_keys = set(old_files)
    new_keys = set(new_files)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    modified = sorted(
        k for k in (old_keys & new_keys)
        if old_files[k].get("sha256") != new_files[k].get("sha256")
    )
    changed = bool(old is not None and (added or removed or modified or old.get("tree_sha256") != new.get("tree_sha256")))
    return {
        "changed": changed,
        "baseline_initialized": old is None,
        "added": added,
        "modified": modified,
        "removed": removed,
        "old_tree_sha256": (old or {}).get("tree_sha256"),
        "new_tree_sha256": new.get("tree_sha256"),
    }


def _extract_receipt_root_bindings(receipt: Mapping[str, Any]) -> tuple[list[dict[str, Any]], set[str] | None]:
    """Validate receipt steps/connections/roots_used strictly; fail closed on malformed entries."""
    steps = receipt.get("steps")
    if steps is not None and not isinstance(steps, list):
        raise ComposeFailure("malformed", "Receipt 'steps' must be a list", operation="check_receipt_freshness_against_roots")
    bindings: list[dict[str, Any]] = []
    for s_idx, step in enumerate(steps or []):
        if not isinstance(step, dict):
            raise ComposeFailure(
                "malformed",
                f"Malformed receipt step at index {s_idx}: expected object",
                operation="check_receipt_freshness_against_roots",
            )
        conns = step.get("connections_used")
        if conns is None:
            continue
        if not isinstance(conns, list):
            raise ComposeFailure(
                "malformed",
                f"Malformed connections_used in step {s_idx}: expected list",
                operation="check_receipt_freshness_against_roots",
            )
        for c_idx, conn in enumerate(conns):
            if not isinstance(conn, dict):
                raise ComposeFailure(
                    "malformed",
                    f"Malformed connection entry at step {s_idx}[{c_idx}]: expected object",
                    operation="check_receipt_freshness_against_roots",
                )
            if "root_id" in conn:
                if not _is_nonempty_str(conn["root_id"]):
                    raise ComposeFailure(
                        "malformed",
                        f"Empty or invalid root_id at step {s_idx}[{c_idx}]",
                        operation="check_receipt_freshness_against_roots",
                    )
                if not _is_nonempty_str(conn.get("path")):
                    raise ComposeFailure(
                        "malformed",
                        f"Empty or invalid path for root_id {conn['root_id']!r} at step {s_idx}[{c_idx}]",
                        operation="check_receipt_freshness_against_roots",
                    )
                bindings.append(conn)

    roots_used_raw = receipt.get("roots_used")
    declared_roots: set[str] | None = None
    if roots_used_raw is not None:
        if not isinstance(roots_used_raw, list) or any(not _is_nonempty_str(r) for r in roots_used_raw):
            raise ComposeFailure(
                "malformed",
                "Receipt 'roots_used' must be a list of non-empty strings",
                operation="check_receipt_freshness_against_roots",
            )
        declared_roots = {r.strip() for r in roots_used_raw}
    return bindings, declared_roots


def check_receipt_freshness_against_roots(
    receipt: Mapping[str, Any],
    roots_map: Mapping[str, Path],
    *,
    root_errors: Mapping[str, str] | None = None,
    root_policies: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Check whether a recipe receipt remains ``FRESH`` against live declared roots.

    Returns ``STALE`` on any hash change, missing/quarantined/unreadable/non-dir root,
    missing bound target, missing/empty digest, ``roots_used`` mismatch, or truncated snapshot.
    Evaluates every binding occurrence (weakest-wins; never first-wins deduplication).
    """
    if not isinstance(receipt, Mapping):
        raise ComposeFailure("malformed", "Receipt must be a JSON object", operation="check_receipt_freshness_against_roots")
    bindings, declared_roots = _extract_receipt_root_bindings(receipt)
    bound_roots = {str(c["root_id"]).strip() for c in bindings}

    changed_paths: list[str] = []
    reasons: list[str] = []

    if declared_roots is not None and declared_roots != bound_roots:
        for r in sorted(declared_roots - bound_roots):
            reasons.append(f"roots_used_unbound:{r}")
            changed_paths.append(r)
        for r in sorted(bound_roots - declared_roots):
            reasons.append(f"roots_used_undeclared:{r}")
            changed_paths.append(r)

    if not bindings and not reasons:
        return {
            "receipt_id": receipt.get("receipt_id"),
            "recipe_id": receipt.get("recipe_id"),
            "freshness": "UNKNOWN",
            "reason": "no_declared_root_bindings",
            "checked_count": 0,
            "changed_paths": [],
        }

    checked = 0
    for conn in bindings:
        rid = str(conn["root_id"]).strip()
        rel = str(conn["path"]).strip()
        checked += 1

        policy = (root_policies or {}).get(rid) or {}
        if policy.get("quarantined"):
            reasons.append(f"root_quarantined:{rid}")
            changed_paths.append(f"{rid}:{rel}")
            continue
        if root_errors and rid in root_errors:
            reasons.append(f"root_unreadable:{rid}")
            changed_paths.append(f"{rid}:{rel}")
            continue
        base = roots_map.get(rid)
        if base is None:
            reasons.append(f"root_missing:{rid}")
            changed_paths.append(f"{rid}:{rel}")
            continue
        try:
            real_base = Path(os.path.realpath(str(base)))
            if not real_base.exists():
                reasons.append(f"root_missing:{rid}")
                changed_paths.append(f"{rid}:{rel}")
                continue
            if not real_base.is_dir():
                reasons.append(f"root_not_directory:{rid}")
                changed_paths.append(f"{rid}:{rel}")
                continue
            cand = Path(rel)
            target = Path(os.path.realpath(str(cand if cand.is_absolute() else (real_base / cand))))
            if not target.is_relative_to(real_base):
                reasons.append(f"path_escape:{rid}:{rel}")
                changed_paths.append(f"{rid}:{rel}")
                continue
            if not target.exists():
                reasons.append(f"target_missing:{rid}:{rel}")
                changed_paths.append(f"{rid}:{rel}")
                continue
            raw_sha = conn.get("sha256")
            expected_sha = raw_sha.strip() if isinstance(raw_sha, str) else ""
            if target.is_file():
                if not expected_sha:
                    reasons.append(f"missing_expected_sha256:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                    continue
                actual_sha = _file_sha256(target)
                if actual_sha != expected_sha:
                    reasons.append(f"content_changed:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
            else:
                p_max_files = int(policy["max_files"]) if _is_pos_int(policy.get("max_files")) else DEFAULT_MAX_FILES
                p_max_bytes = int(policy["max_bytes"]) if _is_pos_int(policy.get("max_bytes")) else DEFAULT_MAX_BYTES
                snap = snapshot_root(target, root_id=rid, max_files=p_max_files, max_bytes=p_max_bytes)
                actual_sha = snap["tree_sha256"]
                exp_files_raw = conn.get("file_hashes")
                if snap.get("truncated"):
                    reasons.append(f"snapshot_truncated:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                    continue
                has_file_hashes = exp_files_raw is not None
                valid_file_hashes = (
                    isinstance(exp_files_raw, Mapping)
                    and len(exp_files_raw) > 0
                    and all(_is_nonempty_str(k) and _is_nonempty_str(v) for k, v in exp_files_raw.items())
                )
                if has_file_hashes and not valid_file_hashes:
                    reasons.append(f"missing_expected_sha256:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                    continue
                if not expected_sha and not valid_file_hashes:
                    reasons.append(f"missing_expected_sha256:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                    continue
                if expected_sha and actual_sha != expected_sha:
                    reasons.append(f"dir_changed:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                if valid_file_hashes:
                    act_files = {k: v["sha256"] for k, v in snap["files"].items()}
                    diffs = sorted(
                        (set(exp_files_raw) ^ set(act_files))
                        | {k for k in (set(exp_files_raw) & set(act_files)) if exp_files_raw[k] != act_files[k]}
                    )
                    if diffs:
                        reasons.append(f"dir_changed:{rid}:{rel}")
                        changed_paths.extend(f"{rid}:{d}" for d in diffs)
        except (ComposeFailure, OSError):
            reasons.append(f"root_unreadable:{rid}:{rel}")
            changed_paths.append(f"{rid}:{rel}")

    if reasons:
        return {
            "receipt_id": receipt.get("receipt_id"),
            "recipe_id": receipt.get("recipe_id"),
            "freshness": "STALE",
            "reason": ";".join(sorted(set(reasons))),
            "checked_count": checked,
            "changed_paths": sorted(set(changed_paths)),
        }
    return {
        "receipt_id": receipt.get("receipt_id"),
        "recipe_id": receipt.get("recipe_id"),
        "freshness": "FRESH",
        "reason": "all_declared_root_digests_match",
        "checked_count": checked,
        "changed_paths": [],
    }


def poll_root_changes(
    roots_map: Mapping[str, Path],
    state_path: str | Path,
    *,
    receipts: Sequence[Mapping[str, Any]] = (),
    root_policies: Mapping[str, Mapping[str, Any]] | None = None,
    purge_removed: bool = False,
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Poll declared roots once, persist CDC-lite state, and flag affected receipts ``STALE``.

    Preserves previous baseline snapshots for any root that errors during polling.
    """
    sp = Path(state_path)
    prev_roots: dict[str, dict[str, Any]] = {}
    if sp.is_file():
        try:
            loaded = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ComposeFailure(
                "malformed",
                f"Corrupt root watcher state file {sp}: {exc}",
                operation="poll_root_changes",
            ) from exc
        if (
            not isinstance(loaded, dict)
            or loaded.get("schema") != ROOT_WATCH_SCHEMA
            or not isinstance(loaded.get("roots"), dict)
        ):
            raise ComposeFailure(
                "malformed",
                f"Invalid root watcher state schema in {sp}",
                operation="poll_root_changes",
            )
        prev_roots = {
            rid: _validate_root_snapshot(str(rid), snap, sp)
            for rid, snap in loaded["roots"].items()
        }

    cur_roots: dict[str, dict[str, Any]] = {}
    root_reports: dict[str, dict[str, Any]] = {}
    root_errors: dict[str, str] = {}
    changed_root_ids: set[str] = set()
    truncated_root_ids: set[str] = set()

    for rid in sorted(roots_map):
        rp = roots_map[rid]
        policy = (root_policies or {}).get(rid) or {}
        if policy.get("quarantined"):
            msg = f"Declared root {rid!r} is quarantined ({policy.get('quarantine_reason') or 'quarantined'})"
            root_errors[rid] = msg
            root_reports[rid] = {"status": "quarantined", "truncated": False, "changed": True, "error": msg}
            changed_root_ids.add(rid)
            if rid in prev_roots:
                cur_roots[rid] = prev_roots[rid]
            continue

        eff_max_files = min(max_files, int(policy["max_files"])) if _is_pos_int(policy.get("max_files")) else max_files
        eff_max_bytes = min(max_bytes, int(policy["max_bytes"])) if _is_pos_int(policy.get("max_bytes")) else max_bytes
        try:
            snap = snapshot_root(rp, root_id=rid, max_files=eff_max_files, max_bytes=eff_max_bytes)
            diff = diff_root_snapshots(prev_roots.get(rid), snap)
            cur_roots[rid] = snap
            is_trunc = bool(snap.get("truncated"))
            if is_trunc:
                truncated_root_ids.add(rid)
            root_reports[rid] = {
                "status": "truncated" if is_trunc else "ok",
                "truncated": is_trunc,
                "file_count": snap["file_count"],
                "total_bytes": snap["total_bytes"],
                **diff,
            }
            if diff["changed"]:
                changed_root_ids.add(rid)
        except ComposeFailure as exc:
            root_errors[rid] = str(exc)
            root_reports[rid] = {"status": "error", "truncated": False, "changed": True, "error": str(exc)}
            changed_root_ids.add(rid)
            # Preserve prior baseline snapshot so restoring a mutated root still detects drift.
            if rid in prev_roots:
                cur_roots[rid] = prev_roots[rid]

    receipt_results: list[dict[str, Any]] = []
    stale_receipts: list[str] = []
    unknown_receipts: list[str] = []
    for rec in receipts:
        res = check_receipt_freshness_against_roots(
            rec,
            roots_map,
            root_errors=root_errors,
            root_policies=root_policies,
        )
        if res["freshness"] == "FRESH":
            bindings, _ = _extract_receipt_root_bindings(rec)
            used = {str(c["root_id"]).strip() for c in bindings}
            hit_trunc = sorted(used & truncated_root_ids)
            hit_roots = sorted(used & changed_root_ids)
            if hit_trunc:
                res["freshness"] = "STALE"
                res["reason"] = f"root_snapshot_truncated:{','.join(hit_trunc)}"
            elif hit_roots:
                res["freshness"] = "STALE"
                res["reason"] = f"root_changed_since_last_poll:{','.join(hit_roots)}"
        receipt_results.append(res)
        if res["freshness"] == "STALE" and res.get("receipt_id"):
            stale_receipts.append(str(res["receipt_id"]))
        elif res["freshness"] == "UNKNOWN" and res.get("receipt_id"):
            unknown_receipts.append(str(res["receipt_id"]))

    removed_from_registry = sorted(set(prev_roots) - set(roots_map))
    purged_roots: list[str] = []
    for removed_rid in removed_from_registry:
        if purge_removed:
            purged_roots.append(removed_rid)
        else:
            # Preserve prior baseline snapshot so re-adding a mutated root still detects drift.
            cur_roots[removed_rid] = prev_roots[removed_rid]

    payload = {
        "schema": ROOT_WATCH_SCHEMA,
        "polled_at_utc": utc_now_iso(),
        "roots": cur_roots,
    }
    atomic_write_json(sp, payload)
    return {
        "schema": ROOT_WATCH_SCHEMA,
        "polled_at_utc": payload["polled_at_utc"],
        "root_count": len(roots_map),
        "changed_roots": sorted(changed_root_ids),
        "truncated_roots": sorted(truncated_root_ids),
        "removed_from_registry": removed_from_registry,
        "purged_roots": purged_roots,
        "root_errors": root_errors,
        "roots": root_reports,
        "stale_receipts": stale_receipts,
        "unknown_receipts": unknown_receipts,
        "receipt_freshness": receipt_results,
    }
