"""Pure-stdlib isolated task workspace with snapshot/restore bound to verified receipts.

Original stdlib implementation (no new dependencies):
- Implements isolation-then-sync as a mechanism: snapshot a declared root into an
  external workspace directory (disjoint from the root), mutate freely in ``work/``,
  diff against the immutable ``baseline/``, promote only an explicitly owned file list,
  or restore the root to its snapshot state with re-hash verification.
- Every lifecycle action (``create``, ``promote``, ``restore``, ``discard``) emits a
  SHA-256 sealed receipt binding root identity, manifest seal, file list, actor label,
  expiry, and full policy dictionary.
- Data is parsed strictly as inert content and never executed.
- **Explicit limitation**: this is copy-and-sync directory isolation, **NOT** a security
  sandbox or container, and ``wsman:``/``wsrec:`` seals are unkeyed SHA-256 tamper-evident
  checksums (against accidental edits), not keyed cryptographic signatures.
- **Diff scope**: git unified diff text headers only (``diff --git``, ``---``/``+++``);
  binary or non-UTF-8 files are flagged out of scope and never represented as text hunks.
- **Coverage honesty**: empty roots report ``coverage.status = "unknown"`` with
  ``absence_claimable = False``. Ignored directories (including symlinked subdirectories
  inside ignored directories — closing the spannercg residual) and budget-truncated
  snapshots report ``coverage.status = "partial"`` with ``absence_claimable = False``,
  and budget truncation blocks ``promote``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import difflib
import errno
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from typing import Any
import unicodedata

from .budget_ledger import (
    _HEX64_RX,
    _reject_json_constant,
    _require_id,
    _require_strict_bool,
    _sanitize_label,
    _strict_json_canonical,
)
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_text

TASK_WORKSPACE_SCHEMA = "gov_core.task_workspace/1"
WORKSPACE_MANIFEST_SCHEMA = "gov_core.workspace_manifest/1"
WORKSPACE_RECEIPT_SCHEMA = "gov_core.workspace_receipt/1"
WORKSPACE_DIFF_SCHEMA = "gov_core.workspace_diff/1"
TASK_WORKSPACE_REPORT_SCHEMA = "gov_core.task_workspace_pipeline_report/1"

DEFAULT_MAX_FILES = 2_000
DEFAULT_MAX_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_AGE_SECONDS = 86_400
DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset({
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
})

_MAX_SYMLINK_HOPS = 40
_MAX_SKIPPED_ENTRIES = 500
_MAX_MUTATIONS = 500

_MANIFEST_SEAL_RX = re.compile(r"^wsman:[0-9a-f]{64}$")
_RECEIPT_SEAL_RX = re.compile(r"^wsrec:[0-9a-f]{64}$")
_ENCODED_TRAVERSAL_RX = re.compile(r"(?:%2e|%2f|%5c|%00)", re.IGNORECASE)
_DRIVE_RX = re.compile(r"^[A-Za-z]:")
_CONTROL_RX = re.compile(r"[\x00-\x1f\x7f]")

_VALID_ACTIONS = frozenset({"create", "promote", "restore", "discard"})
_VALID_COVERAGE_STATUSES = frozenset({"complete", "partial", "unknown"})
_VALID_WORKSPACE_STATUSES = frozenset({"active", "discarded"})
_VALID_MUTATION_OPS = frozenset({"write", "delete"})

_ALLOWED_BUDGET_KEYS = frozenset({"max_files", "max_bytes", "max_file_bytes", "max_age_seconds"})
_ALLOWED_POLICY_KEYS = frozenset({
    "max_files",
    "max_bytes",
    "max_file_bytes",
    "max_age_seconds",
    "ignored_dirs",
    "follow_symlinks",
    "allow_hardlinks",
    "promote_allowed",
})
_ALLOWED_FILE_ENTRY_KEYS = frozenset({"sha256", "size_bytes", "mode", "kind"})
_ALLOWED_SYMLINK_ENTRY_KEYS = frozenset({"sha256", "target", "kind"})
_ALLOWED_SKIPPED_ENTRY_KEYS = frozenset({"path", "reason", "state", "ignored_root"})
_ALLOWED_COVERAGE_KEYS = frozenset({"scope", "status", "truncated", "omitted_count", "absence_claimable"})
_ALLOWED_MANIFEST_KEYS = frozenset({
    "schema",
    "workspace_id",
    "task_id",
    "root_id",
    "root_path_sha256",
    "actor",
    "created_at_utc",
    "expires_at_utc",
    "policy",
    "ignored_dirs",
    "ignored_dirs_seen",
    "files",
    "symlinks",
    "skipped_entries",
    "skipped_count",
    "file_count",
    "symlink_count",
    "total_bytes",
    "empty_root",
    "truncated",
    "truncation_reasons",
    "omitted_count",
    "promote_allowed",
    "coverage",
    "tree_sha256",
    "sandbox_claim",
    "data_only",
    "executable",
    "manifest_seal",
})
_ALLOWED_RECEIPT_KEYS = frozenset({
    "schema",
    "receipt_id",
    "action",
    "workspace_id",
    "task_id",
    "root_id",
    "root_path_sha256",
    "manifest_seal",
    "actor",
    "issued_at_utc",
    "expires_at_utc",
    "policy",
    "files",
    "deleted_files",
    "unpromoted_workspace_changes",
    "expected_root_tree_sha256",
    "after_tree_sha256",
    "forced",
    "conflicted_paths",
    "restore_scope",
    "declared_files_verified",
    "tree_verified_full",
    "coverage_status",
    "absence_claimable",
    "sandbox_claim",
    "seal_kind",
    "receipt_seal",
})
_ALLOWED_STATE_KEYS = frozenset({
    "schema",
    "workspace_id",
    "task_id",
    "root_id",
    "status",
    "manifest_seal",
    "last_expected_root_tree_sha256",
    "consumed_restore_receipts",
    "receipts",
})
_ALLOWED_PIPELINE_MANIFEST_KEYS = frozenset({
    "workspace_id",
    "task_id",
    "root_id",
    "label",
    "root_dir",
    "actor",
    "ephemeral_copy",
    "budgets",
    "ignored_dirs",
    "mutations",
    "owned_files",
    "delete_files",
    "strict_owned_only",
    "run_restore",
    "run_discard",
    "now_utc",
})
_ALLOWED_MUTATION_KEYS = frozenset({"op", "path", "content"})
_WORKSPACE_STATE_SCHEMA = "gov_core.workspace_state/1"


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise TargetFailure(
                "conflict",
                f"Duplicate JSON key {key!r} rejected (fail closed)",
                operation="task_workspace_strict_json",
                format="json",
            )
        out[key] = value
    return out


def _strict_read_json(path: str | Path, max_bytes: int, *, operation: str) -> Any:
    """Read bounded JSON strictly refusing NaN/Infinity/-Infinity and duplicate object keys."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise TargetFailure(
            "malformed",
            f"Invalid JSON in {Path(path).name}: {exc}",
            operation=operation,
            path=path,
            format="json",
        ) from exc


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ws_tmp_", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
        if mode is not None:
            try:
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    raw = (_strict_json_canonical(payload) + "\n").encode("utf-8")
    _atomic_write_bytes(path, raw)


def _reject_unknown_keys(
    obj: Mapping[str, Any],
    allowed: frozenset[str],
    *,
    context: str,
    operation: str,
) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise TargetFailure(
            "malformed",
            f"Unknown key(s) in {context}: {unknown}",
            operation=operation,
        )


def _require_strict_pos_int(value: Any, *, field_name: str, operation: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict positive integer, got {type(value).__name__}={value!r}",
            operation=operation,
        )
    return value


def _require_strict_nonneg_int(value: Any, *, field_name: str, operation: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict non-negative integer, got {type(value).__name__}={value!r}",
            operation=operation,
        )
    return value


def _require_digest_hex(value: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(value, str) or not _HEX64_RX.match(value.strip().lower()):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a 64-hex sha256 digest",
            operation=operation,
        )
    return value.strip().lower()


def _parse_iso_utc(raw: Any, *, field_name: str, operation: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a non-empty ISO-8601 UTC timestamp string",
            operation=operation,
        )
    text = raw.strip()
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise TargetFailure(
            "malformed",
            f"Invalid ISO-8601 timestamp in {field_name!r}: {raw!r}",
            operation=operation,
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class WorkspaceBudgets:
    """Strict positive integer budgets for isolated task workspace snapshots."""

    max_files: int = DEFAULT_MAX_FILES
    max_bytes: int = DEFAULT_MAX_BYTES
    max_file_bytes: int | None = None
    max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS

    def __post_init__(self) -> None:
        _require_strict_pos_int(self.max_files, field_name="max_files", operation="workspace_budgets")
        _require_strict_pos_int(self.max_bytes, field_name="max_bytes", operation="workspace_budgets")
        eff_file = (
            min(DEFAULT_MAX_FILE_BYTES, self.max_bytes)
            if self.max_file_bytes is None
            else self.max_file_bytes
        )
        _require_strict_pos_int(eff_file, field_name="max_file_bytes", operation="workspace_budgets")
        _require_strict_pos_int(self.max_age_seconds, field_name="max_age_seconds", operation="workspace_budgets")
        object.__setattr__(self, "max_file_bytes", eff_file)

    def to_dict(self) -> dict[str, int]:
        return {
            "max_files": int(self.max_files),
            "max_bytes": int(self.max_bytes),
            "max_file_bytes": int(self.max_file_bytes or 0),
            "max_age_seconds": int(self.max_age_seconds),
        }


def _parse_budgets(raw: Any, *, operation: str) -> WorkspaceBudgets:
    if raw is None:
        return WorkspaceBudgets()
    if isinstance(raw, WorkspaceBudgets):
        return raw
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", "Field 'budgets' must be an object or null", operation=operation)
    _reject_unknown_keys(raw, _ALLOWED_BUDGET_KEYS, context="budgets", operation=operation)
    kwargs: dict[str, int] = {}
    for k in ("max_files", "max_bytes", "max_file_bytes", "max_age_seconds"):
        if k in raw:
            kwargs[k] = _require_strict_pos_int(raw[k], field_name=f"budgets.{k}", operation=operation)
    return WorkspaceBudgets(**kwargs)


def _validate_rel_path(raw: Any, *, field_name: str, operation: str) -> str:
    """Validate a portable relative POSIX path (refuses absolute, traversal, encoded traversal, backslash, NUL)."""
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a non-empty relative path string",
            operation=operation,
        )
    text = raw
    if text != text.strip():
        raise TargetFailure(
            "malformed",
            f"Leading/trailing whitespace refused in {field_name!r}: {raw!r}",
            operation=operation,
        )
    if _CONTROL_RX.search(text) or "\\" in text or text.startswith("/") or _DRIVE_RX.match(text):
        raise TargetFailure(
            "access",
            f"path_traversal_refused:{field_name}:{raw!r}",
            operation=operation,
        )
    if _ENCODED_TRAVERSAL_RX.search(text):
        raise TargetFailure(
            "access",
            f"encoded_path_traversal_refused:{field_name}:{raw!r}",
            operation=operation,
        )
    parts = text.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise TargetFailure(
            "access",
            f"path_traversal_refused:{field_name}:{raw!r}",
            operation=operation,
        )
    return text


def _validate_ignored_dirs(raw: Any, *, operation: str) -> list[str]:
    if raw is None:
        return sorted(DEFAULT_IGNORED_DIRS)
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raise TargetFailure(
            "malformed",
            "Field 'ignored_dirs' must be a list of directory names",
            operation=operation,
        )
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise TargetFailure(
                "malformed",
                f"Invalid entry in 'ignored_dirs': {item!r}",
                operation=operation,
            )
        name = item.strip()
        if (
            _CONTROL_RX.search(name)
            or "/" in name
            or "\\" in name
            or name in (".", "..")
            or _ENCODED_TRAVERSAL_RX.search(name)
        ):
            raise TargetFailure(
                "access",
                f"Invalid ignored dir name refused: {item!r}",
                operation=operation,
            )
        seen.add(name)
    return sorted(seen)


