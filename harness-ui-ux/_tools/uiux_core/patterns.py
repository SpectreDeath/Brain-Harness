"""Pure-stdlib UI/UX interaction pattern reference library (data parsed, never executed)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .io_guard import TargetFailure, bounded_read_text, canonical_json, confine_path, normalized_text_sha256, sha256_hex

PATTERN_INDEX_SCHEMA = "uiux_core.pattern_index/1"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_VALID_CATEGORIES = frozenset({"action", "disclosure", "navigation", "selection", "overlay", "feedback", "input"})
_VALID_STATUSES = frozenset({"stable", "draft"})
_VALID_MOTION_REQS = frozenset({"respect_media_query", "no_essential_motion", "instant_fallback"})
_REQUIRED_KEYS = frozenset({
    "id",
    "name",
    "category",
    "status",
    "summary",
    "guidance_file",
    "aria_role",
    "keyboard_keys",
    "min_touch_target_px",
    "reduced_motion_requirement",
    "tags",
    "when_to_use",
    "avoid_when",
})
_FORBIDDEN_KEYS = frozenset({"eval", "exec", "script", "code", "command", "cmd", "handler", "__proto__", "constructor"})


def default_patterns_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "patterns"


def _validate_str_list(val: Any, field: str, pat_id: str) -> list[str]:
    if not isinstance(val, list) or any(not isinstance(item, str) or not item.strip() for item in val):
        raise TargetFailure("malformed", f"Pattern {pat_id!r} field {field!r} must be a list of non-empty strings", operation="load_pattern_index")
    return [item.strip() for item in val]


def _validate_pattern_entry(entry: Any, guidance_root: Path, seen_ids: set[str]) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise TargetFailure("malformed", "Pattern entry must be a JSON object", operation="load_pattern_index")
    forbidden = sorted(k for k in entry if str(k).lower() in _FORBIDDEN_KEYS)
    if forbidden:
        raise TargetFailure(
            "malformed",
            f"Pattern entry contains disallowed executable/reserved keys: {forbidden}",
            operation="load_pattern_index",
        )
    missing = sorted(_REQUIRED_KEYS - set(entry))
    if missing:
        raise TargetFailure("malformed", f"Pattern entry missing required keys: {missing}", operation="load_pattern_index")
    extra = sorted(set(entry) - _REQUIRED_KEYS)
    if extra:
        raise TargetFailure("malformed", f"Pattern entry contains unknown keys: {extra}", operation="load_pattern_index")

    pat_id = entry["id"]
    if not isinstance(pat_id, str) or not _ID_RE.match(pat_id):
        raise TargetFailure("malformed", f"Invalid pattern id: {pat_id!r}", operation="load_pattern_index")
    if pat_id in seen_ids:
        raise TargetFailure("malformed", f"Duplicate pattern id: {pat_id!r}", operation="load_pattern_index")
    seen_ids.add(pat_id)

    for str_key in ("name", "summary", "aria_role", "guidance_file"):
        if not isinstance(entry[str_key], str) or not entry[str_key].strip():
            raise TargetFailure("malformed", f"Pattern {pat_id!r} field {str_key!r} must be a non-empty string", operation="load_pattern_index")

    category = entry["category"]
    if category not in _VALID_CATEGORIES:
        raise TargetFailure("malformed", f"Pattern {pat_id!r} invalid category {category!r}", operation="load_pattern_index")

    status = entry["status"]
    if status not in _VALID_STATUSES:
        raise TargetFailure("malformed", f"Pattern {pat_id!r} invalid status {status!r}", operation="load_pattern_index")

    motion_req = entry["reduced_motion_requirement"]
    if motion_req not in _VALID_MOTION_REQS:
        raise TargetFailure("malformed", f"Pattern {pat_id!r} invalid reduced_motion_requirement {motion_req!r}", operation="load_pattern_index")

    min_px = entry["min_touch_target_px"]
    if isinstance(min_px, bool) or not isinstance(min_px, int) or min_px < 24:
        raise TargetFailure(
            "malformed",
            f"Pattern {pat_id!r} min_touch_target_px must be an integer >= 24, got {min_px!r}",
            operation="load_pattern_index",
        )

    guidance_rel = entry["guidance_file"]
    if "\\" in guidance_rel or guidance_rel.startswith("/") or ".." in Path(guidance_rel).parts:
        raise TargetFailure(
            "access",
            f"Pattern {pat_id!r} guidance_file must be a safe relative POSIX path: {guidance_rel!r}",
            operation="load_pattern_index",
        )
    if not guidance_rel.endswith(".md"):
        raise TargetFailure("malformed", f"Pattern {pat_id!r} guidance_file must end with .md: {guidance_rel!r}", operation="load_pattern_index")

    guidance_path = confine_path(guidance_root, guidance_rel, operation="load_pattern_index")
    if not guidance_path.is_file():
        raise TargetFailure("selection", f"Guidance file not found for pattern {pat_id!r}: {guidance_rel}", operation="load_pattern_index")

    return {
        "id": pat_id,
        "name": entry["name"].strip(),
        "category": category,
        "status": status,
        "summary": entry["summary"].strip(),
        "guidance_file": guidance_rel,
        "guidance_sha256": normalized_text_sha256(guidance_path),
        "aria_role": entry["aria_role"].strip(),
        "keyboard_keys": _validate_str_list(entry["keyboard_keys"], "keyboard_keys", pat_id),
        "min_touch_target_px": min_px,
        "reduced_motion_requirement": motion_req,
        "tags": _validate_str_list(entry["tags"], "tags", pat_id),
        "when_to_use": _validate_str_list(entry["when_to_use"], "when_to_use", pat_id),
        "avoid_when": _validate_str_list(entry["avoid_when"], "avoid_when", pat_id),
    }


def load_pattern_index(patterns_dir: str | Path | None = None) -> dict[str, Any]:
    """Load and strictly validate patterns/index.json purely as inert JSON data."""
    pdir = Path(patterns_dir) if patterns_dir is not None else default_patterns_dir()
    index_path = confine_path(pdir, "index.json", operation="load_pattern_index")
    raw_text = bounded_read_text(index_path)
    try:
        doc = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in pattern index: {exc}", operation="load_pattern_index") from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "Pattern index root must be a JSON object", operation="load_pattern_index")
    if doc.get("schema") != PATTERN_INDEX_SCHEMA:
        raise TargetFailure(
            "malformed",
            f"Pattern index schema must equal {PATTERN_INDEX_SCHEMA!r}",
            operation="load_pattern_index",
        )
    entries = doc.get("patterns")
    if not isinstance(entries, list) or not entries:
        raise TargetFailure("malformed", "Pattern index 'patterns' must be a non-empty list", operation="load_pattern_index")

    guidance_root = confine_path(pdir, "guidance", operation="load_pattern_index")
    if not guidance_root.is_dir():
        raise TargetFailure("selection", f"Guidance directory missing: {guidance_root}", operation="load_pattern_index")

    seen_ids: set[str] = set()
    validated = [_validate_pattern_entry(entry, guidance_root, seen_ids) for entry in entries]
    validated.sort(key=lambda item: item["id"])
    body = {
        "schema": PATTERN_INDEX_SCHEMA,
        "pattern_count": len(validated),
        "patterns": validated,
    }
    body["index_sha256"] = sha256_hex(canonical_json(body))
    return body


def lookup_pattern(pattern_id: str, patterns_dir: str | Path | None = None) -> dict[str, Any]:
    """Return validated pattern metadata and its inert markdown guidance text."""
    pid = str(pattern_id).strip()
    if not _ID_RE.match(pid):
        raise TargetFailure("selection", f"Invalid pattern id: {pattern_id!r}", operation="lookup_pattern")
    pdir = Path(patterns_dir) if patterns_dir is not None else default_patterns_dir()
    index = load_pattern_index(pdir)
    for item in index["patterns"]:
        if item["id"] == pid:
            guidance_root = confine_path(pdir, "guidance", operation="lookup_pattern")
            guidance_path = confine_path(guidance_root, item["guidance_file"], operation="lookup_pattern")
            return {
                "schema": "uiux_core.pattern_lookup/1",
                "pattern": item,
                "guidance_markdown": bounded_read_text(guidance_path),
            }
    raise TargetFailure("selection", f"Pattern not found: {pid!r}", operation="lookup_pattern")


def search_patterns(
    query: str = "",
    *,
    category: str | None = None,
    patterns_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Search patterns strictly over validated inert index data."""
    if category is not None and category not in _VALID_CATEGORIES:
        raise TargetFailure("selection", f"Unknown pattern category: {category!r}", operation="search_patterns")
    index = load_pattern_index(patterns_dir)
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", query.lower()) if tok]
    matches: list[dict[str, Any]] = []
    for item in index["patterns"]:
        if category is not None and item["category"] != category:
            continue
        if not tokens:
            matches.append(item)
            continue
        haystack = " ".join(
            [
                item["id"],
                item["name"],
                item["category"],
                item["summary"],
                item["aria_role"],
                " ".join(item["tags"]),
                " ".join(item["when_to_use"]),
            ]
        ).lower()
        if all(tok in haystack for tok in tokens):
            matches.append(item)
    return {
        "schema": "uiux_core.pattern_search/1",
        "query": query,
        "category": category,
        "index_sha256": index["index_sha256"],
        "match_count": len(matches),
        "matches": matches,
    }
