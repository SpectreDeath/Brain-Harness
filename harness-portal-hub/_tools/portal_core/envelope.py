"""Layer 0: Tamper-evident `ev:<sha256>` analytical envelope helpers (pure stdlib)."""

from __future__ import annotations

from typing import Any

from .io_guard import canonical_json, sha256_hex, utc_now_iso


def make_envelope(
    *,
    target_path: str,
    detected_kind: str,
    facets: dict[str, Any],
    provider: str = "portal_core",
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema": "portal_core.envelope/1",
        "artifact": {"path": target_path, "detected_kind": detected_kind},
        "facets": facets,
        "signatures": [],
        "provider": provider,
        "source_provenance": {"source_mode": "analytical", "fetched_at_utc": utc_now_iso()},
    }
    body["evidence_id"] = "ev:" + sha256_hex(canonical_json(body))
    return body