def _detect_path_collisions(paths: Sequence[str], *, context: str, operation: str) -> None:
    """Reject case-insensitivity and Unicode NFC normalization filename collisions."""
    nfc_map: dict[str, str] = {}
    fold_map: dict[str, str] = {}
    for p in sorted(set(paths)):
        nfc = unicodedata.normalize("NFC", p)
        if nfc in nfc_map and nfc_map[nfc] != p:
            raise TargetFailure(
                "conflict",
                f"path_collision:unicode_normalization:{context}:{nfc_map[nfc]!r}<->{p!r}",
                operation=operation,
            )
        nfc_map[nfc] = p
        folded = nfc.casefold()
        if folded in fold_map and fold_map[folded] != p:
            raise TargetFailure(
                "conflict",
                f"path_collision:case_sensitivity:{context}:{fold_map[folded]!r}<->{p!r}",
                operation=operation,
            )
        fold_map[folded] = p


def _norm_root_identity(path: Path) -> str:
    real = os.path.realpath(str(path))
    norm = os.path.normcase(real)
    return sha256_hex(norm.encode("utf-8"))


def _require_existing_dir(raw: Any, *, field_name: str, operation: str) -> Path:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise TargetFailure("malformed", f"Missing or empty {field_name!r}", operation=operation)
    if not isinstance(raw, (str, Path)):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a path string or Path, got {type(raw).__name__}",
            operation=operation,
        )
    p = Path(raw)
    try:
        if not p.exists():
            raise TargetFailure("access", f"Directory does not exist for {field_name!r}: {p.name}", operation=operation)
        real = Path(os.path.realpath(str(p)))
        if not real.is_dir():
            raise TargetFailure("selection", f"Path for {field_name!r} must be a directory: {p.name}", operation=operation)
        return real
    except TargetFailure:
        raise
    except OSError as exc:
        raise TargetFailure("access", f"Unreadable directory for {field_name!r}: {exc}", operation=operation) from exc


def _require_workspace_path(raw: Any, *, operation: str) -> Path:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise TargetFailure("malformed", "Missing or empty 'workspace_dir'", operation=operation)
    if not isinstance(raw, (str, Path)):
        raise TargetFailure(
            "malformed",
            f"Field 'workspace_dir' must be a path string or Path, got {type(raw).__name__}",
            operation=operation,
        )
    return Path(os.path.realpath(str(Path(raw))))


def _check_workspace_disjoint(real_root: Path, real_ws: Path, *, operation: str) -> None:
    if real_ws == real_root or real_ws.is_relative_to(real_root):
        raise TargetFailure(
            "access",
            "workspace_self_inclusion: workspace_dir must be outside the declared root",
            operation=operation,
        )
    if real_root.is_relative_to(real_ws):
        raise TargetFailure(
            "access",
            "root_inside_workspace: declared root must not reside inside workspace_dir",
            operation=operation,
        )


def _is_link_mode(path: Path) -> bool:
    if os.path.islink(path):
        return True
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return False


def _check_symlink_safety(
    link_path: Path,
    real_root: Path,
    *,
    rel_label: str,
    operation: str,
) -> str:
    """Refuse symlink escapes and symlink loops without following out of ``real_root``."""
    try:
        initial_target = os.readlink(link_path)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation) from exc
        raise TargetFailure("access", f"symlink_unreadable:{rel_label}:{exc}", operation=operation) from exc

    visited: set[str] = {os.path.normcase(os.path.abspath(str(link_path)))}
    cur = link_path
    cur_target = initial_target

    for _hop in range(_MAX_SYMLINK_HOPS):
        cand_raw = Path(cur_target)
        joined = cand_raw if cand_raw.is_absolute() else (cur.parent / cand_raw)
        cand_abs = Path(os.path.abspath(str(joined)))
        cand_norm = os.path.normcase(str(cand_abs))

        if not cand_abs.is_relative_to(real_root):
            raise TargetFailure(
                "access",
                f"symlink_escape:{rel_label}: symlink target escapes declared root",
                operation=operation,
            )
        if cand_norm in visited:
            raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation)
        # Ancestor directory self-reference loop (e.g., sub/loop -> .. or sub/loop -> .).
        link_parent_abs = Path(os.path.abspath(str(link_path.parent)))
        if cand_abs != link_path and link_parent_abs.is_relative_to(cand_abs) and os.path.islink(link_path):
            # Only a loop if the link itself is a directory link or points at a parent of itself.
            if cand_abs == link_parent_abs or link_path.parent.is_relative_to(cand_abs):
                if os.path.normcase(str(cand_abs)) != os.path.normcase(str(link_parent_abs)) or cur_target in (".", "./"):
                    raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation)
                # Pointing straight at its own parent directory creates an infinite traversal cycle.
                raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation)

        visited.add(cand_norm)
        if not os.path.islink(cand_abs):
            break
        try:
            cur_target = os.readlink(cand_abs)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation) from exc
            break
        cur = cand_abs
    else:
        raise TargetFailure("access", f"symlink_loop:{rel_label}: exceeded max symlink hops", operation=operation)

    try:
        resolved = Path(os.path.realpath(str(link_path)))
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise TargetFailure("access", f"symlink_loop:{rel_label}", operation=operation) from exc
        raise TargetFailure("access", f"symlink_unreadable:{rel_label}:{exc}", operation=operation) from exc

    if not resolved.is_relative_to(real_root):
        raise TargetFailure(
            "access",
            f"symlink_escape:{rel_label}: resolved symlink escapes declared root",
            operation=operation,
        )
    return initial_target


def _compute_tree_sha256(
    files: Mapping[str, Mapping[str, Any]],
    symlinks: Mapping[str, Mapping[str, Any]],
) -> str:
    pairs: list[list[str]] = []
    for rel, meta in files.items():
        pairs.append([rel, "file", str(meta["sha256"])])
    for rel, meta in symlinks.items():
        pairs.append([rel, str(meta["kind"]), str(meta["sha256"])])
    pairs.sort(key=lambda item: (item[0], item[1]))
    return sha256_hex(_strict_json_canonical(pairs))


def _expected_coverage_dict(
    *,
    file_count: int,
    symlink_count: int,
    skipped_count: int,
    omitted_count: int,
    truncated: bool,
) -> dict[str, Any]:
    empty_root = file_count == 0 and symlink_count == 0 and skipped_count == 0 and omitted_count == 0
    if empty_root:
        return CoverageDeclaration(scope="task_workspace", status="unknown", truncated=False, omitted_count=0).to_dict()
    if truncated or skipped_count > 0 or omitted_count > 0:
        return CoverageDeclaration(
            scope="task_workspace",
            status="partial",
            truncated=truncated,
            omitted_count=skipped_count + omitted_count,
        ).to_dict()
    return CoverageDeclaration.complete("task_workspace").to_dict()


