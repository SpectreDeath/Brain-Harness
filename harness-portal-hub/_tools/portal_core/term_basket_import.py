"""Portal-Hub core seam for Onto #5 collected-term basket to model import seam.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks verified import completion, conflict counts, and candidate counts.
2. ``model_gateway`` — mandates conflict/diff notices and quarantine on unverified/blocked states.
3. ``policy_compile`` — enforces policy hash/floors, tracks refusal counts, conflict counts, and secret-shaped content hits.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_onto_explorer_basket_fetch``, ``live_ontology_spider_plugin_loader``,
``live_vocabulary_registry_resolver``, ``live_remote_model_import_sink``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "term_basket_import.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.term_basket_import import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    TermBasketImportFailure,
    evaluate_term_basket_import,
    export_tbi_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

TBI_MANIFEST_SCHEMA = "portal_core.tbi_manifest/1"
TBI_FACET_SCHEMA = "portal_core.tbi/1"
TBI_REPORT_SCHEMA = "portal_core.tbi_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "basket_id",
        "surface",
        "ontology_record_kind",
        "rule_ids",
        "basket",
        "source_description",
        "inventory",
        "reference_inventory",
        "basket_terms",
        "source_vocabularies",
        "vocabulary_versions",
        "definition_digests",
        "provenance_records",
        "intended_local_roles",
        "conflicts",
        "imports",
        "rejected_candidates",
        "round_trip_exports",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_conflicts_claimed",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise TermBasketImportFailure("type_error", f"{field} must be a non-empty strict str")
    return val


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


def evaluate_tbi_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case term-basket import manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise TermBasketImportFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise TermBasketImportFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != TBI_MANIFEST_SCHEMA:
        raise TermBasketImportFailure("invalid_manifest_schema", f"schema must be {TBI_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise TermBasketImportFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise TermBasketImportFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise TermBasketImportFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise TermBasketImportFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_bids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise TermBasketImportFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise TermBasketImportFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "basket_id" not in c:
            raise TermBasketImportFailure("invalid_case", f"cases[{idx}] missing basket_id")
        bid = _require_strict_str(c["basket_id"], f"cases[{idx}].basket_id")
        if bid in seen_bids:
            raise TermBasketImportFailure("duplicate_basket_id", f"Duplicate basket_id in manifest: {bid!r}")
        seen_bids.add(bid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise TermBasketImportFailure("unsupported_surface", f"{bid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "basket_id": bid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "rule_ids": c.get("rule_ids"),
            "basket": c.get("basket"),
            "source_description": c.get("source_description"),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "basket_terms": c.get("basket_terms"),
            "source_vocabularies": c.get("source_vocabularies"),
            "vocabulary_versions": c.get("vocabulary_versions"),
            "definition_digests": c.get("definition_digests"),
            "provenance_records": c.get("provenance_records"),
            "intended_local_roles": c.get("intended_local_roles"),
            "conflicts": c.get("conflicts"),
            "imports": c.get("imports"),
            "rejected_candidates": c.get("rejected_candidates"),
            "round_trip_exports": c.get("round_trip_exports"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_conflicts_claimed": c.get("no_conflicts_claimed", False),
        }
        report = evaluate_term_basket_import(**src_kwargs)
        kg = export_tbi_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "basket_id": bid,
                "surface": surface,
                "verdict": report["verdict"],
                "coverage_denominator": report["coverage_denominator"],
                "basket_digest_verified": report["basket_digest_verified"],
                "source_description_digest_verified": report["source_description_digest_verified"],
                "conflict_term_ids": report["conflict_term_ids"],
                "candidate_term_ids": report["candidate_term_ids"],
                "rejected_term_ids": report["rejected_term_ids"],
                "idempotent_reimport_ids": report["idempotent_reimport_ids"],
                "diff_export_ids": report["diff_export_ids"],
                "denominator": report["denominator"],
                "refusals": report["refusals"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "caveats": report["caveats"],
                "evaluation_seal": report["evaluation_seal"],
                "export_verification": kg["export_verification"],
                "source_binding_verified": True,
                "surfaces": proj,
                "report": report,
                "absence_claimable": False,
            }
        )

    verdict_counts: dict[str, int] = {}
    for res in case_results:
        v = res["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    return {
        "schema": TBI_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
        "kg_triples": {
            "schema": "tbi.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_tbi_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for term-basket imports."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Term-basket import manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="term_basket_import")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_tbi_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="tbi_manifest",
        facets={"term_basket_import": {"schema": TBI_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "basket_id": c["basket_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "total_terms": c["coverage_denominator"]["total_terms"],
            "imported_terms": c["coverage_denominator"]["imported_terms"],
            "imported_pct": c["coverage_denominator"]["imported_pct"],
            "conflict_count": c["denominator"]["conflict_count"],
            "candidate_count": len(c["candidate_term_ids"]),
            "round_trip_identical_count": c["coverage_denominator"]["round_trip_identical_count"],
            "idempotent_reimport_count": c["coverage_denominator"]["idempotent_reimport_count"],
            "basket_digest_verified": c["basket_digest_verified"],
            "source_description_digest_verified": c["source_description_digest_verified"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": TBI_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": evaluated["case_id"],
        "as_of_utc": evaluated["as_of_utc"],
        "detail": detail,
        "case_count": evaluated["case_count"],
        "verdict_counts": evaluated["verdict_counts"],
        "wired_surfaces": evaluated["wired_surfaces"],
        "de_scoped_surfaces": evaluated["de_scoped_surfaces"],
        "unwired_surfaces_status": evaluated["unwired_surfaces_status"],
        "offline_records_only": True,
        "live_probe_executed": False,
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "cases": summary_cases if detail == "summary" else evaluated["cases"],
    }
    if detail == "complete":
        out["kg_triples"] = evaluated["kg_triples"]
        out["bundle"] = bundle
        out["limitations"] = evaluated["limitations"]
    return out
