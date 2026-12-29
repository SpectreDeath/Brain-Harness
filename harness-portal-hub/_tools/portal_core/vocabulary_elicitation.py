"""Portal-Hub core seam for Onto #1 vocabulary-first elicitation from domain description.

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks elicitation-complete gate and adopted/candidate/unmatched/unknown counts.
2. ``model_gateway`` — mandates human pick enforcement, ambiguity queue surfacing, and quarantine.
3. ``policy_compile`` — enforces policy hash/floors, tracks duplicates, out-of-inventory, and secret hits.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_llm_term_proposer``, ``live_vocabulary_registry_client``,
``live_ontology_editor_ui``, ``live_embedding_term_matcher``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "vocabulary_elicitation.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.vocabulary_elicitation import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    VocabularyElicitationFailure,
    evaluate_vocabulary_elicitation,
    export_vocabulary_elicitation_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

VOCABULARY_ELICITATION_MANIFEST_SCHEMA = "portal_core.vocabulary_elicitation_manifest/1"
VOCABULARY_ELICITATION_FACET_SCHEMA = "portal_core.vocabulary_elicitation/1"
VOCABULARY_ELICITATION_REPORT_SCHEMA = "portal_core.vocabulary_elicitation_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "inventory",
        "reference_inventory",
        "description",
        "spans",
        "concepts",
        "vocabularies",
        "candidate_terms",
        "ambiguous_queue",
        "pick_records",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise VocabularyElicitationFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_vocabulary_elicitation_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case vocabulary-first elicitation manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise VocabularyElicitationFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise VocabularyElicitationFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != VOCABULARY_ELICITATION_MANIFEST_SCHEMA:
        raise VocabularyElicitationFailure(
            "invalid_manifest_schema", f"schema must be {VOCABULARY_ELICITATION_MANIFEST_SCHEMA!r}"
        )
    if "case_id" not in manifest:
        raise VocabularyElicitationFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise VocabularyElicitationFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise VocabularyElicitationFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise VocabularyElicitationFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise VocabularyElicitationFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise VocabularyElicitationFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise VocabularyElicitationFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise VocabularyElicitationFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise VocabularyElicitationFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "run_id": rid,
            "surface": surface,
            "node_id": node_id,
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "description": c.get("description"),
            "spans": c.get("spans"),
            "concepts": c.get("concepts"),
            "vocabularies": c.get("vocabularies"),
            "candidate_terms": c.get("candidate_terms"),
            "ambiguous_queue": c.get("ambiguous_queue"),
            "pick_records": c.get("pick_records"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_vocabulary_elicitation(**src_kwargs)
        kg = export_vocabulary_elicitation_kg_triples(report, verify_source=src_kwargs)
        proj = {
            "portal_hub": project_to_portal_hub(report, verify_source=src_kwargs),
            "model_gateway": project_to_model_gateway(report, verify_source=src_kwargs),
            "policy_compile": project_to_policy_compile(report, verify_source=src_kwargs),
        }
        combined_triples.extend(kg["triples"])
        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "description_id": report["description_id"],
                "description_digest": report["description_digest"],
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "complete_elicited": report["complete_elicited"],
                "empty_candidates": report["empty_candidates"],
                "stale_elicitation": report["stale_elicitation"],
                "concept_status_counts": report["concept_status_counts"],
                "adopted_terms": report["adopted_terms"],
                "candidate_terms_unpicked": report["candidate_terms_unpicked"],
                "ambiguous_queue_ids": report["ambiguous_queue_ids"],
                "unmatched_concept_ids": report["unmatched_concept_ids"],
                "unknown_concept_ids": report["unknown_concept_ids"],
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
        "schema": VOCABULARY_ELICITATION_FACET_SCHEMA,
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
            "schema": "vocabulary_elicitation.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_vocabulary_elicitation_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for vocabulary elicitation."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Vocabulary-elicitation manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="vocabulary_elicitation")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_vocabulary_elicitation_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="vocabulary_elicitation_manifest",
        facets={"vocabulary_elicitation": {"schema": VOCABULARY_ELICITATION_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "run_id": c["run_id"],
            "surface": c["surface"],
            "description_id": c["description_id"],
            "verdict": c["verdict"],
            "claim_blocked": c["claim_blocked"],
            "partial": c["partial"],
            "complete_elicited": c["complete_elicited"],
            "empty_candidates": c["empty_candidates"],
            "stale_elicitation": c["stale_elicitation"],
            "adopted_concept_count": c["denominator"]["adopted_concept_count"],
            "candidate_concept_count": c["denominator"]["candidate_concept_count"],
            "unresolved_ambiguous_count": c["denominator"]["unresolved_ambiguous_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": VOCABULARY_ELICITATION_REPORT_SCHEMA,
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