def _walk_directory(
    real_root: Path,
    *,
    ignored_dirs: frozenset[str],
    budgets: WorkspaceBudgets,
    reject_symlink_escape: bool = True,
    reject_hardlinks: bool = True,
    enforce_budgets: bool = True,
    read_contents: bool = True,
    operation: str = "walk_directory",
) -> dict[str, Any]:
    """Walk a directory without following symlinks, enforcing containment, hardlink, and budget rules."""
    files: dict[str, dict[str, Any]] = {}
    file_bytes_map: dict[str, bytes] = {}
    symlinks: dict[str, dict[str, Any]] = {}
    skipped_entries: list[dict[str, Any]] = []
    skipped_total = 0
    ignored_dirs_seen: set[str] = set()
    total_bytes = 0
    truncated = False
    truncation_reasons: set[str] = set()
    omitted_count = 0
    seen_inodes: dict[tuple[int, int], str] = {}

    def _record_skip(path_rel: str, reason: str, ignored_root: str | None = None) -> None:
        nonlocal skipped_total
        skipped_total += 1
        if len(skipped_entries) < _MAX_SKIPPED_ENTRIES:
            entry: dict[str, Any] = {
                "path": path_rel,
                "reason": reason,
                "state": "unknown",
            }
            if ignored_root is not None:
                entry["ignored_root"] = ignored_root
            skipped_entries.append(entry)

    def _walk_ignored_dir(ignored_dir: Path, ignored_root_name: str) -> None:
        # Close spannercg residual: explicitly inspect and count symlinked subdirs inside ignored dirs
        # without ever recursing into them.
        for icur, isubdirs, ifiles in os.walk(ignored_dir, topdown=True, followlinks=False):
            icur_path = Path(icur)
            next_subdirs: list[str] = []
            for sd in sorted(isubdirs):
                sd_path = icur_path / sd
                rel_sd = sd_path.relative_to(real_root).as_posix()
                if _is_link_mode(sd_path):
                    _record_skip(rel_sd, "ignored_dir_symlink_subdir", ignored_root=ignored_root_name)
                    continue
                next_subdirs.append(sd)
            isubdirs[:] = next_subdirs
            for ifname in sorted(ifiles):
                if_path = icur_path / ifname
                rel_if = if_path.relative_to(real_root).as_posix()
                if _is_link_mode(if_path):
                    _record_skip(rel_if, "ignored_dir_symlink_file", ignored_root=ignored_root_name)
                else:
                    _record_skip(rel_if, "ignored_dir", ignored_root=ignored_root_name)

    def _on_walk_error(exc: OSError) -> None:
        raise TargetFailure("access", f"Unreadable directory during walk: {exc}", operation=operation) from exc

    for cur_dir, dirnames, filenames in os.walk(real_root, topdown=True, onerror=_on_walk_error, followlinks=False):
        cur_path = Path(cur_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            dpath = cur_path / dname
            rel_d = dpath.relative_to(real_root).as_posix()
            rel_d = _validate_rel_path(rel_d, field_name="dir_path", operation=operation)

            if _is_link_mode(dpath):
                if reject_symlink_escape:
                    raw_target = _check_symlink_safety(dpath, real_root, rel_label=rel_d, operation=operation)
                else:
                    raw_target = os.readlink(dpath)
                if dname in ignored_dirs:
                    _record_skip(rel_d, "ignored_dir_symlink", ignored_root=dname)
                else:
                    symlinks[rel_d] = {
                        "kind": "symlink_dir",
                        "target": raw_target,
                        "sha256": sha256_hex(f"symlink_dir:{raw_target}".encode("utf-8")),
                    }
                continue

            if dname in ignored_dirs:
                ignored_dirs_seen.add(rel_d)
                _walk_ignored_dir(dpath, dname)
                continue

            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = cur_path / fname
            rel_f = fpath.relative_to(real_root).as_posix()
            rel_f = _validate_rel_path(rel_f, field_name="file_path", operation=operation)

            if _is_link_mode(fpath):
                if reject_symlink_escape:
                    raw_target = _check_symlink_safety(fpath, real_root, rel_label=rel_f, operation=operation)
                else:
                    raw_target = os.readlink(fpath)
                symlinks[rel_f] = {
                    "kind": "symlink_file",
                    "target": raw_target,
                    "sha256": sha256_hex(f"symlink_file:{raw_target}".encode("utf-8")),
                }
                continue

            try:
                st = os.lstat(fpath)
            except OSError as exc:
                raise TargetFailure("access", f"Unable to lstat {rel_f}: {exc}", operation=operation) from exc

            if not stat.S_ISREG(st.st_mode):
                _record_skip(rel_f, "non_regular_file")
                continue

            if reject_hardlinks:
                inode_key = (int(st.st_dev), int(st.st_ino))
                if st.st_nlink > 1 or (st.st_ino != 0 and inode_key in seen_inodes):
                    raise TargetFailure(
                        "access",
                        f"hardlink_alias:{rel_f}: nlink={st.st_nlink}",
                        operation=operation,
                    )
                if st.st_ino != 0:
                    seen_inodes[inode_key] = rel_f

            if enforce_budgets:
                if len(files) >= budgets.max_files:
                    truncated = True
                    omitted_count += 1
                    truncation_reasons.add("max_files_exceeded")
                    _record_skip(rel_f, "max_files_exceeded")
                    continue
                if st.st_size > int(budgets.max_file_bytes or 0):
                    truncated = True
                    omitted_count += 1
                    truncation_reasons.add("max_file_bytes_exceeded")
                    _record_skip(rel_f, "max_file_bytes_exceeded")
                    continue
                if total_bytes + st.st_size > budgets.max_bytes:
                    truncated = True
                    omitted_count += 1
                    truncation_reasons.add("max_bytes_exceeded")
                    _record_skip(rel_f, "max_bytes_exceeded")
                    continue

            max_read = int(budgets.max_file_bytes or DEFAULT_MAX_FILE_BYTES) if enforce_budgets else max(st.st_size, DEFAULT_MAX_FILE_BYTES)
            try:
                with open(fpath, "rb") as fh:
                    raw = fh.read(max_read + 1)
            except OSError as exc:
                raise TargetFailure("access", f"Unable to read {rel_f}: {exc}", operation=operation) from exc

            if enforce_budgets and len(raw) > int(budgets.max_file_bytes or 0):
                truncated = True
                omitted_count += 1
                truncation_reasons.add("max_file_bytes_exceeded")
                _record_skip(rel_f, "max_file_bytes_exceeded")
                continue
            if enforce_budgets and total_bytes + len(raw) > budgets.max_bytes:
                truncated = True
                omitted_count += 1
                truncation_reasons.add("max_bytes_exceeded")
                _record_skip(rel_f, "max_bytes_exceeded")
                continue

            digest = sha256_hex(raw)
            files[rel_f] = {
                "sha256": digest,
                "size_bytes": len(raw),
                "mode": int(stat.S_IMODE(st.st_mode)),
                "kind": "file",
            }
            if read_contents:
                file_bytes_map[rel_f] = raw
            total_bytes += len(raw)

    all_paths = list(files.keys()) + list(symlinks.keys())
    _detect_path_collisions(all_paths, context=operation, operation=operation)
    skipped_entries.sort(key=lambda item: (item["path"], item["reason"]))
    tree_sha = _compute_tree_sha256(files, symlinks)
    return {
        "files": {k: files[k] for k in sorted(files)},
        "file_bytes": file_bytes_map,
        "symlinks": {k: symlinks[k] for k in sorted(symlinks)},
        "skipped_entries": skipped_entries,
        "skipped_count": skipped_total,
        "ignored_dirs_seen": sorted(ignored_dirs_seen),
        "total_bytes": total_bytes,
        "truncated": truncated,
        "truncation_reasons": sorted(truncation_reasons),
        "omitted_count": omitted_count,
        "tree_sha256": tree_sha,
    }


def compute_manifest_seal(manifest: Mapping[str, Any]) -> str:
    """Compute the unkeyed SHA-256 tamper-evident ``wsman:`` seal for a manifest dict."""
    body = {k: v for k, v in manifest.items() if k != "manifest_seal"}
    return "wsman:" + sha256_hex(_strict_json_canonical(body))


def compute_workspace_receipt_seal(receipt: Mapping[str, Any]) -> str:
    """Compute the unkeyed SHA-256 tamper-evident ``wsrec:`` seal binding all receipt & policy fields."""
    body = {k: v for k, v in receipt.items() if k != "receipt_seal"}
    return "wsrec:" + sha256_hex(_strict_json_canonical(body))


def _validate_policy_dict(policy: Any, *, operation: str) -> dict[str, Any]:
    if not isinstance(policy, dict):
        raise TargetFailure("malformed", "Field 'policy' must be a JSON object", operation=operation)
    _reject_unknown_keys(policy, _ALLOWED_POLICY_KEYS, context="policy", operation=operation)
    missing = sorted(_ALLOWED_POLICY_KEYS - set(policy.keys()))
    if missing:
        raise TargetFailure("malformed", f"Missing required policy field(s): {missing}", operation=operation)
    max_files = _require_strict_pos_int(policy["max_files"], field_name="policy.max_files", operation=operation)
    max_bytes = _require_strict_pos_int(policy["max_bytes"], field_name="policy.max_bytes", operation=operation)
    max_file_bytes = _require_strict_pos_int(policy["max_file_bytes"], field_name="policy.max_file_bytes", operation=operation)
    max_age_seconds = _require_strict_pos_int(policy["max_age_seconds"], field_name="policy.max_age_seconds", operation=operation)
    ignored = _validate_ignored_dirs(policy["ignored_dirs"], operation=operation)
    if policy["ignored_dirs"] != ignored:
        raise TargetFailure("integrity", "Policy 'ignored_dirs' must be canonical sorted unique list", operation=operation)
    follow_symlinks = _require_strict_bool(policy["follow_symlinks"], field_name="policy.follow_symlinks", operation=operation)
    allow_hardlinks = _require_strict_bool(policy["allow_hardlinks"], field_name="policy.allow_hardlinks", operation=operation)
    promote_allowed = _require_strict_bool(policy["promote_allowed"], field_name="policy.promote_allowed", operation=operation)
    if follow_symlinks:
        raise TargetFailure("access", "Policy 'follow_symlinks=true' is refused fail-closed", operation=operation)
    if allow_hardlinks:
        raise TargetFailure("access", "Policy 'allow_hardlinks=true' is refused fail-closed", operation=operation)
    return {
        "max_files": max_files,
        "max_bytes": max_bytes,
        "max_file_bytes": max_file_bytes,
        "max_age_seconds": max_age_seconds,
        "ignored_dirs": ignored,
        "follow_symlinks": follow_symlinks,
        "allow_hardlinks": allow_hardlinks,
        "promote_allowed": promote_allowed,
    }


def _verify_dir_matches_manifest_files(
    target_dir: Path,
    manifest_files: Mapping[str, Mapping[str, Any]],
    *,
    label: str,
    operation: str,
) -> None:
    """Verify ``target_dir`` contains exactly ``manifest_files`` with matching SHA-256 digests."""
    if not target_dir.is_dir():
        raise TargetFailure("integrity", f"Missing workspace {label} directory", operation=operation)
    real_dir = Path(os.path.realpath(str(target_dir)))
    walk = _walk_directory(
        real_dir,
        ignored_dirs=frozenset(),
        budgets=WorkspaceBudgets(max_files=max(DEFAULT_MAX_FILES, len(manifest_files) + 10)),
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=False,
        operation=operation,
    )
    if walk["symlinks"]:
        raise TargetFailure("integrity", f"Unexpected symlink(s) in workspace {label}: {sorted(walk['symlinks'])[:5]}", operation=operation)
    actual_files = walk["files"]
    expected_keys = set(manifest_files.keys())
    actual_keys = set(actual_files.keys())
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)[:5]
        extra = sorted(actual_keys - expected_keys)[:5]
        raise TargetFailure(
            "integrity",
            f"Workspace {label} file set mismatch vs manifest (missing={missing}, extra={extra})",
            operation=operation,
            integrity_check="manifest_baseline",
        )
    for rel, exp in manifest_files.items():
        act = actual_files[rel]
        if act["sha256"] != exp["sha256"] or act["size_bytes"] != exp["size_bytes"]:
            raise TargetFailure(
                "integrity",
                f"Tampered file detected in workspace {label} vs manifest hash: {rel}",
                operation=operation,
                integrity_check="workspace_file_hash",
            )


def verify_workspace_manifest(
    manifest: Any,
    *,
    baseline_dir: Path | None = None,
    operation: str = "verify_workspace_manifest",
) -> dict[str, Any]:
    """Validate schema, closed keys, internal consistency, and ``wsman:`` seal of a manifest."""
    if not isinstance(manifest, dict) or not manifest:
        raise TargetFailure("malformed", "Manifest must be a non-empty JSON object", operation=operation)
    _reject_unknown_keys(manifest, _ALLOWED_MANIFEST_KEYS, context="workspace_manifest", operation=operation)
    missing = sorted(_ALLOWED_MANIFEST_KEYS - set(manifest.keys()))
    if missing:
        raise TargetFailure("malformed", f"Missing required manifest field(s): {missing}", operation=operation)
    if manifest["schema"] != WORKSPACE_MANIFEST_SCHEMA:
        raise TargetFailure(
            "malformed",
            f"Unsupported manifest schema {manifest['schema']!r}; expected {WORKSPACE_MANIFEST_SCHEMA!r}",
            operation=operation,
        )

    _require_id(manifest["workspace_id"], field_name="workspace_id", operation=operation)
    _require_id(manifest["task_id"], field_name="task_id", operation=operation)
    _require_id(manifest["root_id"], field_name="root_id", operation=operation)
    _require_digest_hex(manifest["root_path_sha256"], field_name="root_path_sha256", operation=operation)
    _require_id(manifest["actor"], field_name="actor", operation=operation)
    created_dt = _parse_iso_utc(manifest["created_at_utc"], field_name="created_at_utc", operation=operation)
    expires_dt = _parse_iso_utc(manifest["expires_at_utc"], field_name="expires_at_utc", operation=operation)
    if expires_dt < created_dt:
        raise TargetFailure("integrity", "Manifest expires_at_utc precedes created_at_utc", operation=operation)

    policy = _validate_policy_dict(manifest["policy"], operation=operation)
    ignored_dirs = _validate_ignored_dirs(manifest["ignored_dirs"], operation=operation)
    if ignored_dirs != policy["ignored_dirs"]:
        raise TargetFailure("integrity", "Manifest ignored_dirs diverges from policy.ignored_dirs", operation=operation)

    if not isinstance(manifest["ignored_dirs_seen"], list) or not all(isinstance(x, str) and x for x in manifest["ignored_dirs_seen"]):
        raise TargetFailure("malformed", "Manifest 'ignored_dirs_seen' must be a list of strings", operation=operation)
    if not isinstance(manifest["truncation_reasons"], list) or not all(isinstance(x, str) and x for x in manifest["truncation_reasons"]):
        raise TargetFailure("malformed", "Manifest 'truncation_reasons' must be a list of strings", operation=operation)

    files = manifest["files"]
    symlinks = manifest["symlinks"]
    if not isinstance(files, dict) or not isinstance(symlinks, dict):
        raise TargetFailure("malformed", "Manifest 'files' and 'symlinks' must be JSON objects", operation=operation)

    total_bytes = 0
    for rel, meta in files.items():
        _validate_rel_path(rel, field_name="files.key", operation=operation)
        if not isinstance(meta, dict):
            raise TargetFailure("malformed", f"Manifest file entry for {rel!r} must be an object", operation=operation)
        _reject_unknown_keys(meta, _ALLOWED_FILE_ENTRY_KEYS, context=f"files[{rel!r}]", operation=operation)
        if set(meta.keys()) != _ALLOWED_FILE_ENTRY_KEYS:
            raise TargetFailure("malformed", f"Incomplete file entry for {rel!r}", operation=operation)
        _require_digest_hex(meta["sha256"], field_name=f"files[{rel!r}].sha256", operation=operation)
        sz = _require_strict_nonneg_int(meta["size_bytes"], field_name=f"files[{rel!r}].size_bytes", operation=operation)
        _require_strict_nonneg_int(meta["mode"], field_name=f"files[{rel!r}].mode", operation=operation)
        if meta["kind"] != "file":
            raise TargetFailure("integrity", f"Invalid kind for file entry {rel!r}: {meta['kind']!r}", operation=operation)
        total_bytes += sz

    for rel, meta in symlinks.items():
        _validate_rel_path(rel, field_name="symlinks.key", operation=operation)
        if not isinstance(meta, dict):
            raise TargetFailure("malformed", f"Manifest symlink entry for {rel!r} must be an object", operation=operation)
        _reject_unknown_keys(meta, _ALLOWED_SYMLINK_ENTRY_KEYS, context=f"symlinks[{rel!r}]", operation=operation)
        if set(meta.keys()) != _ALLOWED_SYMLINK_ENTRY_KEYS:
            raise TargetFailure("malformed", f"Incomplete symlink entry for {rel!r}", operation=operation)
        if meta["kind"] not in ("symlink_file", "symlink_dir"):
            raise TargetFailure("integrity", f"Invalid kind for symlink entry {rel!r}", operation=operation)
        if not isinstance(meta["target"], str) or not meta["target"]:
            raise TargetFailure("malformed", f"Invalid target for symlink entry {rel!r}", operation=operation)
        exp_sha = sha256_hex(f"{meta['kind']}:{meta['target']}".encode("utf-8"))
        if _require_digest_hex(meta["sha256"], field_name=f"symlinks[{rel!r}].sha256", operation=operation) != exp_sha:
            raise TargetFailure("integrity", f"Symlink entry digest mismatch for {rel!r}", operation=operation)

    overlap = set(files.keys()) & set(symlinks.keys())
    if overlap:
        raise TargetFailure("integrity", f"Manifest path appears in both files and symlinks: {sorted(overlap)[:5]}", operation=operation)
    _detect_path_collisions(list(files.keys()) + list(symlinks.keys()), context="manifest", operation=operation)

    skipped_entries = manifest["skipped_entries"]
    if not isinstance(skipped_entries, list):
        raise TargetFailure("malformed", "Manifest 'skipped_entries' must be a list", operation=operation)
    for idx, sk in enumerate(skipped_entries):
        if not isinstance(sk, dict):
            raise TargetFailure("malformed", f"skipped_entries[{idx}] must be an object", operation=operation)
        _reject_unknown_keys(sk, _ALLOWED_SKIPPED_ENTRY_KEYS, context=f"skipped_entries[{idx}]", operation=operation)
        if not isinstance(sk.get("path"), str) or not sk["path"]:
            raise TargetFailure("malformed", f"skipped_entries[{idx}].path must be a non-empty string", operation=operation)
        if not isinstance(sk.get("reason"), str) or not sk["reason"]:
            raise TargetFailure("malformed", f"skipped_entries[{idx}].reason must be a non-empty string", operation=operation)
        if sk.get("state") != "unknown":
            raise TargetFailure("integrity", f"skipped_entries[{idx}].state must be 'unknown'", operation=operation)

    file_count = _require_strict_nonneg_int(manifest["file_count"], field_name="file_count", operation=operation)
    symlink_count = _require_strict_nonneg_int(manifest["symlink_count"], field_name="symlink_count", operation=operation)
    decl_total_bytes = _require_strict_nonneg_int(manifest["total_bytes"], field_name="total_bytes", operation=operation)
    skipped_count = _require_strict_nonneg_int(manifest["skipped_count"], field_name="skipped_count", operation=operation)
    omitted_count = _require_strict_nonneg_int(manifest["omitted_count"], field_name="omitted_count", operation=operation)
    empty_root = _require_strict_bool(manifest["empty_root"], field_name="empty_root", operation=operation)
    truncated = _require_strict_bool(manifest["truncated"], field_name="truncated", operation=operation)
    promote_allowed = _require_strict_bool(manifest["promote_allowed"], field_name="promote_allowed", operation=operation)
    sandbox_claim = _require_strict_bool(manifest["sandbox_claim"], field_name="sandbox_claim", operation=operation)
    data_only = _require_strict_bool(manifest["data_only"], field_name="data_only", operation=operation)
    executable = _require_strict_bool(manifest["executable"], field_name="executable", operation=operation)

    if sandbox_claim is not False or data_only is not True or executable is not False:
        raise TargetFailure("integrity", "Manifest honesty flags (sandbox_claim/data_only/executable) tampered", operation=operation)
    if file_count != len(files) or symlink_count != len(symlinks) or decl_total_bytes != total_bytes:
        raise TargetFailure(
            "integrity",
            "Re-sealed inconsistent manifest: counts/bytes do not match file entries",
            operation=operation,
            integrity_check="manifest_consistency",
        )
    if skipped_count < len(skipped_entries):
        raise TargetFailure("integrity", "Manifest skipped_count < len(skipped_entries)", operation=operation)
    if (file_count == 0 and symlink_count == 0 and skipped_count == 0 and omitted_count == 0) != empty_root:
        raise TargetFailure("integrity", "Re-sealed inconsistent manifest: empty_root flag mismatch", operation=operation)
    if promote_allowed != (not truncated) or policy["promote_allowed"] != promote_allowed:
        raise TargetFailure("integrity", "Re-sealed inconsistent manifest: promote_allowed vs truncated mismatch", operation=operation)

    expected_cov = _expected_coverage_dict(
        file_count=file_count,
        symlink_count=symlink_count,
        skipped_count=skipped_count,
        omitted_count=omitted_count,
        truncated=truncated,
    )
    cov = manifest["coverage"]
    if not isinstance(cov, dict):
        raise TargetFailure("malformed", "Manifest 'coverage' must be an object", operation=operation)
    _reject_unknown_keys(cov, _ALLOWED_COVERAGE_KEYS, context="coverage", operation=operation)
    if cov != expected_cov:
        raise TargetFailure(
            "integrity",
            "Re-sealed inconsistent manifest: coverage declaration does not match snapshot facts",
            operation=operation,
            integrity_check="manifest_coverage",
        )

    recomputed_tree = _compute_tree_sha256(files, symlinks)
    if _require_digest_hex(manifest["tree_sha256"], field_name="tree_sha256", operation=operation) != recomputed_tree:
        raise TargetFailure(
            "integrity",
            "Re-sealed inconsistent manifest: tree_sha256 does not match entry digests",
            operation=operation,
            integrity_check="manifest_tree_sha256",
        )

    declared_seal = manifest["manifest_seal"]
    if not isinstance(declared_seal, str) or not _MANIFEST_SEAL_RX.match(declared_seal):
        raise TargetFailure("malformed", "Manifest 'manifest_seal' must be 'wsman:<64 hex>'", operation=operation)
    expected_seal = compute_manifest_seal(manifest)
    if not hmac.compare_digest(declared_seal, expected_seal):
        raise TargetFailure(
            "integrity",
            "Forged manifest seal rejected (fail closed)",
            operation=operation,
            integrity_check="manifest_seal",
        )

    if baseline_dir is not None:
        _verify_dir_matches_manifest_files(baseline_dir, files, label="baseline", operation=operation)
    return manifest


