"""Tamper-evident rpf_core.bundle/2 packing & KG triple exports."""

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

RPF_BUNDLE_SCHEMA = "rpf_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("rpfb", core_body)


def pack_rpf_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "rpf-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=RPF_BUNDLE_SCHEMA, prefix="rpfb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_rpf_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=RPF_BUNDLE_SCHEMA, prefix="rpfb", verify=verify, operation="inspect_rpf_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "rpf:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        fa = (facets.get("four_axis_audit") or {}).get("data") or {}
        if "composite_score" in fa:
            triples.append({"subject": root, "predicate": "repo_four_axis_score", "object": str(fa["composite_score"]), "provenance": ev_id, "inferred": False})
        pv = (facets.get("plugin_validator") or {}).get("data") or {}
        if "compliant" in pv:
            triples.append({"subject": root, "predicate": "sandbox_plugin_compliant", "object": f"{pv['plugin_name']}:{pv['compliant']}", "provenance": ev_id, "inferred": False})
        bp = (facets.get("bridge_pruning") or {}).get("data") or {}
        if "pruned_count" in bp:
            triples.append({"subject": root, "predicate": "pruned_bridge_noise_files", "object": str(bp["pruned_count"]), "provenance": ev_id, "inferred": False})
    return {"schema": "rpf_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=RPF_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_rpf_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
