"""Tamper-evident kpd_core.bundle/2 packing, SARIF & KG triple exports & ICM cards."""

from __future__ import annotations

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

KPD_BUNDLE_SCHEMA = "kpd_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("kpdb", core_body)


def pack_kpd_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "kpd-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=KPD_BUNDLE_SCHEMA, prefix="kpdb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_kpd_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=KPD_BUNDLE_SCHEMA, prefix="kpdb", verify=verify, operation="inspect_kpd_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit ``kpd_core.kg_triples/1`` triples for ``harness-knowledge-graph``."""
    envs = bundle.get("envelopes") or []
    root = str(bundle.get("bundle_id") or "kpd:bundle")
    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        dag = (facets.get("ioc_seam_dag") or {}).get("data") or {}
        for pname in dag.get("topo_order") or []:
            triples.append({"subject": root, "predicate": "orders_plugin", "object": f"plugin:{pname}", "provenance": ev_id, "inferred": False})
        sl = (facets.get("shift_left_gate") or {}).get("data") or {}
        for f in (sl.get("findings") or [])[:50]:
            triples.append({"subject": f"file:{sanitize_path(f['location'])}", "predicate": "fails_shift_left_rule", "object": f["rule_id"], "provenance": ev_id, "inferred": False})
    return {"schema": "kpd_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=KPD_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_kpd_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