def verify_workspace_receipt(
    receipt: Any,
    *,
    expected_root_id: str | None = None,
    expected_root_path_sha256: str | None = None,
    expected_task_id: str | None = None,
    expected_workspace_id: str | None = None,
    expected_manifest_seal: str | None = None,
    expected_policy: Mapping[str, Any] | None = None,
    expected_action: str | Sequence[str] | None = None,
    now_utc: str | None = None,
    consumed_receipt_seals: Sequence[str] = (),
    operation: str = "verify_workspace_receipt",
) -> dict[str, Any]:
    """Strictly verify a ``wsrec:`` workspace receipt including policy binding, expiry, identity, and replay."""
    if not isinstance(receipt, dict) or not receipt:
        raise TargetFailure("malformed", "Receipt must be a non-empty JSON object", operation=operation)
    _reject_unknown_keys(receipt, _ALLOWED_RECEIPT_KEYS, context="workspace_receipt", operation=operation)
    missing = sorted(_ALLOWED_RECEIPT_KEYS - set(receipt.keys()))
    if missing:
        raise TargetFailure("malformed", f"Missing required receipt field(s): {missing}", operation=operation)
    if receipt["schema"] != WORKSPACE_RECEIPT_SCHEMA:
        raise TargetFailure(
            "malformed",
            f"Unsupported receipt schema {receipt['schema']!r}; expected {WORKSPACE_RECEIPT_SCHEMA!r}",
            operation=operation,
        )
    _require_id(receipt["receipt_id"], field_name="receipt_id", operation=operation)
    action = receipt["action"]
    if not isinstance(action, str) or action not in _VALID_ACTIONS:
        raise TargetFailure("malformed", f"Invalid receipt action {action!r}", operation=operation)
    _require_id(receipt["workspace_id"], field_name="workspace_id", operation=operation)
    _require_id(receipt["task_id"], field_name="task_id", operation=operation)
    _require_id(receipt["root_id"], field_name="root_id", operation=operation)
    _require_digest_hex(receipt["root_path_sha256"], field_name="root_path_sha256", operation=operation)
    if not isinstance(receipt["manifest_seal"], str) or not _MANIFEST_SEAL_RX.match(receipt["manifest_seal"]):
        raise TargetFailure("malformed", "Receipt 'manifest_seal' must be 'wsman:<64 hex>'", operation=operation)
    _require_id(receipt["actor"], field_name="actor", operation=operation)
    issued_dt = _parse_iso_utc(receipt["issued_at_utc"], field_name="issued_at_utc", operation=operation)
    expires_dt = _parse_iso_utc(receipt["expires_at_utc"], field_name="expires_at_utc", operation=operation)
    if expires_dt < issued_dt:
        raise TargetFailure("integrity", "Receipt expires_at_utc precedes issued_at_utc", operation=operation)

    policy = _validate_policy_dict(receipt["policy"], operation=operation)
    _require_strict_bool(receipt["forced"], field_name="forced", operation=operation)
    _require_strict_bool(receipt["declared_files_verified"], field_name="declared_files_verified", operation=operation)
    _require_strict_bool(receipt["tree_verified_full"], field_name="tree_verified_full", operation=operation)
    _require_strict_bool(receipt["absence_claimable"], field_name="absence_claimable", operation=operation)
    if _require_strict_bool(receipt["sandbox_claim"], field_name="sandbox_claim", operation=operation) is not False:
        raise TargetFailure("integrity", "Receipt sandbox_claim must be false", operation=operation)
    if receipt["coverage_status"] not in _VALID_COVERAGE_STATUSES:
        raise TargetFailure("malformed", f"Invalid receipt coverage_status {receipt['coverage_status']!r}", operation=operation)
    if receipt["seal_kind"] != "unkeyed_sha256_tamper_evident":
        raise TargetFailure("integrity", "Receipt seal_kind tampered", operation=operation)

    for list_field in ("files", "deleted_files", "unpromoted_workspace_changes", "conflicted_paths"):
        vals = receipt[list_field]
        if not isinstance(vals, list) or not all(isinstance(v, str) and v for v in vals):
            raise TargetFailure("malformed", f"Receipt {list_field!r} must be a list of non-empty strings", operation=operation)

    declared_seal = receipt["receipt_seal"]
    if not isinstance(declared_seal, str) or not _RECEIPT_SEAL_RX.match(declared_seal):
        raise TargetFailure("malformed", "Receipt 'receipt_seal' must be 'wsrec:<64 hex>'", operation=operation)
    expected_seal = compute_workspace_receipt_seal(receipt)
    if not hmac.compare_digest(declared_seal, expected_seal):
        raise TargetFailure(
            "integrity",
            "Forged receipt seal or modified policy field rejected (fail closed)",
            operation=operation,
            integrity_check="receipt_seal",
        )

    now_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=operation) if now_utc is not None else datetime.now(timezone.utc)
    if now_dt > expires_dt:
        raise TargetFailure(
            "integrity",
            f"receipt_expired: receipt expired at {receipt['expires_at_utc']}",
            operation=operation,
            integrity_check="receipt_expiry",
        )

    if expected_action is not None:
        allowed_actions = {expected_action} if isinstance(expected_action, str) else set(expected_action)
        if action not in allowed_actions:
            raise TargetFailure(
                "integrity",
                f"wrong_receipt_action: got {action!r}, expected {sorted(allowed_actions)}",
                operation=operation,
            )
    if expected_root_id is not None and receipt["root_id"] != expected_root_id:
        raise TargetFailure(
            "integrity",
            f"wrong_root_receipt: root_id {receipt['root_id']!r} != {expected_root_id!r}",
            operation=operation,
        )
    if expected_root_path_sha256 is not None and not hmac.compare_digest(receipt["root_path_sha256"], expected_root_path_sha256):
        raise TargetFailure(
            "integrity",
            "wrong_root_receipt: root_path_sha256 mismatch",
            operation=operation,
        )
    if expected_task_id is not None and receipt["task_id"] != expected_task_id:
        raise TargetFailure(
            "integrity",
            f"wrong_task_receipt: task_id {receipt['task_id']!r} != {expected_task_id!r}",
            operation=operation,
        )
    if expected_workspace_id is not None and receipt["workspace_id"] != expected_workspace_id:
        raise TargetFailure(
            "integrity",
            f"wrong_workspace_receipt: workspace_id {receipt['workspace_id']!r} != {expected_workspace_id!r}",
            operation=operation,
        )
    if expected_manifest_seal is not None and not hmac.compare_digest(receipt["manifest_seal"], expected_manifest_seal):
        raise TargetFailure(
            "integrity",
            "manifest_seal_mismatch: receipt does not bind to this workspace manifest",
            operation=operation,
        )
    if expected_policy is not None and policy != dict(expected_policy):
        raise TargetFailure(
            "integrity",
            "policy_mismatch: receipt policy fields do not match workspace manifest policy",
            operation=operation,
        )
    if declared_seal in set(consumed_receipt_seals):
        raise TargetFailure(
            "conflict",
            f"receipt_replay_rejected: receipt {declared_seal[:18]}... already consumed",
            operation=operation,
            integrity_check="receipt_replay",
        )
    return receipt


