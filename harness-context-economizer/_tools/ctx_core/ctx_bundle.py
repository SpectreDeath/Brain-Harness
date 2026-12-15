"""Tamper-evident ctx_core.bundle/2 packing & KG triple exports."""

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

CTX_BUNDLE_SCHEMA = "ctx_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("ctxb", core_body)


def pack_ctx_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "ctx-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=CTX_BUNDLE_SCHEMA, prefix="ctxb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_ctx_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=CTX_BUNDLE_SCHEMA, prefix="ctxb", verify=verify, operation="inspect_ctx_bundle", error_cls=TargetFailure)


def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "ctx:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        ba = (facets.get("context_budget_audit") or {}).get("data") or {}
        if "agents_lines" in ba:
            triples.append({"subject": root, "predicate": "measured_agents_lines", "object": str(ba["agents_lines"]), "provenance": ev_id, "inferred": False})
        hc = (facets.get("headroom_compression") or {}).get("data") or {}
        if "savings_percent" in hc:
            triples.append({"subject": root, "predicate": "achieved_token_savings_pct", "object": str(hc["savings_percent"]), "provenance": ev_id, "inferred": False})
    return {"schema": "ctx_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=CTX_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_ctx_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
