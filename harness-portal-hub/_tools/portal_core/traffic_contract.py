"""Portal-Hub core seam for offline HAR traffic-derived candidate contracts, replay & API-discovery interplay (Trend2 #7)."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
from typing import Any

from .api_discovery import discover_api_surface
from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, bounded_read_json, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "traffic_contract.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.traffic_contract import (  # noqa: E402
    TRAFFIC_CONTRACT_LIMITATIONS,
    TrafficContractFailure,
    derive_traffic_contract,
    export_traffic_contract_kg_triples,
    ingest_and_redact_har,
    replay_verify_contract,
    to_openapi_candidate_spec,
    verify_replay_result,
    verify_traffic_contract,
)

TRAFFIC_CONTRACT_MANIFEST_SCHEMA = "portal_core.traffic_contract_manifest/1"
TRAFFIC_CONTRACT_REPORT_SCHEMA = "portal_core.traffic_contract_pipeline_report/1"


def _pack_portal_bundle(envelopes: list[dict[str, Any]], *, case_id: str) -> dict[str, Any]:
    body = {
        "schema": "portal_core.bundle/2",
        "case_id": case_id,
        "envelope_count": len(envelopes),
        "envelopes": envelopes,
    }
    return {
        "bundle_id": "portalb:" + sha256_hex(canonical_json(body)),
        **body,
    }


def evaluate_traffic_contract_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Evaluate offline HAR cases through redaction gate, derivation, replay, API-discovery interplay, and verbatim KG export."""
    if not isinstance(manifest, dict):
        raise TrafficContractFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != TRAFFIC_CONTRACT_MANIFEST_SCHEMA:
        raise TrafficContractFailure("invalid_manifest_schema", f"schema must be {TRAFFIC_CONTRACT_MANIFEST_SCHEMA!r}")
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TrafficContractFailure("missing_case_id", "manifest missing required case_id")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise TrafficContractFailure("invalid_cases", "manifest.cases must be a non-empty list")

    as_of_utc = manifest.get("as_of_utc")
    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []

    for c in cases:
        if not isinstance(c, dict) or not str(c.get("case_id") or "").strip():
            raise TrafficContractFailure("invalid_case", "each case must be an object with case_id")
        cid = str(c["case_id"]).strip()
        opts = {
            "source_label": str(c.get("source_label") or cid),
            "as_of_utc": c.get("as_of_utc") or as_of_utc,
            "declared_labels": c.get("declared_labels") or [],
            "policy": c.get("policy"),
        }
        capture = ingest_and_redact_har(c.get("har"), options=opts)
        contract = derive_traffic_contract(capture)
        verify_traffic_contract(contract, capture)

        if c.get("simulate_replay_mismatch"):
            mutated = copy.deepcopy(capture["redacted_entries"])
            if mutated:
                mutated[0]["response_shape"] = {"type": "object", "properties": {"unexpected_field": {"type": "string"}}}
            replay = replay_verify_contract(contract, capture, entries_override=mutated)
        else:
            replay = replay_verify_contract(contract, capture)
            verify_replay_result(replay, contract, capture)

        # Feed candidate contract into existing portal_core.api_discovery invariants (real interplay!).
        oa_spec = to_openapi_candidate_spec(contract)
        disc_env = discover_api_surface(
            {
                "surface_id": f"traffic-{cid}",
                "label": contract["source_label"],
                "openapi_specs": [oa_spec],
                "require_surface_seal": False,
            }
        )
        disc_data = disc_env["facets"]["api_surface"]["data"]

        kg_obj = export_traffic_contract_kg_triples(contract, replay_result=replay)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "source_label": contract["source_label"],
                "capture_status": capture["capture_status"],
                "contract_status": contract["contract_status"],
                "contract_seal": contract["contract_seal"],
                "endpoint_count": contract["endpoint_count"],
                "single_observation_endpoint_count": contract["single_observation_endpoint_count"],
                "conflict_endpoint_count": contract["conflict_endpoint_count"],
                "redaction_counts_by_class": contract["redaction_counts_by_class"],
                "total_redacted_count": contract["total_redacted_count"],
                "replay_status": replay["replay_status"],
                "mismatch_count": replay["mismatch_count"],
                "mismatches": replay["mismatches"],
                "contract_status_after_replay": replay["contract_status_after_replay"],
                "discovery_surface_complete": disc_data["surface_complete"],
                "discovery_endpoint_count": disc_data["endpoint_count"],
                "discovery_absence_claimable": disc_data["absence_claimable"],
                "endpoints": [
                    {
                        "endpoint_id": ep["endpoint_id"],
                        "mutating_class": ep["mutating_class"],
                        "single_observation": ep["single_observation"],
                        "has_shape_conflict": ep["has_shape_conflict"],
                    }
                    for ep in contract["endpoints"]
                ],
                "redaction_absence_claimable": False,
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": "portal_core.traffic_contract/1",
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "limitations": list(TRAFFIC_CONTRACT_LIMITATIONS),
        "redaction_absence_claimable": False,
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="traffic_contract",
        facets={
            "traffic_contract": {
                "status": "partial",
                "data": facet_data,
                "item_count": len(case_results),
                "absence_claimable": False,
            }
        },
    )
    bundle = _pack_portal_bundle([env], case_id=case_id)
    kg_triples = {
        "schema": "portal_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "redaction_absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": TRAFFIC_CONTRACT_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "absence_claimable": False,
        "redaction_absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_traffic_contract_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes)
    try:
        return evaluate_traffic_contract_manifest(manifest)
    except TrafficContractFailure as exc:
        raise TargetFailure("malformed", str(exc), operation="run_traffic_contract_manifest", path=str(mp)) from exc
