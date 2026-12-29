"""Portal-Hub core seam for Onto #3 ladder rung honesty (glossary to guardrail).

Wires three existing offline surfaces:
1. ``portal_hub`` — tracks rung promotion verification, gap counts, and enforced check counts.
2. ``model_gateway`` — mandates demotion notices, gap notices, and quarantine on unverified/blocked states.
3. ``policy_compile`` — enforces policy hash/floors, tracks unenforced checks, unbound instances, and secret-shaped content hits.

De-scoped live surfaces (unwired, pending separate bounds decision):
``live_ontology_reasoner_engine``, ``live_shacl_sparql_validator``,
``live_kg_store_connector``, ``live_guardrail_runtime_enforcer``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import make_envelope
from .io_guard import Budgets, TargetFailure, canonical_json, sha256_hex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "ladder_rung_honesty.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.ladder_rung_honesty import (  # noqa: E402
    DE_SCOPED_SURFACES,
    DETECTOR_LIMITATIONS,
    WIRED_SURFACES,
    LadderRungFailure,
    evaluate_ladder_rung_honesty,
    export_ladder_rung_kg_triples,
    project_to_model_gateway,
    project_to_policy_compile,
    project_to_portal_hub,
    strict_loads,
)

LADDER_RUNG_MANIFEST_SCHEMA = "portal_core.ladder_rung_manifest/1"
LADDER_RUNG_FACET_SCHEMA = "portal_core.ladder_rung/1"
LADDER_RUNG_REPORT_SCHEMA = "portal_core.ladder_rung_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "ontology_record_kind",
        "claimed_rung",
        "previous_rung",
        "rule_ids",
        "inventory",
        "reference_inventory",
        "terms",
        "synonyms",
        "taxonomy_relations",
        "typed_properties",
        "constraints",
        "instances",
        "provenance_records",
        "guardrail_checks",
        "policy",
        "reference_policy",
        "declared_label",
        "declared_scope",
        "no_gaps_claimed",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise LadderRungFailure("type_error", f"{field} must be a non-empty strict str")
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


def evaluate_ladder_rung_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case ladder rung honesty manifest with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise LadderRungFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise LadderRungFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != LADDER_RUNG_MANIFEST_SCHEMA:
        raise LadderRungFailure(
            "invalid_manifest_schema", f"schema must be {LADDER_RUNG_MANIFEST_SCHEMA!r}"
        )
    if "case_id" not in manifest:
        raise LadderRungFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise LadderRungFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise LadderRungFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "repo-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise LadderRungFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise LadderRungFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise LadderRungFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise LadderRungFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise LadderRungFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "portal_hub"
        )
        if surface not in WIRED_SURFACES:
            raise LadderRungFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        src_kwargs: dict[str, Any] = {
            "run_id": rid,
            "as_of_utc": eff_as_of,
            "ontology_record_kind": c.get("ontology_record_kind", "ontology_data"),
            "claimed_rung": c.get("claimed_rung"),
            "previous_rung": c.get("previous_rung"),
            "rule_ids": c.get("rule_ids"),
            "inventory": c.get("inventory"),
            "reference_inventory": c.get("reference_inventory"),
            "terms": c.get("terms"),
            "synonyms": c.get("synonyms"),
            "taxonomy_relations": c.get("taxonomy_relations"),
            "typed_properties": c.get("typed_properties"),
            "constraints": c.get("constraints"),
            "instances": c.get("instances"),
            "provenance_records": c.get("provenance_records"),
            "guardrail_checks": c.get("guardrail_checks"),
            "policy": c.get("policy"),
            "reference_policy": c.get("reference_policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
            "no_gaps_claimed": c.get("no_gaps_claimed", False),
        }
        report = evaluate_ladder_rung_honesty(**src_kwargs)
        kg = export_ladder_rung_kg_triples(report, verify_source=src_kwargs)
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
                "verdict": report["verdict"],
                "actual_rung": report["actual_rung"],
                "claimed_rung": report["claimed_rung"],
                "demoted": report["demoted"],
                "gap_ids": report["gap_ids"],
                "unenforced_check_ids": report["unenforced_check_ids"],
                "unbound_instance_ids": report["unbound_instance_ids"],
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
    rung_counts: dict[str, int] = {}
    for res in case_results:
        v = res["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        rg = res["actual_rung"]
        rung_counts[rg] = rung_counts.get(rg, 0) + 1

    return {
        "schema": LADDER_RUNG_FACET_SCHEMA,
        "case_id": case_id,
        "as_of_utc": eff_as_of,
        "node_id": node_id,
        "case_count": len(case_results),
        "verdict_counts": verdict_counts,
        "actual_rung_counts": rung_counts,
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
            "schema": "ladder_rung.kg_triples/1",
            "case_id": case_id,
            "triple_count": len(combined_triples),
            "triples": combined_triples,
            "export_verification": "source_rederived",
            "absence_claimable": False,
        },
    }


def run_ladder_rung_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    detail: str = "summary",
) -> dict[str, Any]:
    """Read, strictly parse, evaluate, bundle, and return pipeline_report/1 for ladder rung honesty."""
    budgets = Budgets()
    p = Path(manifest_path)
    if not p.is_file():
        raise FileNotFoundError(f"Ladder-rung manifest not found: {p}")
    raw_text = p.read_text(encoding="utf-8")
    if len(raw_text.encode("utf-8")) > budgets.max_bytes:
        raise TargetFailure("selection", "Manifest exceeds budget", operation="ladder_rung_honesty")
    manifest = strict_loads(raw_text)
    evaluated = evaluate_ladder_rung_manifest(manifest, as_of_utc=as_of_utc)
    env = make_envelope(
        target_path=str(p.as_posix()),
        detected_kind="ladder_rung_manifest",
        facets={"ladder_rung_honesty": {"schema": LADDER_RUNG_FACET_SCHEMA, "data": evaluated}},
    )
    bundle = _pack_portal_bundle([env], case_id=evaluated["case_id"])
    summary_cases = [
        {
            "run_id": c["run_id"],
            "surface": c["surface"],
            "verdict": c["verdict"],
            "actual_rung": c["actual_rung"],
            "claimed_rung": c["claimed_rung"],
            "demoted": c["demoted"],
            "term_count": c["denominator"]["term_count"],
            "enforced_check_count": c["denominator"]["enforced_check_count"],
            "gap_count": c["denominator"]["gap_count"],
            "evaluation_seal": c["evaluation_seal"],
            "export_verification": c["export_verification"],
            "absence_claimable": False,
        }
        for c in evaluated["cases"]
    ]
    out: dict[str, Any] = {
        "schema": LADDER_RUNG_REPORT_SCHEMA,
        "harness": "harness-portal-hub",
        "case_id": evaluated["case_id"],
        "as_of_utc": evaluated["as_of_utc"],
        "detail": detail,
        "case_count": evaluated["case_count"],
        "verdict_counts": evaluated["verdict_counts"],
        "actual_rung_counts": evaluated["actual_rung_counts"],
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
