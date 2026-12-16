"""Tamper-evident mem_core.bundle/2 packing & KG triple exports."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any
from .io_guard import TargetFailure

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

MEM_BUNDLE_SCHEMA = "mem_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("memb", core_body)


def pack_mem_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "mem-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=MEM_BUNDLE_SCHEMA, prefix="memb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_mem_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=MEM_BUNDLE_SCHEMA, prefix="memb", verify=verify, operation="inspect_mem_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "mem:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        ded = (facets.get("minhash_dedup") or {}).get("data") or {}
        for dup in ded.get("duplicates") or []:
            triples.append({"subject": f"ent:{dup['duplicate']}", "predicate": "dedup_merged_into", "object": f"ent:{dup['canonical']}", "provenance": ev_id, "inferred": True})
            cname = str(dup.get("canonical_name") or "").strip()
            if cname:
                triples.append({"subject": root, "predicate": "dedup_canonical_entity", "object": f"ent:{cname}", "provenance": ev_id, "inferred": False})
                triples.append({"subject": f"ent:{dup['duplicate']}", "predicate": "resolves_to_name", "object": f"ent:{cname}", "provenance": ev_id, "inferred": True})
        ret = (facets.get("ebbinghaus_retention") or {}).get("data") or {}
        for it in (ret.get("items") or [])[:50]:
            triples.append({"subject": f"mem:{it['memory_id']}", "predicate": "has_epistemic_state", "object": it["next_state"], "provenance": ev_id, "inferred": False})
    return {"schema": "mem_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=MEM_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_mem_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
