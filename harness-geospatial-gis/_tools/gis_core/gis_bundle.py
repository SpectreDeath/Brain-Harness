"""Tamper-evident gis_core.bundle/2 packing, GeoJSON/KG triple exports & ICM cards."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any
from .io_guard import TargetFailure, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.contracts import (  # noqa: E402
    DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    bundle_checksum,
    deliver_budgeted_result as _deliver_budgeted_contract,
    inspect_standard_bundle,
    pack_standard_bundle,
    verify_envelope_integrity as _verify_envelope_contract,
)

GIS_BUNDLE_SCHEMA = "gis_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("gisb", core_body)


def pack_gis_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "gis-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=GIS_BUNDLE_SCHEMA, prefix="gisb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_gis_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=GIS_BUNDLE_SCHEMA, prefix="gisb", verify=verify, operation="inspect_gis_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Emit ``gis_core.kg_triples/1`` triples for ``harness-knowledge-graph``."""
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == GIS_BUNDLE_SCHEMA:
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "gis:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "gis:collection"
    else:
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "gis:env")

    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        hygiene = (facets.get("geojson_hygiene") or {}).get("data") or {}
        if hygiene.get("bbox"):
            triples.append({"subject": root, "predicate": "covers_bbox", "object": json.dumps(hygiene["bbox"]), "provenance": ev_id, "inferred": False})
        norm_fc = (facets.get("normalized_features") or {}).get("data") or {}
        for feat in (norm_fc.get("features") or [])[:50]:
            props = feat.get("properties") or {}
            tgt = sanitize_path(str(props.get("target") or props.get("name") or "feature"))
            triples.append({"subject": root, "predicate": "locates_feature", "object": tgt, "provenance": ev_id, "inferred": False})
            if props.get("name"):
                triples.append({"subject": root, "predicate": "references_site", "object": f"site:{props['name']}", "provenance": ev_id, "inferred": False})
        prox = (facets.get("proximity_hypotheses") or {}).get("data") or {}
        for alert in (prox.get("alerts") or [])[:50]:
            triples.append({"subject": f"track:{alert['track_id']}", "predicate": "near_infrastructure", "object": f"site:{alert['site_id']}", "provenance": ev_id, "inferred": True})

    return {"schema": "gis_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=GIS_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_gis_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
