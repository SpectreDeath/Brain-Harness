"""Pure-stdlib persistent Portal-Hub registry with credential redaction."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .connectors import SUPPORTED_CONNECTOR_KINDS, scrub_uri_credentials
from .io_guard import TargetFailure, utc_now_iso

ALL_PORTAL_KINDS = SUPPORTED_CONNECTOR_KINDS | frozenset({"mcp", "acp", "a2a"})


def default_registry_path() -> Path:
    return Path.home() / ".harness_portal_hub" / "portals.json"


def load_registry(registry_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(registry_path) if registry_path else default_registry_path()
    if not path.is_file():
        return {"schema": "portal_core.registry/1", "portal_count": 0, "portals": {}}
    raw = json.loads(path.read_text(encoding="utf-8"))
    portals = dict(raw.get("portals") or {})
    return {"schema": "portal_core.registry/1", "portal_count": len(portals), "portals": portals}


def register_portal(
    name: str,
    kind: str,
    uri: str,
    *,
    registry_path: str | Path | None = None,
    read_only: bool = True,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    k = kind.lower()
    if k not in ALL_PORTAL_KINDS:
        raise TargetFailure("malformed", f"Unsupported portal kind {kind!r}", operation="register_portal")
    if not name.strip():
        raise TargetFailure("malformed", "Portal name must be non-empty", operation="register_portal")
    path = Path(registry_path) if registry_path else default_registry_path()
    reg = load_registry(path)
    entry = {
        "name": name.strip(),
        "kind": k,
        "uri": scrub_uri_credentials(uri.strip()),
        "read_only": read_only,
        "tags": sorted(set(tags or [])),
        "registered_at_utc": utc_now_iso(),
    }
    reg["portals"][entry["name"]] = entry
    reg["portal_count"] = len(reg["portals"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return entry
