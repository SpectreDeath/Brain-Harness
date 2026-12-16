"""Canonical ``viz_core.envelope/1`` sealing with ``ev:<sha256>`` evidence ids (pure stdlib)."""

from __future__ import annotations

from typing import Any

from .io_guard import canonical_json, sha256_hex, utc_now_iso


def make_facet(data: Any) -> dict[str, Any]:
    return {"state": "available", "data": data}


def make_envelope(
    *,
    target_path: str,
    detected_kind: str,
    facets: dict[str, Any],
    provider: str = "viz_core",
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema": "viz_core.envelope/1",
        "artifact": {"path": target_path, "detected_kind": detected_kind},
        "facets": facets,
        "signatures": [],
        "provider": provider,
        "source_provenance": {"source_mode": "analytical", "fetched_at_utc": utc_now_iso()},
    }
    body["evidence_id"] = "ev:" + sha256_hex(canonical_json(body))
    return body
