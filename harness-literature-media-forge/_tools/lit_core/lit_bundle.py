"""Tamper-evident lit_core.bundle/2 packing & KG triple exports."""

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

LIT_BUNDLE_SCHEMA = "lit_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("litb", core_body)


def pack_lit_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "lit-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=LIT_BUNDLE_SCHEMA, prefix="litb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_lit_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=LIT_BUNDLE_SCHEMA, prefix="litb", verify=verify, operation="inspect_lit_bundle", error_cls=TargetFailure)

def export_knowledge_graph_triples(bundle: dict[str, Any]) -> dict[str, Any]:
    root = str(bundle.get("bundle_id") or "lit:bundle")
    triples: list[dict[str, Any]] = []
    for env in bundle.get("envelopes") or []:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        dl = (facets.get("dual_lens") or {}).get("data") or {}
        if "skill_name" in dl:
            triples.append({"subject": root, "predicate": "distilled_literature_skill", "object": str(dl["skill_name"]), "provenance": ev_id, "inferred": False})
        tv = (facets.get("transcript_vault") or {}).get("data") or {}
        if "isnad_status" in tv:
            triples.append({"subject": root, "predicate": "vault_isnad_status", "object": str(tv["isnad_status"]), "provenance": ev_id, "inferred": False})
        tf = (facets.get("isnad_tfidf") or {}).get("data") or {}
        if "link_count" in tf:
            triples.append({"subject": root, "predicate": "cross_brain_tfidf_links", "object": str(tf["link_count"]), "provenance": ev_id, "inferred": True})
        wx_facet = facets.get("webxtract") or {}
        wx = wx_facet.get("data") or {}
        if wx.get("schema") == "lit_core.webxtract/1":
            doc_sha = str(wx.get("sha256") or "")
            doc_node = f"webxtract:{doc_sha[:16]}" if doc_sha else f"webxtract:{wx.get('source_label', 'unknown')}"
            triples.append({"subject": root, "predicate": "webxtract_document", "object": doc_node, "provenance": ev_id, "inferred": False})
            if wx.get("title"):
                triples.append({"subject": doc_node, "predicate": "webxtract_source_title", "object": str(wx["title"]), "provenance": ev_id, "inferred": False})
            for author in wx.get("authors") or []:
                triples.append({"subject": doc_node, "predicate": "webxtract_author", "object": str(author), "provenance": ev_id, "inferred": False})
            if wx.get("date"):
                triples.append({"subject": doc_node, "predicate": "webxtract_published_date", "object": str(wx["date"]), "provenance": ev_id, "inferred": False})
            if wx.get("clean_text_sha256"):
                triples.append({"subject": doc_node, "predicate": "webxtract_text_sha256", "object": str(wx["clean_text_sha256"]), "provenance": ev_id, "inferred": False})
            cov_status = str(((wx_facet.get("coverage") or {}).get("status")) or "partial")
            triples.append({"subject": doc_node, "predicate": "webxtract_coverage_status", "object": cov_status, "provenance": ev_id, "inferred": False})
            triples.append({"subject": doc_node, "predicate": "webxtract_absence_claimable", "object": str(bool(wx.get("absence_claimable"))).lower(), "provenance": ev_id, "inferred": False})
            for missing_field in wx.get("missing_fields") or []:
                triples.append({"subject": doc_node, "predicate": "webxtract_missing_field", "object": str(missing_field), "provenance": ev_id, "inferred": False})
            safety = wx.get("safety") or {}
            triples.append({"subject": doc_node, "predicate": "webxtract_script_tags_skipped", "object": str(int(safety.get("script_tags_skipped", 0))), "provenance": ev_id, "inferred": False})
            triples.append({"subject": doc_node, "predicate": "webxtract_hidden_text_detected", "object": str(bool(safety.get("hidden_text_detected", False))).lower(), "provenance": ev_id, "inferred": False})
            uenv = wx.get("untrusted_envelope") or {}
            ucore = uenv.get("core") or {}
            if uenv.get("envelope_id"):
                triples.append({"subject": doc_node, "predicate": "webxtract_shield_envelope", "object": str(uenv["envelope_id"]), "provenance": ev_id, "inferred": False})
                triples.append({"subject": doc_node, "predicate": "webxtract_shield_verdict", "object": str(ucore.get("scan_verdict") or "unknown"), "provenance": ev_id, "inferred": False})
                triples.append({"subject": doc_node, "predicate": "webxtract_shield_quarantined", "object": str(bool(ucore.get("quarantined", True))).lower(), "provenance": ev_id, "inferred": False})
    return {"schema": "lit_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=LIT_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_lit_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
