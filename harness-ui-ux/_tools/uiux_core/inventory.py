"""Pure-stdlib read-only design-token and component inventory over declared roots in place."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

from .envelope import make_envelope
from .io_guard import DEFAULT_MAX_BYTES, DEFAULT_MAX_FILES, TargetFailure, bounded_read_text, normalized_text_sha256, real_path

_ROOT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "dist", "build", ".next"})
_CSS_VAR_RE = re.compile(r"(--[A-Za-z][A-Za-z0-9_-]*)\s*:\s*([^;}{]+);")
_ROLE_RE = re.compile(r"""role\s*=\s*["']([a-zA-Z0-9_-]+)["']""")
_COMPONENT_EXTS = frozenset({".tsx", ".jsx", ".vue", ".svelte", ".html"})
_SECRET_NAME_RE = re.compile(r"(?:api[_-]?key|password|passwd|secret|private[_-]?key|client[_-]?secret|bearer)", re.IGNORECASE)


def _categorize_token(name: str, value: str) -> str:
    low = name.lower()
    vlow = value.lower()
    if any(k in low for k in ("color", "colour", "bg", "fg", "surface", "border-color")) or vlow.startswith(("#", "rgb(", "rgba(", "hsl(", "oklch(")):
        return "color"
    if any(k in low for k in ("space", "spacing", "gap", "pad", "margin")):
        return "spacing"
    if any(k in low for k in ("font", "text", "line-height", "letter-spacing", "type")):
        return "typography"
    if "radius" in low or "round" in low:
        return "radius"
    if any(k in low for k in ("shadow", "elevation")):
        return "elevation"
    if any(k in low for k in ("motion", "duration", "ease", "timing", "transition")):
        return "motion"
    if "z-" in low or "z_" in low or "zindex" in low or "z-index" in low:
        return "z_index"
    return "other"


def _scrub_value(name: str, value: str) -> tuple[str, bool]:
    if _SECRET_NAME_RE.search(name):
        return "[redacted]", True
    return value.strip(), False


def _extract_json_tokens(
    obj: Any,
    prefix: str,
    rel_path: str,
    root_id: str,
    file_sha: str,
    out: list[dict[str, Any]],
) -> int:
    redacted_count = 0
    if not isinstance(obj, dict):
        return 0
    if "$value" in obj and not isinstance(obj["$value"], (dict, list)):
        name = prefix or "token"
        val, redacted = _scrub_value(name, str(obj["$value"]))
        if redacted:
            redacted_count += 1
        tok_type = str(obj.get("$type") or _categorize_token(name, val))
        out.append({
            "name": name,
            "value": val,
            "category": tok_type,
            "source_format": "json_dtcg",
            "root_id": root_id,
            "path": rel_path,
            "file_sha256": f"sha256:{file_sha}",
        })
        return redacted_count
    for key, val in sorted(obj.items()):
        if key.startswith("$"):
            continue
        full_name = f"{prefix}.{key}" if prefix else key
        if isinstance(val, dict):
            redacted_count += _extract_json_tokens(val, full_name, rel_path, root_id, file_sha, out)
        elif isinstance(val, (str, int, float)) and not isinstance(val, bool):
            clean_val, redacted = _scrub_value(full_name, str(val))
            if redacted:
                redacted_count += 1
            out.append({
                "name": full_name,
                "value": clean_val,
                "category": _categorize_token(full_name, clean_val),
                "source_format": "json_flat",
                "root_id": root_id,
                "path": rel_path,
                "file_sha256": f"sha256:{file_sha}",
            })
    return redacted_count


def _scan_root(
    root_id: str,
    root_dir: Path,
    *,
    max_files: int,
    max_bytes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int, int]:
    root_real = real_path(root_dir)
    if not root_real.is_dir():
        raise TargetFailure("selection", f"Declared root {root_id!r} directory not found: {root_dir}", operation="inventory_declared_roots")

    tokens: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    scanned_files = 0
    skipped_symlinks = 0
    redacted_count = 0

    for dirpath, dirnames, filenames in os.walk(root_real, followlinks=False):
        dp = Path(dirpath)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in _SKIP_DIRS:
                continue
            cand = dp / d
            if cand.is_symlink():
                target = real_path(cand)
                if not target.is_relative_to(root_real):
                    raise TargetFailure(
                        "access",
                        f"Symlink directory escapes declared root {root_id!r}: {cand.name}",
                        operation="inventory_declared_roots",
                    )
                skipped_symlinks += 1
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = dp / fname
            if fpath.is_symlink():
                target = real_path(fpath)
                if not target.is_relative_to(root_real):
                    raise TargetFailure(
                        "access",
                        f"Symlink file escapes declared root {root_id!r}: {fname}",
                        operation="inventory_declared_roots",
                    )
                skipped_symlinks += 1
                continue
            if not fpath.is_file():
                continue

            scanned_files += 1
            if scanned_files > max_files:
                raise TargetFailure(
                    "selection",
                    f"Declared root {root_id!r} exceeds max_files={max_files}",
                    operation="inventory_declared_roots",
                )

            rel = fpath.relative_to(root_real).as_posix()
            suffix = fpath.suffix.lower()

            if suffix == ".css":
                text = bounded_read_text(fpath, max_bytes=max_bytes)
                fsha = normalized_text_sha256(fpath)
                for m in _CSS_VAR_RE.finditer(text):
                    name = m.group(1)
                    raw_val = m.group(2).strip()
                    clean_val, redacted = _scrub_value(name, raw_val)
                    if redacted:
                        redacted_count += 1
                    tokens.append({
                        "name": name,
                        "value": clean_val,
                        "category": _categorize_token(name, clean_val),
                        "source_format": "css_custom_property",
                        "root_id": root_id,
                        "path": rel,
                        "file_sha256": f"sha256:{fsha}",
                    })

            elif suffix == ".json":
                is_token_file = "token" in fname.lower()
                is_comp_spec = fname.lower().endswith(".component.json")
                if is_token_file or is_comp_spec:
                    raw = bounded_read_text(fpath, max_bytes=max_bytes)
                    try:
                        parsed = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise TargetFailure("malformed", f"Invalid JSON in {root_id}:{rel}: {exc}", operation="inventory_declared_roots") from exc
                    fsha = normalized_text_sha256(fpath)
                    if is_token_file and isinstance(parsed, dict):
                        payload = parsed.get("tokens") if isinstance(parsed.get("tokens"), dict) else parsed
                        redacted_count += _extract_json_tokens(payload, "", rel, root_id, fsha, tokens)
                    elif is_comp_spec and isinstance(parsed, dict):
                        components.append({
                            "name": str(parsed.get("name") or fpath.stem),
                            "root_id": root_id,
                            "path": rel,
                            "file_sha256": f"sha256:{fsha}",
                            "kind": "json_spec",
                            "aria_roles": sorted({str(r) for r in (parsed.get("aria_roles") or ([parsed["aria_role"]] if parsed.get("aria_role") else []))}),
                            "has_reduced_motion": bool(parsed.get("has_reduced_motion", False)),
                        })

            elif suffix in _COMPONENT_EXTS:
                text = bounded_read_text(fpath, max_bytes=max_bytes)
                fsha = normalized_text_sha256(fpath)
                roles = sorted(set(_ROLE_RE.findall(text)))
                components.append({
                    "name": fpath.stem,
                    "root_id": root_id,
                    "path": rel,
                    "file_sha256": f"sha256:{fsha}",
                    "kind": suffix.lstrip("."),
                    "aria_roles": roles,
                    "has_reduced_motion": "prefers-reduced-motion" in text,
                    "has_aria_label": "aria-label" in text,
                    "has_tabindex": "tabindex" in text.lower(),
                })

    return tokens, components, scanned_files, skipped_symlinks, redacted_count


def inventory_declared_roots(
    roots: list[dict[str, Any]],
    *,
    base_dir: str | Path | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    target_path: str = "<declared_roots>",
) -> dict[str, Any]:
    """Scan declared roots read-only in place and emit a sealed design-token/component inventory."""
    if not isinstance(roots, list) or not roots:
        raise TargetFailure("selection", "At least one declared root is required", operation="inventory_declared_roots")
    anchor = real_path(base_dir) if base_dir is not None else real_path(Path.cwd())

    all_tokens: list[dict[str, Any]] = []
    all_components: list[dict[str, Any]] = []
    seen_root_ids: set[str] = set()
    root_summaries: list[dict[str, Any]] = []
    total_scanned = 0
    total_skipped_symlinks = 0
    total_redacted = 0

    for entry in roots:
        if not isinstance(entry, dict):
            raise TargetFailure("malformed", "Each declared root entry must be an object", operation="inventory_declared_roots")
        rid = str(entry.get("id") or "").strip()
        raw_path = entry.get("path")
        if not _ROOT_ID_RE.match(rid):
            raise TargetFailure("malformed", f"Invalid declared root id: {rid!r}", operation="inventory_declared_roots")
        if rid in seen_root_ids:
            raise TargetFailure("malformed", f"Duplicate declared root id: {rid!r}", operation="inventory_declared_roots")
        seen_root_ids.add(rid)
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise TargetFailure("malformed", f"Declared root {rid!r} missing non-empty path", operation="inventory_declared_roots")

        cand = Path(raw_path)
        root_dir = cand if cand.is_absolute() else (anchor / cand)
        tokens, components, scanned, skipped, redacted = _scan_root(
            rid,
            root_dir,
            max_files=max_files,
            max_bytes=max_bytes,
        )
        all_tokens.extend(tokens)
        all_components.extend(components)
        total_scanned += scanned
        total_skipped_symlinks += skipped
        total_redacted += redacted
        root_summaries.append({
            "id": rid,
            "mode": "read_only_in_place",
            "scanned_files": scanned,
            "token_count": len(tokens),
            "component_count": len(components),
            "skipped_symlinks": skipped,
        })

    all_tokens.sort(key=lambda t: (t["root_id"], t["path"], t["name"]))
    all_components.sort(key=lambda c: (c["root_id"], c["path"], c["name"]))

    by_category: dict[str, int] = {}
    for tok in all_tokens:
        cat = tok["category"]
        by_category[cat] = by_category.get(cat, 0) + 1

    data = {
        "read_only_in_place": True,
        "root_count": len(root_summaries),
        "roots": root_summaries,
        "scanned_file_count": total_scanned,
        "skipped_symlink_count": total_skipped_symlinks,
        "redacted_token_count": total_redacted,
        "token_count": len(all_tokens),
        "component_count": len(all_components),
        "tokens_by_category": dict(sorted(by_category.items())),
        "tokens": all_tokens,
        "components": all_components,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="design_inventory",
        facets={"design_inventory": {"data": data}},
    )
