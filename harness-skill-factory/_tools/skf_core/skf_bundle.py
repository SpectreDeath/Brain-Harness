"""Tamper-evident skf_core.bundle/2 packing & KG triple exports."""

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

SKF_BUNDLE_SCHEMA = "skf_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("skfb", core_body)


def pack_skf_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "skf-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=SKF_BUNDLE_SCHEMA, prefix="skfb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_skf_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=SKF_BUNDLE_SCHEMA, prefix="skfb", verify=verify, operation="inspect_skf_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "skf:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        sl = (facets.get("skill_lint") or {}).get("data") or {}
        if "skill_name" in sl:
            triples.append({"subject": root, "predicate": "linted_skill_compliant", "object": f"{sl['skill_name']}:{sl['compliant']}", "provenance": ev_id, "inferred": False})
        wa = (facets.get("wilson_assurance") or {}).get("data") or {}
        if "uplift" in wa:
            triples.append({"subject": root, "predicate": "evaluated_wilson_uplift", "object": str(wa["uplift"]), "provenance": ev_id, "inferred": False})
        sc = (facets.get("skill_scaffold") or {}).get("data") or {}
        if "skill_name" in sc:
            triples.append({"subject": root, "predicate": "scaffolded_skill_draft", "object": str(sc["skill_name"]), "provenance": ev_id, "inferred": False})
        cp = (facets.get("corpus_skill") or {}).get("data") or {}
        if "proposal_id" in cp:
            prop_id = str(cp["proposal_id"])
            triples.append({"subject": root, "predicate": "has_corpus_proposal", "object": prop_id, "provenance": ev_id, "inferred": False})
            triples.append({"subject": prop_id, "predicate": "has_proposal_seal", "object": str(cp.get("proposal_seal") or ""), "provenance": ev_id, "inferred": False})
            triples.append({"subject": prop_id, "predicate": "has_proposal_status", "object": str(cp.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            triples.append({"subject": prop_id, "predicate": "has_auto_adopted", "object": str(bool(cp.get("auto_adopted"))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": prop_id, "predicate": "has_absence_claimable", "object": str(bool(cp.get("absence_claimable"))).lower(), "provenance": ev_id, "inferred": False})
            triples.append({"subject": prop_id, "predicate": "has_eligible_for_gate", "object": str(bool(cp.get("eligible_for_gate"))).lower(), "provenance": ev_id, "inferred": False})
            cov = cp.get("coverage") or {}
            triples.append({"subject": prop_id, "predicate": "has_coverage_status", "object": str(cov.get("status") or "unknown"), "provenance": ev_id, "inferred": False})
            exp = cp.get("expiry") or {}
            triples.append({"subject": prop_id, "predicate": "has_proposal_freshness", "object": str(exp.get("proposal_freshness") or "unknown"), "provenance": ev_id, "inferred": False})
            counts = cp.get("counts") or {}
            for count_key, pred in (
                ("contradiction_count", "has_contradiction_count"),
                ("flagged_span_count", "has_flagged_span_count"),
                ("unparsed_file_count", "has_unparsed_file_count"),
                ("unknown_field_count", "has_unknown_field_count"),
            ):
                triples.append({"subject": prop_id, "predicate": pred, "object": str(counts.get(count_key, 0)), "provenance": ev_id, "inferred": False})
            for src in cp.get("baseline_sources") or []:
                s_label = str(src.get("source_label") or "unknown")
                s_hash = str(src.get("content_sha256") or "")[:16]
                triples.append({"subject": prop_id, "predicate": "derived_from_source", "object": f"{s_label}:{s_hash}", "provenance": ev_id, "inferred": False})
            for clm in cp.get("claims") or []:
                clm_id = str(clm.get("claim_id") or "")
                for prov in clm.get("provenance") or []:
                    p_path = str(prov.get("path") or "")
                    p_line = prov.get("line", 0)
                    p_sha = str(prov.get("span_sha256") or "")[:12]
                    triples.append({"subject": prop_id, "predicate": "has_claim_provenance", "object": f"{clm_id}:{p_path}#L{p_line}:{p_sha}", "provenance": ev_id, "inferred": False})
    return {"schema": "skf_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=SKF_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_skf_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
