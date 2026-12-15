"""Tamper-evident ont_core.bundle/2 packing, KG triple exports & ICM system_map cards."""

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
from .io_guard import TargetFailure, sanitize_path

ONT_BUNDLE_SCHEMA = "ont_core.bundle/2"


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    _verify_envelope_contract(envelope, unsealed_keys=("evidence_id",), error_cls=TargetFailure)


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("ontb", core_body)


def pack_ont_bundle(envelopes: list[dict[str, Any]], *, case_id: str = "ont-case", notes: str = "") -> dict[str, Any]:
    return pack_standard_bundle(envelopes, schema=ONT_BUNDLE_SCHEMA, prefix="ontb", case_id=case_id, notes=notes, error_cls=TargetFailure)


def inspect_ont_bundle(bundle: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    return inspect_standard_bundle(bundle, expected_schema=ONT_BUNDLE_SCHEMA, prefix="ontb", verify=verify, operation="inspect_ont_bundle", error_cls=TargetFailure)


def export_knowledge_graph_triples(bundle_or_envelopes: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Emit ``ont_core.kg_triples/1`` triples (active SHACL-approved facts + PROV-O edges) for ``harness-knowledge-graph``."""
    if isinstance(bundle_or_envelopes, dict) and bundle_or_envelopes.get("schema") == ONT_BUNDLE_SCHEMA:
        envs = bundle_or_envelopes.get("envelopes") or []
        root = str(bundle_or_envelopes.get("bundle_id") or "ont:bundle")
    elif isinstance(bundle_or_envelopes, list):
        envs = bundle_or_envelopes
        root = "ont:collection"
    else:
        envs = [bundle_or_envelopes]
        root = str(bundle_or_envelopes.get("evidence_id") or "ont:env")

    triples: list[dict[str, Any]] = []
    for env in envs:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        facets = env.get("facets") or {}
        shacl = (facets.get("shacl_af_filter") or {}).get("data") or {}
        for t in (shacl.get("allowed_triples") or [])[:100]:
            triples.append({
                "subject": t["subject"],
                "predicate": t["predicate"],
                "object": t["object"],
                "provenance": ev_id,
                "inferred": bool(t.get("inferred", False)),
            })
        provo = (facets.get("provo_named_graphs") or {}).get("data") or {}
        for pe in (provo.get("prov_edges") or [])[:50]:
            triples.append({
                "subject": pe["subject"],
                "predicate": pe["predicate"],
                "object": pe["object"],
                "provenance": ev_id,
                "inferred": pe.get("graph") == "urn:graph:inferred",
            })

    return {"schema": "ont_core.kg_triples/1", "subject": root, "triple_count": len(triples), "triples": triples}


def render_system_map_markdown(report: dict[str, Any]) -> str:
    case_id = sanitize_path(str(report.get("case_id") or "ont-pipeline"))
    dlg = report.get("dialog_summary") or {}
    shacl = report.get("shacl_summary") or {}
    provo = report.get("provo_summary") or {}
    return "\n".join([
        "---",
        f"title: Formal Ontology Reasoning Run ({case_id})",
        "status: verified",
        f"description: .dialog closure, Laya entropy, SHACL-AF filtering, and PROV-O trace for {case_id}.",
        "---",
        "",
        f"# Formal Ontology Reasoning Run ({case_id})",
        "",
        f"- **Bundle ID:** `{report.get('bundle_id', 'unknown')}`",
        f"- **.dialog Reachable Nodes:** `{dlg.get('reachable_count', 0)}` (cycles blocked: `{dlg.get('cycles_detected', 0)}`)",
        f"- **SHACL-AF Filter:** allowed=`{shacl.get('allowed_count', 0)}`, blocked=`{shacl.get('blocked_count', 0)}`",
        f"- **PROV-O Named Graphs:** observed=`{provo.get('observed_count', 0)}`, inferred=`{provo.get('inferred_count', 0)}`",
        "",
        "## Check",
        "Run `harness icm audit .` and `harness icm links .`.",
        "",
    ])


def deliver_budgeted_result(payload: dict[str, Any], *, detail: str = "auto", max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES) -> dict[str, Any]:
    return _deliver_budgeted_contract(
        payload,
        bundle_schema=ONT_BUNDLE_SCHEMA,
        inspect_fn=lambda p: inspect_ont_bundle(p, verify=False),
        detail=detail,
        max_result_bytes=max_result_bytes,
    )
