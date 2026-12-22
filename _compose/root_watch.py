"""Pure-stdlib CDC-lite watcher for declared external roots and automatic receipt freshness invalidation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import os
from pathlib import Path
from typing import Any

from .io_guard import ComposeFailure, atomic_write_json, canonical_json, sha256_hex, utc_now_iso

ROOT_WATCH_SCHEMA = "compose_core.root_watch/1"
_SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "node_modules"})
_TEXT_EXTS = frozenset({".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".py", ".yaml", ".yml", ".har", ".dialog"})


def _file_sha256(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in _TEXT_EXTS:
        raw = raw.replace(b"\r\n", b"\n")
    return sha256_hex(raw)


def load_roots_map(connections_path: str | Path) -> dict[str, Path]:
    """Load ``{root_id: Path}`` from a ``connections.json`` registry.

    Fails closed on non-list ``roots``, malformed entries, or duplicate ``root_id`` values.
    """
    p = Path(connections_path)
    if not p.is_file():
        raise ComposeFailure("access", f"Connections registry not found: {p}", operation="load_roots_map")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ComposeFailure("malformed", f"Invalid connections registry {p}: {exc}", operation="load_roots_map") from exc
    if not isinstance(doc, dict):
        raise ComposeFailure("malformed", f"Connections registry must be a JSON object: {p}", operation="load_roots_map")
    roots_raw = doc.get("roots", [])
    if not isinstance(roots_raw, list):
        raise ComposeFailure("malformed", f"Registry 'roots' must be a list in {p}", operation="load_roots_map")
    out: dict[str, Path] = {}
    for idx, item in enumerate(roots_raw):
        if not isinstance(item, dict):
            raise ComposeFailure("malformed", f"Malformed root entry at index {idx} in {p}", operation="load_roots_map")
        raw_id = item.get("root_id")
        raw_path = item.get("path")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ComposeFailure("malformed", f"Missing or invalid root_id at index {idx} in {p}", operation="load_roots_map")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ComposeFailure("malformed", f"Missing or invalid path for root {raw_id!r} in {p}", operation="load_roots_map")
        rid = raw_id.strip()
        if rid in out:
            raise ComposeFailure("malformed", f"Duplicate root_id {rid!r} in {p}", operation="load_roots_map")
        out[rid] = Path(os.path.realpath(raw_path))
    return out


def snapshot_root(
    root_path: str | Path,
    *,
    root_id: str = "root",
    max_files: int = 2000,
    max_bytes: int = 64 * 1024 * 1024,
) -> dict[str, Any]:
    """Snapshot a declared external root directory deterministically (stdlib only).

    Fails closed if the root does not exist, is not a directory, or is unreadable.
    """
    rp = Path(root_path)
    try:
        real_root = Path(os.path.realpath(str(rp)))
        if not real_root.exists():
            raise ComposeFailure("access", f"Declared root {root_id!r} does not exist: {rp}", operation="snapshot_root")
        if not real_root.is_dir():
            raise ComposeFailure("access", f"Declared root {root_id!r} is not a directory: {rp}", operation="snapshot_root")
        # Probe directory listing explicitly to fail closed on permission errors.
        _ = next(iter(real_root.iterdir()), None)
    except ComposeFailure:
        raise
    except OSError as exc:
        raise ComposeFailure("access", f"Declared root {root_id!r} is unreadable: {exc}", operation="snapshot_root") from exc

    files: dict[str, dict[str, Any]] = {}
    digest_pairs: list[list[str]] = []
    total_bytes = 0
    truncated = False
    try:
        candidates = sorted(real_root.rglob("*"))
    except OSError as exc:
        raise ComposeFailure("access", f"Declared root {root_id!r} traversal failed: {exc}", operation="snapshot_root") from exc

    for fp in candidates:
        rel_parts = fp.relative_to(real_root).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            continue
        if not fp.is_file():
            continue
        if len(files) >= max_files:
            truncated = True
            break
        try:
            st = fp.stat()
            if total_bytes + st.st_size > max_bytes:
                truncated = True
                break
            digest = _file_sha256(fp)
        except OSError as exc:
            raise ComposeFailure("access", f"Unreadable file under declared root {root_id!r}: {fp}: {exc}", operation="snapshot_root") from exc
        rel = fp.relative_to(real_root).as_posix()
        files[rel] = {
            "sha256": digest,
            "size_bytes": int(st.st_size),
            "mtime_ns": int(st.st_mtime_ns),
        }
        digest_pairs.append([rel, digest])
        total_bytes += int(st.st_size)

    digest_pairs.sort(key=lambda pair: pair[0])
    tree_sha = sha256_hex(canonical_json(digest_pairs))
    return {
        "root_id": root_id,
        "tree_sha256": tree_sha,
        "file_count": len(files),
        "total_bytes": total_bytes,
        "truncated": truncated,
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


def _iter_receipt_root_bindings(receipt: Mapping[str, Any]) -> list[dict[str, Any]]:
    bindings: list[dict[str, Any]] = []
    for step in receipt.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for conn in step.get("connections_used") or []:
            if isinstance(conn, dict) and conn.get("root_id"):
                bindings.append(conn)
    return bindings


def check_receipt_freshness_against_roots(
    receipt: Mapping[str, Any],
    roots_map: Mapping[str, Path],
    *,
    root_errors: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Check whether a recipe receipt remains ``FRESH`` against live declared roots.

    Returns ``STALE`` on any hash change, missing/unreadable root, or missing bound target.
    """
    bindings = _iter_receipt_root_bindings(receipt)
    if not bindings:
        return {
            "receipt_id": receipt.get("receipt_id"),
            "recipe_id": receipt.get("recipe_id"),
            "freshness": "UNKNOWN",
            "reason": "no_declared_root_bindings",
            "checked_count": 0,
            "changed_paths": [],
        }

    changed_paths: list[str] = []
    reasons: list[str] = []
    seen: set[tuple[str, str]] = set()
    checked = 0
    for conn in bindings:
        rid = str(conn.get("root_id") or "")
        rel = str(conn.get("path") or "").strip()
        key = (rid, rel)
        if key in seen:
            continue
        seen.add(key)
        checked += 1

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
                snap = snapshot_root(target, root_id=rid)
                actual_sha = snap["tree_sha256"]
                exp_files = conn.get("file_hashes")
                if snap.get("truncated"):
                    reasons.append(f"snapshot_truncated:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                    continue
                if isinstance(exp_files, Mapping):
                    act_files = {k: v["sha256"] for k, v in snap["files"].items()}
                    diffs = sorted(
                        (set(exp_files) ^ set(act_files))
                        | {k for k in (set(exp_files) & set(act_files)) if exp_files[k] != act_files[k]}
                    )
                    if diffs:
                        reasons.append(f"dir_changed:{rid}:{rel}")
                        changed_paths.extend(f"{rid}:{d}" for d in diffs)
                elif not expected_sha:
                    reasons.append(f"missing_expected_sha256:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
                elif actual_sha != expected_sha:
                    reasons.append(f"dir_changed:{rid}:{rel}")
                    changed_paths.append(f"{rid}:{rel}")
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
    max_files: int = 2000,
    max_bytes: int = 64 * 1024 * 1024,
) -> dict[str, Any]:
    """Poll declared roots once, persist CDC-lite state, and flag affected receipts ``STALE``."""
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
        prev_roots = loaded["roots"]

    cur_roots: dict[str, dict[str, Any]] = {}
    root_reports: dict[str, dict[str, Any]] = {}
    root_errors: dict[str, str] = {}
    changed_root_ids: set[str] = set()
    truncated_root_ids: set[str] = set()

    for rid in sorted(roots_map):
        rp = roots_map[rid]
        try:
            snap = snapshot_root(rp, root_id=rid, max_files=max_files, max_bytes=max_bytes)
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

    receipt_results: list[dict[str, Any]] = []
    stale_receipts: list[str] = []
    for rec in receipts:
        res = check_receipt_freshness_against_roots(rec, roots_map, root_errors=root_errors)
        if res["freshness"] == "FRESH":
            used = {str(c.get("root_id")) for c in _iter_receipt_root_bindings(rec) if c.get("root_id")}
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
        "root_errors": root_errors,
        "roots": root_reports,
        "stale_receipts": stale_receipts,
        "receipt_freshness": receipt_results,
    }
