"""Tamper-evident lake_core.bundle/2 packing & KG triple exports."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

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
from .io_guard import TargetFailure

LAKE_BUNDLE_SCHEMA = "lake_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("lakeb", core_body)


def pack_lake_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "lake-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=LAKE_BUNDLE_SCHEMA, prefix="lakeb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_lake_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=LAKE_BUNDLE_SCHEMA, prefix="lakeb", verify=verify, operation="inspect_lake_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "lake:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        dc = (facets.get("data_contract") or {}).get("data") or {}
        if "dataset" in dc:
            triples.append({"subject": root, "predicate": "validated_dataset_contract", "object": str(dc["dataset"]), "provenance": ev_id, "inferred": False})
        mp = (facets.get("medallion_profile") or {}).get("data") or {}
        if "recommended_tier" in mp:
            triples.append({"subject": root, "predicate": "medallion_tier_classified", "object": str(mp["recommended_tier"]), "provenance": ev_id, "inferred": False})
        sd = (facets.get("sql_dag") or {}).get("data") or {}
        if "step_count" in sd:
            triples.append({"subject": root, "predicate": "verified_sql_dag_steps", "object": str(sd["step_count"]), "provenance": ev_id, "inferred": False})
    return {"schema": "lake_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=LAKE_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_lake_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