def _issue_receipt(
    *,
    action: str,
    manifest: Mapping[str, Any],
    actor: str,
    issued_at_utc: str,
    files: Sequence[str],
    deleted_files: Sequence[str] = (),
    unpromoted_workspace_changes: Sequence[str] = (),
    expected_root_tree_sha256: str | None = None,
    after_tree_sha256: str | None = None,
    forced: bool = False,
    conflicted_paths: Sequence[str] = (),
    restore_scope: str | None = None,
    declared_files_verified: bool = True,
    tree_verified_full: bool = False,
    coverage_status: str | None = None,
    absence_claimable: bool | None = None,
) -> dict[str, Any]:
    cov = manifest["coverage"]
    eff_cov = coverage_status if coverage_status is not None else str(cov["status"])
    eff_abs = absence_claimable if absence_claimable is not None else bool(cov["absence_claimable"])
    body: dict[str, Any] = {
        "action": action,
        "workspace_id": manifest["workspace_id"],
        "task_id": manifest["task_id"],
        "root_id": manifest["root_id"],
        "root_path_sha256": manifest["root_path_sha256"],
        "manifest_seal": manifest["manifest_seal"],
        "actor": actor,
        "issued_at_utc": issued_at_utc,
        "expires_at_utc": manifest["expires_at_utc"],
        "policy": manifest["policy"],
        "files": sorted(set(files)),
        "deleted_files": sorted(set(deleted_files)),
        "unpromoted_workspace_changes": sorted(set(unpromoted_workspace_changes)),
        "expected_root_tree_sha256": expected_root_tree_sha256,
        "after_tree_sha256": after_tree_sha256,
        "forced": forced,
        "conflicted_paths": sorted(set(conflicted_paths)),
        "restore_scope": restore_scope,
        "declared_files_verified": declared_files_verified,
        "tree_verified_full": tree_verified_full,
        "coverage_status": eff_cov,
        "absence_claimable": eff_abs,
        "sandbox_claim": False,
        "seal_kind": "unkeyed_sha256_tamper_evident",
    }
    rid_digest = sha256_hex(_strict_json_canonical(body))
    receipt_body = {
        "schema": WORKSPACE_RECEIPT_SCHEMA,
        "receipt_id": f"ws-{action}-{rid_digest[:12]}",
        **body,
    }
    seal = compute_workspace_receipt_seal(receipt_body)
    return {**receipt_body, "receipt_seal": seal}


def _load_workspace_bundle(ws_dir: Path, *, operation: str, verify_baseline: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    if not ws_dir.is_dir():
        raise TargetFailure("access", f"Workspace directory not found: {ws_dir.name}", operation=operation)
    manifest_path = ws_dir / "snapshot_manifest.json"
    state_path = ws_dir / "state.json"
    if not manifest_path.is_file():
        raise TargetFailure("integrity", "Missing snapshot_manifest.json in workspace", operation=operation)
    if not state_path.is_file():
        raise TargetFailure("integrity", "Missing state.json in workspace", operation=operation)
    manifest = _strict_read_json(manifest_path, Budgets().max_bytes, operation=operation)
    state = _strict_read_json(state_path, Budgets().max_bytes, operation=operation)
    if not isinstance(state, dict):
        raise TargetFailure("malformed", "Workspace state.json must be a JSON object", operation=operation)
    _reject_unknown_keys(state, _ALLOWED_STATE_KEYS, context="workspace_state", operation=operation)
    if state.get("schema") != _WORKSPACE_STATE_SCHEMA:
        raise TargetFailure("malformed", f"Invalid workspace state schema: {state.get('schema')!r}", operation=operation)
    if state.get("status") not in _VALID_WORKSPACE_STATUSES:
        raise TargetFailure("malformed", f"Invalid workspace status: {state.get('status')!r}", operation=operation)
    if not isinstance(state.get("consumed_restore_receipts"), list):
        raise TargetFailure("malformed", "state.consumed_restore_receipts must be a list", operation=operation)
    if not isinstance(state.get("receipts"), list):
        raise TargetFailure("malformed", "state.receipts must be a list", operation=operation)

    baseline = (ws_dir / "baseline") if verify_baseline else None
    verify_workspace_manifest(manifest, baseline_dir=baseline, operation=operation)
    if state.get("manifest_seal") != manifest["manifest_seal"]:
        raise TargetFailure("integrity", "Workspace state.json manifest_seal mismatch", operation=operation)
    return manifest, state


def _copy_files_to_dir(dest_dir: Path, file_bytes: Mapping[str, bytes], manifest_files: Mapping[str, Mapping[str, Any]]) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for rel, raw in sorted(file_bytes.items()):
        mode = int(manifest_files[rel]["mode"])
        _atomic_write_bytes(dest_dir / rel, raw, mode=mode)


def _prune_empty_dirs(root_dir: Path, *, ignored_dirs: frozenset[str]) -> None:
    for cur_dir, _dirnames, _filenames in os.walk(root_dir, topdown=False, followlinks=False):
        cp = Path(cur_dir)
        if cp == root_dir:
            continue
        rel_parts = cp.relative_to(root_dir).parts
        if any(part in ignored_dirs for part in rel_parts):
            continue
        try:
            if not any(cp.iterdir()):
                cp.rmdir()
        except OSError:
            pass


def _diff_manifest_vs_work(
    manifest: Mapping[str, Any],
    work_walk: Mapping[str, Any],
) -> dict[str, Any]:
    base_files: Mapping[str, Mapping[str, Any]] = manifest["files"]
    base_syms: Mapping[str, Mapping[str, Any]] = manifest["symlinks"]
    work_files: Mapping[str, Mapping[str, Any]] = work_walk["files"]
    work_syms: Mapping[str, Mapping[str, Any]] = work_walk["symlinks"]

    base_keys = set(base_files.keys())
    work_keys = set(work_files.keys())
    added = sorted(work_keys - base_keys)
    deleted = sorted(base_keys - work_keys)
    modified = sorted(k for k in (base_keys & work_keys) if base_files[k]["sha256"] != work_files[k]["sha256"])
    unchanged = sorted(k for k in (base_keys & work_keys) if base_files[k]["sha256"] == work_files[k]["sha256"])

    sym_added = sorted(set(work_syms) - set(base_syms))
    sym_deleted = sorted(set(base_syms) - set(work_syms))
    sym_modified = sorted(k for k in (set(base_syms) & set(work_syms)) if base_syms[k]["sha256"] != work_syms[k]["sha256"])
    return {
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "unchanged": unchanged,
        "symlinks_added": sym_added,
        "symlinks_deleted": sym_deleted,
        "symlinks_modified": sym_modified,
    }


def _decode_utf8_text(raw: bytes) -> str | None:
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _build_unified_diff(
    *,
    baseline_dir: Path,
    work_bytes: Mapping[str, bytes],
    added: Sequence[str],
    modified: Sequence[str],
    deleted: Sequence[str],
) -> tuple[str, list[str], bool]:
    chunks: list[str] = []
    binary_files: list[str] = []
    for rel in sorted(set(added) | set(modified) | set(deleted)):
        if rel in added:
            after_raw = work_bytes[rel]
            after_txt = _decode_utf8_text(after_raw)
            if after_txt is None:
                binary_files.append(rel)
                continue
            chunks.append(f"diff --git a/{rel} b/{rel}\n")
            chunks.extend(
                difflib.unified_diff(
                    [],
                    after_txt.splitlines(keepends=True),
                    fromfile="/dev/null",
                    tofile=f"b/{rel}",
                )
            )
        elif rel in deleted:
            before_raw = (baseline_dir / rel).read_bytes()
            before_txt = _decode_utf8_text(before_raw)
            if before_txt is None:
                binary_files.append(rel)
                continue
            chunks.append(f"diff --git a/{rel} b/{rel}\n")
            chunks.extend(
                difflib.unified_diff(
                    before_txt.splitlines(keepends=True),
                    [],
                    fromfile=f"a/{rel}",
                    tofile="/dev/null",
                )
            )
        else:
            before_raw = (baseline_dir / rel).read_bytes()
            after_raw = work_bytes[rel]
            before_txt = _decode_utf8_text(before_raw)
            after_txt = _decode_utf8_text(after_raw)
            if before_txt is None or after_txt is None:
                binary_files.append(rel)
                continue
            chunks.append(f"diff --git a/{rel} b/{rel}\n")
            chunks.extend(
                difflib.unified_diff(
                    before_txt.splitlines(keepends=True),
                    after_txt.splitlines(keepends=True),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                )
            )
    diff_text = "".join(chunks)
    if diff_text and not diff_text.endswith("\n"):
        diff_text += "\n"
    return diff_text, sorted(binary_files), len(binary_files) == 0


def create_task_workspace(
    root_dir: str | Path,
    workspace_dir: str | Path,
    *,
    root_id: str,
    task_id: str,
    workspace_id: str | None = None,
    actor: str = "executor",
    budgets: WorkspaceBudgets | Mapping[str, Any] | None = None,
    ignored_dirs: Sequence[str] | frozenset[str] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Snapshot a declared root into an isolated external workspace directory and emit a sealed create receipt."""
    op = "create_task_workspace"
    real_root = _require_existing_dir(root_dir, field_name="root_dir", operation=op)
    real_ws = _require_workspace_path(workspace_dir, operation=op)
    _check_workspace_disjoint(real_root, real_ws, operation=op)

    rid = _require_id(root_id, field_name="root_id", operation=op)
    tid = _require_id(task_id, field_name="task_id", operation=op)
    act_flags: list[dict[str, str]] = []
    act = _require_id(_sanitize_label(actor, fallback="executor", flags=act_flags, ref="actor"), field_name="actor", operation=op)
    b = _parse_budgets(budgets, operation=op)
    ign = _validate_ignored_dirs(ignored_dirs, operation=op)

    if real_ws.exists() and any(real_ws.iterdir()):
        raise TargetFailure("conflict", "Workspace directory already exists and is non-empty", operation=op)

    created_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=op) if now_utc is not None else datetime.now(timezone.utc)
    expires_dt = created_dt + timedelta(seconds=b.max_age_seconds)
    created_iso = _format_iso_utc(created_dt)
    expires_iso = _format_iso_utc(expires_dt)

    walk = _walk_directory(
        real_root,
        ignored_dirs=frozenset(ign),
        budgets=b,
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=True,
        read_contents=True,
        operation=op,
    )

    files = walk["files"]
    symlinks = walk["symlinks"]
    skipped_entries = walk["skipped_entries"]
    skipped_count = int(walk["skipped_count"])
    omitted_count = int(walk["omitted_count"])
    truncated = bool(walk["truncated"])
    promote_allowed = not truncated
    empty_root = len(files) == 0 and len(symlinks) == 0 and skipped_count == 0 and omitted_count == 0
    coverage = _expected_coverage_dict(
        file_count=len(files),
        symlink_count=len(symlinks),
        skipped_count=skipped_count,
        omitted_count=omitted_count,
        truncated=truncated,
    )
    root_path_sha = _norm_root_identity(real_root)
    ws_id = _require_id(
        workspace_id if workspace_id is not None else f"ws-{tid}-{walk['tree_sha256'][:8]}",
        field_name="workspace_id",
        operation=op,
    )

    policy: dict[str, Any] = {
        **b.to_dict(),
        "ignored_dirs": ign,
        "follow_symlinks": False,
        "allow_hardlinks": False,
        "promote_allowed": promote_allowed,
    }
    manifest_body: dict[str, Any] = {
        "schema": WORKSPACE_MANIFEST_SCHEMA,
        "workspace_id": ws_id,
        "task_id": tid,
        "root_id": rid,
        "root_path_sha256": root_path_sha,
        "actor": act,
        "created_at_utc": created_iso,
        "expires_at_utc": expires_iso,
        "policy": policy,
        "ignored_dirs": ign,
        "ignored_dirs_seen": walk["ignored_dirs_seen"],
        "files": files,
        "symlinks": symlinks,
        "skipped_entries": skipped_entries,
        "skipped_count": skipped_count,
        "file_count": len(files),
        "symlink_count": len(symlinks),
        "total_bytes": int(walk["total_bytes"]),
        "empty_root": empty_root,
        "truncated": truncated,
        "truncation_reasons": walk["truncation_reasons"],
        "omitted_count": omitted_count,
        "promote_allowed": promote_allowed,
        "coverage": coverage,
        "tree_sha256": walk["tree_sha256"],
        "sandbox_claim": False,
        "data_only": True,
        "executable": False,
    }
    manifest = {**manifest_body, "manifest_seal": compute_manifest_seal(manifest_body)}

    real_ws.mkdir(parents=True, exist_ok=True)
    _copy_files_to_dir(real_ws / "baseline", walk["file_bytes"], files)
    _copy_files_to_dir(real_ws / "work", walk["file_bytes"], files)

    create_receipt = _issue_receipt(
        action="create",
        manifest=manifest,
        actor=act,
        issued_at_utc=created_iso,
        files=sorted(files.keys()),
        expected_root_tree_sha256=walk["tree_sha256"],
        after_tree_sha256=walk["tree_sha256"],
        declared_files_verified=True,
        tree_verified_full=(coverage["status"] == "complete"),
    )
    state: dict[str, Any] = {
        "schema": _WORKSPACE_STATE_SCHEMA,
        "workspace_id": ws_id,
        "task_id": tid,
        "root_id": rid,
        "status": "active",
        "manifest_seal": manifest["manifest_seal"],
        "last_expected_root_tree_sha256": walk["tree_sha256"],
        "consumed_restore_receipts": [],
        "receipts": [
            {
                "action": "create",
                "receipt_id": create_receipt["receipt_id"],
                "receipt_seal": create_receipt["receipt_seal"],
                "issued_at_utc": created_iso,
            }
        ],
    }
    _atomic_write_json(real_ws / "snapshot_manifest.json", manifest)
    _atomic_write_json(real_ws / "create_receipt.json", create_receipt)
    _atomic_write_json(real_ws / "state.json", state)
    return {
        "workspace_id": ws_id,
        "task_id": tid,
        "root_id": rid,
        "workspace_dir": str(real_ws),
        "manifest": manifest,
        "receipt": create_receipt,
        "coverage": coverage,
        "empty_root": empty_root,
        "truncated": truncated,
        "promote_allowed": promote_allowed,
        "sandbox_claim": False,
    }


def diff_task_workspace(
    workspace_dir: str | Path,
    *,
    expected_work_hashes: Mapping[str, str] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Compute an evidence-packet-compatible git unified diff between verified baseline and ``work/``."""
    op = "diff_task_workspace"
    real_ws = _require_workspace_path(workspace_dir, operation=op)
    manifest, state = _load_workspace_bundle(real_ws, operation=op, verify_baseline=True)
    if state["status"] != "active":
        raise TargetFailure("conflict", "Cannot diff a discarded workspace", operation=op)

    now_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=op) if now_utc is not None else datetime.now(timezone.utc)
    if now_dt > _parse_iso_utc(manifest["expires_at_utc"], field_name="expires_at_utc", operation=op):
        raise TargetFailure("integrity", "workspace_expired: snapshot max_age_seconds exceeded", operation=op)

    work_dir = real_ws / "work"
    if not work_dir.is_dir():
        raise TargetFailure("integrity", "Missing workspace work/ directory", operation=op)

    work_walk = _walk_directory(
        Path(os.path.realpath(str(work_dir))),
        ignored_dirs=frozenset(manifest["ignored_dirs"]),
        budgets=WorkspaceBudgets(**{k: manifest["policy"][k] for k in ("max_files", "max_bytes", "max_file_bytes", "max_age_seconds")}),
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=True,
        operation=op,
    )

    if expected_work_hashes is not None:
        if not isinstance(expected_work_hashes, Mapping):
            raise TargetFailure("malformed", "expected_work_hashes must be a mapping", operation=op)
        for rel, exp_sha in expected_work_hashes.items():
            norm_rel = _validate_rel_path(rel, field_name="expected_work_hashes.key", operation=op)
            exp_hex = _require_digest_hex(exp_sha, field_name=f"expected_work_hashes[{rel!r}]", operation=op)
            act = work_walk["files"].get(norm_rel)
            if act is None or not hmac.compare_digest(act["sha256"], exp_hex):
                raise TargetFailure(
                    "integrity",
                    f"tampered_workspace_file: hash mismatch for {norm_rel!r}",
                    operation=op,
                    integrity_check="workspace_file_hash",
                )

    cls = _diff_manifest_vs_work(manifest, work_walk)
    diff_text, binary_files, diff_complete = _build_unified_diff(
        baseline_dir=real_ws / "baseline",
        work_bytes=work_walk["file_bytes"],
        added=cls["added"],
        modified=cls["modified"],
        deleted=cls["deleted"],
    )
    diff_sha = sha256_hex(diff_text.encode("utf-8"))

    # Evidence-packet compatible file list (matches gov_core.change_packet files[]).
    packet_files: list[dict[str, Any]] = []
    for rel in cls["added"]:
        packet_files.append({
            "path": rel,
            "change": "added",
            "sha256": work_walk["files"][rel]["sha256"],
            "before_sha256": None,
        })
    for rel in cls["modified"]:
        packet_files.append({
            "path": rel,
            "change": "modified",
            "sha256": work_walk["files"][rel]["sha256"],
            "before_sha256": manifest["files"][rel]["sha256"],
        })
    for rel in cls["deleted"]:
        packet_files.append({
            "path": rel,
            "change": "deleted",
            "sha256": None,
            "before_sha256": manifest["files"][rel]["sha256"],
        })
    packet_files.sort(key=lambda item: item["path"])

    return {
        "schema": WORKSPACE_DIFF_SCHEMA,
        "workspace_id": manifest["workspace_id"],
        "task_id": manifest["task_id"],
        "root_id": manifest["root_id"],
        "manifest_seal": manifest["manifest_seal"],
        "diff_scope": "git_unified_only",
        "diff_complete": diff_complete,
        "binary_files": binary_files,
        "binary_diff_out_of_scope": bool(binary_files),
        "diff_text": diff_text,
        "diff_sha256": diff_sha,
        "files": packet_files,
        **cls,
        "coverage": manifest["coverage"],
        "sandbox_claim": False,
    }


def _validate_file_list_strict(raw: Any, *, field_name: str, operation: str) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a list of relative file paths", operation=operation)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        rel = _validate_rel_path(item, field_name=field_name, operation=operation)
        if rel in seen:
            raise TargetFailure("conflict", f"Duplicate entry in {field_name!r}: {rel!r}", operation=operation)
        seen.add(rel)
        out.append(rel)
    return out


def promote_task_workspace(
    workspace_dir: str | Path,
    root_dir: str | Path,
    *,
    owned_files: Sequence[str] | None,
    delete_files: Sequence[str] = (),
    actor: str = "executor",
    receipt: Mapping[str, Any] | None = None,
    strict_owned_only: bool = False,
    expected_work_hashes: Mapping[str, str] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Sync only explicitly owned workspace changes back to the declared root and emit a sealed promote receipt."""
    op = "promote_task_workspace"
    strict_owned = _require_strict_bool(strict_owned_only, field_name="strict_owned_only", operation=op)
    real_ws = _require_workspace_path(workspace_dir, operation=op)
    real_root = _require_existing_dir(root_dir, field_name="root_dir", operation=op)
    _check_workspace_disjoint(real_root, real_ws, operation=op)

    manifest, state = _load_workspace_bundle(real_ws, operation=op, verify_baseline=True)
    if state["status"] != "active":
        raise TargetFailure("conflict", "Cannot promote from a discarded workspace", operation=op)

    root_path_sha = _norm_root_identity(real_root)
    if not hmac.compare_digest(root_path_sha, manifest["root_path_sha256"]):
        raise TargetFailure("integrity", "wrong_root_promote: root_dir does not match workspace manifest", operation=op)

    rec_obj = receipt if receipt is not None else _strict_read_json(real_ws / "create_receipt.json", Budgets().max_bytes, operation=op)
    verify_workspace_receipt(
        rec_obj,
        expected_root_id=manifest["root_id"],
        expected_root_path_sha256=root_path_sha,
        expected_task_id=manifest["task_id"],
        expected_workspace_id=manifest["workspace_id"],
        expected_manifest_seal=manifest["manifest_seal"],
        expected_policy=manifest["policy"],
        expected_action=("create", "promote"),
        now_utc=now_utc,
        operation=op,
    )

    if manifest["truncated"] or not manifest["promote_allowed"]:
        raise TargetFailure(
            "conflict",
            f"promote_blocked_partial_snapshot: reasons={manifest['truncation_reasons']}",
            operation=op,
        )

    if owned_files is None:
        raise TargetFailure("malformed", "Field 'owned_files' is required and must be a list", operation=op)
    owned = _validate_file_list_strict(owned_files, field_name="owned_files", operation=op)
    deletes = _validate_file_list_strict(delete_files, field_name="delete_files", operation=op)
    if not owned and not deletes:
        raise TargetFailure("malformed", "Promote requires at least one entry in owned_files or delete_files", operation=op)
    overlap = set(owned) & set(deletes)
    if overlap:
        raise TargetFailure("conflict", f"Paths appear in both owned_files and delete_files: {sorted(overlap)}", operation=op)
    _detect_path_collisions(owned + deletes, context="promote_file_list", operation=op)

    diff = diff_task_workspace(real_ws, expected_work_hashes=expected_work_hashes, now_utc=now_utc)
    changed_work = set(diff["added"]) | set(diff["modified"])
    deleted_work = set(diff["deleted"])

    # Any workspace deletion MUST be explicitly declared in delete_files (never silently ignored or promoted).
    undeclared_deletes = sorted(deleted_work - set(deletes))
    if undeclared_deletes:
        raise TargetFailure(
            "conflict",
            f"undeclared_workspace_deletion: deleted in workspace but not declared in delete_files: {undeclared_deletes}",
            operation=op,
        )
    bad_deletes = sorted(set(deletes) - deleted_work)
    if bad_deletes:
        raise TargetFailure(
            "conflict",
            f"delete_file_not_deleted_in_workspace: {bad_deletes}",
            operation=op,
        )
    bad_owned = sorted(set(owned) - changed_work)
    if bad_owned:
        raise TargetFailure(
            "conflict",
            f"undeclared_or_unchanged_promote_file: {bad_owned}",
            operation=op,
        )
    unpromoted = sorted(changed_work - set(owned))
    if strict_owned and unpromoted:
        raise TargetFailure(
            "conflict",
            f"unowned_workspace_modifications: {unpromoted}",
            operation=op,
        )

    # Walk live root to detect symlink/hardlink hazards, case/unicode collisions, and external drift.
    b = WorkspaceBudgets(**{k: manifest["policy"][k] for k in ("max_files", "max_bytes", "max_file_bytes", "max_age_seconds")})
    root_walk = _walk_directory(
        real_root,
        ignored_dirs=frozenset(manifest["ignored_dirs"]),
        budgets=b,
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=False,
        operation=op,
    )
    _detect_path_collisions(list(root_walk["files"].keys()) + list(root_walk["symlinks"].keys()) + owned + deletes, context="promote_root", operation=op)

    for rel in owned + deletes:
        if rel in root_walk["symlinks"]:
            raise TargetFailure("access", f"Promote target is a symlink in root: {rel!r}", operation=op)
        live = root_walk["files"].get(rel)
        base = manifest["files"].get(rel)
        if base is not None:
            if live is None or live["sha256"] != base["sha256"]:
                raise TargetFailure("conflict", f"root_conflict_on_promote: {rel!r} modified externally since snapshot", operation=op)
        else:
            if live is not None:
                raise TargetFailure("conflict", f"root_conflict_on_promote: added file {rel!r} already exists in root", operation=op)

    # Perform isolated atomic sync for owned_files and delete_files ONLY.
    work_dir = real_ws / "work"
    synced_hashes: dict[str, str] = {}
    for rel in owned:
        src = work_dir / rel
        if _is_link_mode(src):
            raise TargetFailure("access", f"Refusing to promote symlink from work/: {rel!r}", operation=op)
        raw = src.read_bytes()
        mode = int(stat.S_IMODE(os.lstat(src).st_mode))
        dst = real_root / rel
        _atomic_write_bytes(dst, raw, mode=mode)
        synced_hashes[rel] = sha256_hex(raw)
        if sha256_hex(dst.read_bytes()) != synced_hashes[rel]:
            raise TargetFailure("integrity", f"Post-promote re-hash failed for {rel!r}", operation=op)

    for rel in deletes:
        dst = real_root / rel
        if dst.exists():
            dst.unlink()
    if deletes:
        _prune_empty_dirs(real_root, ignored_dirs=frozenset(manifest["ignored_dirs"]))

    after_walk = _walk_directory(
        real_root,
        ignored_dirs=frozenset(manifest["ignored_dirs"]),
        budgets=b,
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=False,
        operation=op,
    )
    issued_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=op) if now_utc is not None else datetime.now(timezone.utc)
    issued_iso = _format_iso_utc(issued_dt)
    act_flags: list[dict[str, str]] = []
    act = _require_id(_sanitize_label(actor, fallback="executor", flags=act_flags, ref="actor"), field_name="actor", operation=op)

    promote_receipt = _issue_receipt(
        action="promote",
        manifest=manifest,
        actor=act,
        issued_at_utc=issued_iso,
        files=owned,
        deleted_files=deletes,
        unpromoted_workspace_changes=unpromoted,
        expected_root_tree_sha256=manifest["tree_sha256"],
        after_tree_sha256=after_walk["tree_sha256"],
        declared_files_verified=True,
        tree_verified_full=(manifest["coverage"]["status"] == "complete"),
    )
    state["last_expected_root_tree_sha256"] = after_walk["tree_sha256"]
    state["receipts"].append({
        "action": "promote",
        "receipt_id": promote_receipt["receipt_id"],
        "receipt_seal": promote_receipt["receipt_seal"],
        "issued_at_utc": issued_iso,
    })
    _atomic_write_json(real_ws / f"{promote_receipt['receipt_id']}.json", promote_receipt)
    _atomic_write_json(real_ws / "state.json", state)
    return {
        "workspace_id": manifest["workspace_id"],
        "task_id": manifest["task_id"],
        "root_id": manifest["root_id"],
        "promoted_files": sorted(owned),
        "deleted_files": sorted(deletes),
        "unpromoted_workspace_changes": unpromoted,
        "after_tree_sha256": after_walk["tree_sha256"],
        "receipt": promote_receipt,
        "sandbox_claim": False,
    }


def _compute_root_conflicts(
    expected_files: Mapping[str, Mapping[str, Any]],
    expected_syms: Mapping[str, Mapping[str, Any]],
    live_walk: Mapping[str, Any],
    *,
    is_partial: bool,
) -> list[str]:
    conflicts: list[str] = []
    live_files = live_walk["files"]
    live_syms = live_walk["symlinks"]
    for rel, exp in sorted(expected_files.items()):
        act = live_files.get(rel)
        if act is None or act["sha256"] != exp["sha256"]:
            conflicts.append(rel)
    if not is_partial:
        for rel in sorted(set(live_files.keys()) - set(expected_files.keys())):
            conflicts.append(rel)
    for rel, exp in sorted(expected_syms.items()):
        act = live_syms.get(rel)
        if act is None or act["sha256"] != exp["sha256"]:
            conflicts.append(rel)
    if not is_partial:
        for rel in sorted(set(live_syms.keys()) - set(expected_syms.keys())):
            conflicts.append(rel)
    return sorted(set(conflicts))


def restore_task_workspace(
    workspace_dir: str | Path,
    root_dir: str | Path,
    *,
    receipt: Mapping[str, Any],
    actor: str = "executor",
    force: bool = False,
    now_utc: str | None = None,
    consumed_receipt_seals: Sequence[str] = (),
) -> dict[str, Any]:
    """Restore the declared root to its verified snapshot state, bound to a single-use valid receipt."""
    op = "restore_task_workspace"
    strict_force = _require_strict_bool(force, field_name="force", operation=op)
    real_ws = _require_workspace_path(workspace_dir, operation=op)
    real_root = _require_existing_dir(root_dir, field_name="root_dir", operation=op)
    _check_workspace_disjoint(real_root, real_ws, operation=op)

    manifest, state = _load_workspace_bundle(real_ws, operation=op, verify_baseline=True)
    if state["status"] != "active":
        raise TargetFailure("conflict", "Cannot restore from a discarded workspace", operation=op)

    root_path_sha = _norm_root_identity(real_root)
    all_consumed = list(state["consumed_restore_receipts"]) + list(consumed_receipt_seals)
    verified_receipt = verify_workspace_receipt(
        receipt,
        expected_root_id=manifest["root_id"],
        expected_root_path_sha256=root_path_sha,
        expected_task_id=manifest["task_id"],
        expected_workspace_id=manifest["workspace_id"],
        expected_manifest_seal=manifest["manifest_seal"],
        expected_policy=manifest["policy"],
        expected_action=("create", "promote"),
        now_utc=now_utc,
        consumed_receipt_seals=all_consumed,
        operation=op,
    )

    ign = frozenset(manifest["ignored_dirs"])
    b = WorkspaceBudgets(**{k: manifest["policy"][k] for k in ("max_files", "max_bytes", "max_file_bytes", "max_age_seconds")})
    live_walk = _walk_directory(
        real_root,
        ignored_dirs=ign,
        budgets=b,
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=False,
        operation=op,
    )
    # Detect case/unicode collisions across live root and manifest paths before touching anything.
    _detect_path_collisions(
        list(live_walk["files"].keys()) + list(live_walk["symlinks"].keys()) + list(manifest["files"].keys()) + list(manifest["symlinks"].keys()),
        context="restore_root",
        operation=op,
    )

    expected_tree_sha = (
        str(verified_receipt["after_tree_sha256"])
        if verified_receipt["action"] == "promote" and verified_receipt.get("after_tree_sha256")
        else str(manifest["tree_sha256"])
    )
    conflicts: list[str] = []
    if live_walk["tree_sha256"] != expected_tree_sha:
        # Surface exact changed paths when we know the baseline state (create receipt).
        if verified_receipt["action"] == "create":
            conflicts = _compute_root_conflicts(
                manifest["files"],
                manifest["symlinks"],
                live_walk,
                is_partial=bool(manifest["truncated"]),
            )
        if not conflicts:
            conflicts = [f"tree_sha256:{live_walk['tree_sha256'][:12]}!={expected_tree_sha[:12]}"]
        if not strict_force:
            raise TargetFailure(
                "conflict",
                f"root_changed_since_snapshot: {conflicts[:10]}; pass force=True to overwrite",
                operation=op,
            )

    baseline_dir = real_ws / "baseline"
    manifest_files: Mapping[str, Mapping[str, Any]] = manifest["files"]
    for rel, meta in sorted(manifest_files.items()):
        dst = real_root / rel
        if _is_link_mode(dst):
            raise TargetFailure("access", f"Refusing to overwrite symlink during restore: {rel!r}", operation=op)
        raw = (baseline_dir / rel).read_bytes()
        if sha256_hex(raw) != meta["sha256"]:
            raise TargetFailure("integrity", f"Tampered baseline file detected during restore: {rel!r}", operation=op)
        _atomic_write_bytes(dst, raw, mode=int(meta["mode"]))

    removed_extra: list[str] = []
    if not manifest["truncated"]:
        for rel in sorted(set(live_walk["files"].keys()) - set(manifest_files.keys())):
            extra = real_root / rel
            if extra.exists() and not _is_link_mode(extra):
                extra.unlink()
                removed_extra.append(rel)
        _prune_empty_dirs(real_root, ignored_dirs=ign)

    after_walk = _walk_directory(
        real_root,
        ignored_dirs=ign,
        budgets=b,
        reject_symlink_escape=True,
        reject_hardlinks=True,
        enforce_budgets=False,
        read_contents=False,
        operation=op,
    )

    if manifest["truncated"]:
        for rel, meta in manifest_files.items():
            act = after_walk["files"].get(rel)
            if act is None or act["sha256"] != meta["sha256"]:
                raise TargetFailure("integrity", f"Partial restore re-hash failed for declared file {rel!r}", operation=op)
        restore_scope = "declared_partial_only"
        tree_verified_full = False
        cov_status = "partial" if manifest_files else "unknown"
        absence_claimable = False
    else:
        if after_walk["tree_sha256"] != manifest["tree_sha256"]:
            raise TargetFailure(
                "integrity",
                "Restore verification failed: restored tree_sha256 does not match original manifest",
                operation=op,
                integrity_check="restore_rehash",
            )
        restore_scope = "full_declared_root"
        tree_verified_full = manifest["coverage"]["status"] == "complete"
        cov_status = str(manifest["coverage"]["status"])
        absence_claimable = bool(manifest["coverage"]["absence_claimable"])

    issued_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=op) if now_utc is not None else datetime.now(timezone.utc)
    issued_iso = _format_iso_utc(issued_dt)
    act_flags: list[dict[str, str]] = []
    act = _require_id(_sanitize_label(actor, fallback="executor", flags=act_flags, ref="actor"), field_name="actor", operation=op)

    restore_receipt = _issue_receipt(
        action="restore",
        manifest=manifest,
        actor=act,
        issued_at_utc=issued_iso,
        files=sorted(manifest_files.keys()),
        deleted_files=removed_extra,
        expected_root_tree_sha256=expected_tree_sha,
        after_tree_sha256=after_walk["tree_sha256"],
        forced=bool(conflicts and strict_force),
        conflicted_paths=conflicts,
        restore_scope=restore_scope,
        declared_files_verified=True,
        tree_verified_full=tree_verified_full,
        coverage_status=cov_status,
        absence_claimable=absence_claimable,
    )
    state["consumed_restore_receipts"].append(verified_receipt["receipt_seal"])
    state["last_expected_root_tree_sha256"] = after_walk["tree_sha256"]
    state["receipts"].append({
        "action": "restore",
        "receipt_id": restore_receipt["receipt_id"],
        "receipt_seal": restore_receipt["receipt_seal"],
        "issued_at_utc": issued_iso,
    })
    _atomic_write_json(real_ws / f"{restore_receipt['receipt_id']}.json", restore_receipt)
    _atomic_write_json(real_ws / "state.json", state)
    return {
        "workspace_id": manifest["workspace_id"],
        "task_id": manifest["task_id"],
        "root_id": manifest["root_id"],
        "restore_scope": restore_scope,
        "declared_files_verified": True,
        "tree_verified_full": tree_verified_full,
        "original_tree_sha256": manifest["tree_sha256"],
        "restored_tree_sha256": after_walk["tree_sha256"],
        "removed_extra_files": removed_extra,
        "forced": bool(conflicts and strict_force),
        "conflicted_paths": conflicts,
        "coverage_status": cov_status,
        "absence_claimable": absence_claimable,
        "receipt": restore_receipt,
        "sandbox_claim": False,
    }


def discard_task_workspace(
    workspace_dir: str | Path,
    *,
    actor: str = "executor",
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Remove isolated ``work/`` and ``baseline/`` copies without touching the root and emit a discard receipt."""
    op = "discard_task_workspace"
    real_ws = _require_workspace_path(workspace_dir, operation=op)
    manifest, state = _load_workspace_bundle(real_ws, operation=op, verify_baseline=False)
    if state["status"] == "discarded":
        raise TargetFailure("conflict", "Workspace is already discarded", operation=op)

    for sub in ("work", "baseline"):
        p = real_ws / sub
        if p.exists():
            shutil.rmtree(p)

    issued_dt = _parse_iso_utc(now_utc, field_name="now_utc", operation=op) if now_utc is not None else datetime.now(timezone.utc)
    issued_iso = _format_iso_utc(issued_dt)
    act_flags: list[dict[str, str]] = []
    act = _require_id(_sanitize_label(actor, fallback="executor", flags=act_flags, ref="actor"), field_name="actor", operation=op)

    discard_receipt = _issue_receipt(
        action="discard",
        manifest=manifest,
        actor=act,
        issued_at_utc=issued_iso,
        files=[],
        expected_root_tree_sha256=state.get("last_expected_root_tree_sha256"),
        after_tree_sha256=None,
        declared_files_verified=False,
        tree_verified_full=False,
    )
    state["status"] = "discarded"
    state["receipts"].append({
        "action": "discard",
        "receipt_id": discard_receipt["receipt_id"],
        "receipt_seal": discard_receipt["receipt_seal"],
        "issued_at_utc": issued_iso,
    })
    _atomic_write_json(real_ws / "discard_receipt.json", discard_receipt)
    _atomic_write_json(real_ws / "state.json", state)
    return {
        "workspace_id": manifest["workspace_id"],
        "task_id": manifest["task_id"],
        "root_id": manifest["root_id"],
        "status": "discarded",
        "receipt": discard_receipt,
        "sandbox_claim": False,
    }


def _apply_declarative_mutations(work_dir: Path, mutations: Any, *, operation: str) -> list[str]:
    if mutations is None:
        return []
    if not isinstance(mutations, list) or len(mutations) > _MAX_MUTATIONS:
        raise TargetFailure("malformed", "Field 'mutations' must be a bounded list", operation=operation)
    touched: list[str] = []
    for idx, item in enumerate(mutations):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"mutations[{idx}] must be an object", operation=operation)
        _reject_unknown_keys(item, _ALLOWED_MUTATION_KEYS, context=f"mutations[{idx}]", operation=operation)
        m_op = item.get("op")
        if m_op not in _VALID_MUTATION_OPS:
            raise TargetFailure("malformed", f"Invalid mutations[{idx}].op: {m_op!r}", operation=operation)
        rel = _validate_rel_path(item.get("path"), field_name=f"mutations[{idx}].path", operation=operation)
        target = work_dir / rel
        if m_op == "write":
            content = item.get("content")
            if not isinstance(content, str):
                raise TargetFailure("malformed", f"mutations[{idx}].content must be a string", operation=operation)
            _atomic_write_bytes(target, content.encode("utf-8"))
        else:
            if target.exists() and not _is_link_mode(target):
                target.unlink()
        touched.append(rel)
    return sorted(set(touched))


def evaluate_task_workspace_manifest(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<task_workspace>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run a declarative task workspace lifecycle inside an ephemeral copy and emit a ``gov_core.envelope/1``."""
    del budgets  # reserved for signature parity with other gov_core evaluators
    op = "evaluate_task_workspace_manifest"
    if not isinstance(spec, dict) or not spec:
        raise TargetFailure("malformed", "Task workspace manifest must be a non-empty JSON object", operation=op)
    _reject_unknown_keys(spec, _ALLOWED_PIPELINE_MANIFEST_KEYS, context="task_workspace_manifest", operation=op)

    ws_id = _require_id(spec.get("workspace_id"), field_name="workspace_id", operation=op)
    task_id = _require_id(spec.get("task_id"), field_name="task_id", operation=op)
    root_id = _require_id(spec.get("root_id"), field_name="root_id", operation=op)
    flags: list[dict[str, str]] = []
    label = _sanitize_label(spec.get("label") or ws_id, fallback=ws_id, flags=flags, ref="label")
    actor = _require_id(_sanitize_label(spec.get("actor") or "executor", fallback="executor", flags=flags, ref="actor"), field_name="actor", operation=op)
    ephemeral_copy = _require_strict_bool(spec.get("ephemeral_copy", True), field_name="ephemeral_copy", operation=op)
    strict_owned_only = _require_strict_bool(spec.get("strict_owned_only", False), field_name="strict_owned_only", operation=op)
    run_restore = _require_strict_bool(spec.get("run_restore", True), field_name="run_restore", operation=op)
    run_discard = _require_strict_bool(spec.get("run_discard", True), field_name="run_discard", operation=op)
    ws_budgets = _parse_budgets(spec.get("budgets"), operation=op)
    ign = _validate_ignored_dirs(spec.get("ignored_dirs"), operation=op)
    now_utc = spec.get("now_utc")
    if now_utc is not None:
        _parse_iso_utc(now_utc, field_name="now_utc", operation=op)

    raw_root_ref = spec.get("root_dir")
    if not isinstance(raw_root_ref, str) or not raw_root_ref.strip():
        raise TargetFailure("malformed", "Field 'root_dir' must be a non-empty string", operation=op)
    cand = Path(raw_root_ref)
    if base_dir is not None and not cand.is_absolute():
        _validate_rel_path(raw_root_ref, field_name="root_dir", operation=op)
        src_root = _require_existing_dir(base_dir / cand, field_name="root_dir", operation=op)
    else:
        src_root = _require_existing_dir(cand, field_name="root_dir", operation=op)

    with tempfile.TemporaryDirectory(prefix="task_ws_") as tmp:
        tmp_path = Path(tmp)
        if ephemeral_copy:
            live_root = tmp_path / "root"
            shutil.copytree(src_root, live_root, symlinks=True)
        else:
            live_root = src_root
        ws_dir = tmp_path / "workspace"

        created = create_task_workspace(
            live_root,
            ws_dir,
            root_id=root_id,
            task_id=task_id,
            workspace_id=ws_id,
            actor=actor,
            budgets=ws_budgets,
            ignored_dirs=ign,
            now_utc=now_utc,
        )
        manifest = created["manifest"]
        receipts: list[dict[str, Any]] = [created["receipt"]]
        _apply_declarative_mutations(ws_dir / "work", spec.get("mutations"), operation=op)
        diff = diff_task_workspace(ws_dir, now_utc=now_utc)

        promote_res: dict[str, Any] | None = None
        active_receipt = created["receipt"]
        owned_raw = spec.get("owned_files")
        delete_raw = spec.get("delete_files") or []
        if (owned_raw is not None and len(owned_raw) > 0) or len(delete_raw) > 0:
            promote_res = promote_task_workspace(
                ws_dir,
                live_root,
                owned_files=owned_raw if owned_raw is not None else [],
                delete_files=delete_raw,
                actor=actor,
                receipt=created["receipt"],
                strict_owned_only=strict_owned_only,
                now_utc=now_utc,
            )
            receipts.append(promote_res["receipt"])
            active_receipt = promote_res["receipt"]

        restore_res: dict[str, Any] | None = None
        roundtrip_verified = False
        if run_restore:
            restore_res = restore_task_workspace(
                ws_dir,
                live_root,
                receipt=active_receipt,
                actor=actor,
                force=False,
                now_utc=now_utc,
            )
            receipts.append(restore_res["receipt"])
            roundtrip_verified = (
                bool(restore_res["declared_files_verified"])
                and restore_res["restored_tree_sha256"] == manifest["tree_sha256"]
            )

        discard_res: dict[str, Any] | None = None
        if run_discard:
            discard_res = discard_task_workspace(ws_dir, actor=actor, now_utc=now_utc)
            receipts.append(discard_res["receipt"])

    cov_dict = manifest["coverage"]
    cov = CoverageDeclaration(
        scope="task_workspace",
        status=str(cov_dict["status"]),
        truncated=bool(cov_dict["truncated"]),
        omitted_count=int(cov_dict["omitted_count"]),
    )
    status = "verified" if (roundtrip_verified or not run_restore) and cov.status == "complete" else (
        "partial" if cov.status == "partial" else "unknown"
    )
    data = {
        "schema": TASK_WORKSPACE_SCHEMA,
        "workspace_id": ws_id,
        "task_id": task_id,
        "root_id": root_id,
        "label": label,
        "status": status,
        "manifest_seal": manifest["manifest_seal"],
        "tree_sha256": manifest["tree_sha256"],
        "file_count": manifest["file_count"],
        "symlink_count": manifest["symlink_count"],
        "skipped_count": manifest["skipped_count"],
        "omitted_count": manifest["omitted_count"],
        "empty_root": manifest["empty_root"],
        "truncated": manifest["truncated"],
        "promote_allowed": manifest["promote_allowed"],
        "diff_sha256": diff["diff_sha256"],
        "diff_scope": diff["diff_scope"],
        "changed_files": diff["files"],
        "promoted_files": promote_res["promoted_files"] if promote_res else [],
        "deleted_files": promote_res["deleted_files"] if promote_res else [],
        "unpromoted_workspace_changes": promote_res["unpromoted_workspace_changes"] if promote_res else [],
        "roundtrip_verified": roundtrip_verified,
        "restored_tree_sha256": restore_res["restored_tree_sha256"] if restore_res else None,
        "discarded": bool(discard_res),
        "receipt_count": len(receipts),
        "receipts": [
            {
                "action": r["action"],
                "receipt_id": r["receipt_id"],
                "receipt_seal": r["receipt_seal"],
                "actor": r["actor"],
                "root_id": r["root_id"],
                "issued_at_utc": r["issued_at_utc"],
                "expires_at_utc": r["expires_at_utc"],
            }
            for r in receipts
        ],
        "ephemeral_copy": ephemeral_copy,
        "sandbox_claim": False,
        "seal_kind": "unkeyed_sha256_tamper_evident",
        "data_only": True,
        "executable": False,
        "absence_claimable": cov.absence_claimable,
        "coverage": cov.to_dict(),
        "flagged_inert_patterns": flags,
        "source": source_label,
    }
    facet = make_facet("task_workspace", data, coverage=cov, item_count=manifest["file_count"])
    return make_envelope(
        target_path=source_label,
        detected_kind="task_workspace",
        facets={"task_workspace": facet},
        signatures=[
            make_signature(
                "task_workspace",
                status,
                {
                    "files": manifest["file_count"],
                    "receipts": len(receipts),
                    "roundtrip_verified": roundtrip_verified,
                    "coverage_status": cov.status,
                },
            )
        ],
        limitations=[
            "Isolated task workspace is copy-and-sync directory isolation, NOT a security sandbox or container.",
            "wsman:/wsrec: seals are unkeyed SHA-256 tamper-evident checksums (against accidental edits), not keyed cryptographic signatures.",
            "Diff output covers git unified text diffs only; binary and non-UTF-8 files are marked out of scope and never claimed complete.",
            "Empty roots report coverage unknown with absence_claimable=false; ignored dirs (including symlinked subdirs inside ignored dirs) and budget-truncated snapshots report coverage partial with absence_claimable=false, and truncation blocks promote.",
        ],
        source_mode="offline_capture",
        sha256=manifest["manifest_seal"].split(":", 1)[1],
    )


def run_task_workspace_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load a task workspace manifest strictly, run its isolated lifecycle, pack a bundle, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = _strict_read_json(mp, b.max_bytes, operation="run_task_workspace_manifest")
    env = evaluate_task_workspace_manifest(spec, base_dir=mp.parent, source_label=str(mp), budgets=b)
    data = env["facets"]["task_workspace"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["workspace_id"], notes="Isolated task workspace snapshot/restore lifecycle")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": TASK_WORKSPACE_REPORT_SCHEMA,
        "case_id": data["workspace_id"],
        "workspace_id": data["workspace_id"],
        "task_id": data["task_id"],
        "root_id": data["root_id"],
        "label": data["label"],
        "status": data["status"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "manifest_seal": data["manifest_seal"],
        "tree_sha256": data["tree_sha256"],
        "diff_sha256": data["diff_sha256"],
        "file_count": data["file_count"],
        "skipped_count": data["skipped_count"],
        "empty_root": data["empty_root"],
        "truncated": data["truncated"],
        "promote_allowed": data["promote_allowed"],
        "promoted_files": data["promoted_files"],
        "roundtrip_verified": data["roundtrip_verified"],
        "discarded": data["discarded"],
        "receipt_count": data["receipt_count"],
        "absence_claimable": data["absence_claimable"],
        "coverage": data["coverage"],
        "sandbox_claim": False,
        "seal_kind": data["seal_kind"],
        "data_only": True,
        "executable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


__all__ = [
    "DEFAULT_IGNORED_DIRS",
    "DEFAULT_MAX_AGE_SECONDS",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_FILES",
    "DEFAULT_MAX_FILE_BYTES",
    "TASK_WORKSPACE_REPORT_SCHEMA",
    "TASK_WORKSPACE_SCHEMA",
    "WORKSPACE_DIFF_SCHEMA",
    "WORKSPACE_MANIFEST_SCHEMA",
    "WORKSPACE_RECEIPT_SCHEMA",
    "WorkspaceBudgets",
    "compute_manifest_seal",
    "compute_workspace_receipt_seal",
    "create_task_workspace",
    "diff_task_workspace",
    "discard_task_workspace",
    "evaluate_task_workspace_manifest",
    "promote_task_workspace",
    "restore_task_workspace",
    "run_task_workspace_manifest",
    "verify_workspace_manifest",
    "verify_workspace_receipt",
]
