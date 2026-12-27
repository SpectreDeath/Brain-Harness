"""Runtime-governor core seam for Pylibs #6 tabular schema quarantine.

Wires three live offline governance surfaces:
1. ``corpus_ingest`` — row-level quarantine gate (valid subset never presented as whole; raw invalid values never exported).
2. ``knowledge_image`` — schema version & denominator honesty (``claim_proven: false``, prior verdicts never relabelled).
3. ``budget_ledger`` — strict numeric coercion flags & missing/null/empty/duplicate cell accounting.

De-scoped (unwired) surfaces: ``live_polars_runtime``,
``live_dataframely_library``, ``live_parquet_streaming_engine``,
``live_sql_database_connector``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "tabular_quarantine.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.tabular_quarantine import (  # noqa: E402
    DE_SCOPED_SURFACES,
    TABULAR_QUARANTINE_LIMITATIONS,
    WIRED_SURFACES,
    TabularQuarantineFailure,
    evaluate_tabular_quarantine,
    export_tabular_quarantine_kg_triples,
    project_to_budget_ledger,
    project_to_corpus_ingest,
    project_to_knowledge_image,
    strict_loads,
)

TABULAR_QUARANTINE_MANIFEST_SCHEMA = "gov_core.tabular_quarantine_manifest/1"
TABULAR_QUARANTINE_FACET_SCHEMA = "gov_core.tabular_quarantine/1"
TABULAR_QUARANTINE_PIPELINE_REPORT_SCHEMA = "gov_core.tabular_quarantine_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "format_kind",
        "raw_text",
        "table_schema",
        "prior_schema",
        "prior_evaluation",
        "captured_at_utc",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise TabularQuarantineFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_tabular_quarantine_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case tabular-quarantine manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise TabularQuarantineFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise TabularQuarantineFailure("unknown_key", f"Unknown key(s) in tabular-quarantine manifest: {unknown_manifest}")
    if manifest.get("schema") != TABULAR_QUARANTINE_MANIFEST_SCHEMA:
        raise TabularQuarantineFailure("invalid_manifest_schema", f"schema must be {TABULAR_QUARANTINE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise TabularQuarantineFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise TabularQuarantineFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise TabularQuarantineFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise TabularQuarantineFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise TabularQuarantineFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise TabularQuarantineFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise TabularQuarantineFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise TabularQuarantineFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "corpus_ingest"
        )
        if surface not in WIRED_SURFACES:
            raise TabularQuarantineFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "format_kind": c.get("format_kind"),
            "raw_text": c.get("raw_text"),
            "table_schema": c.get("table_schema"),
            "prior_schema": c.get("prior_schema"),
            "prior_evaluation": c.get("prior_evaluation"),
            "captured_at_utc": c.get("captured_at_utc"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_tabular_quarantine(**verify_source)
        kg_obj = export_tabular_quarantine_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "format_kind": report["format_kind"],
                "schema_id": report["schema_id"],
                "schema_version": report["schema_version"],
                "verdict": report["verdict"],
                "partial": report["partial"],
                "complete": report["complete"],
                "claim_blocked": report["claim_blocked"],
                "valid_subset_is_whole": False,
                "quarantined_values_exported": False,
                "prior_verdict_preserved": report["prior_verdict_preserved"],
                "schema_changed_from_prior": report["schema_changed_from_prior"],
                "schema_weakened_from_prior": report["schema_weakened_from_prior"],
                "prior_verdict_relabelled": False,
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "quarantined_row_indices": report["quarantined_row_indices"],
                "unparseable_row_indices": report["unparseable_row_indices"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "corpus_ingest_projection": project_to_corpus_ingest(report, verify_source=verify_source),
                "knowledge_image_projection": project_to_knowledge_image(report, verify_source=verify_source),
                "budget_ledger_projection": project_to_budget_ledger(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": TABULAR_QUARANTINE_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(TABULAR_QUARANTINE_LIMITATIONS),
        "quarantined_values_exported": False,
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="tabular_quarantine",
        facets={
            "tabular_quarantine": make_facet(
                "tabular_quarantine",
                facet_data,
                coverage=CoverageDeclaration(scope="tabular_quarantine", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("tabular_quarantine", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Tabular schema quarantine with row-level evidence digests across corpus_ingest, knowledge_image, and budget_ledger (Pylibs #6)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "quarantined_values_exported": False,
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": TABULAR_QUARANTINE_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "quarantined_values_exported": False,
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_tabular_quarantine_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_tabular_quarantine_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_tabular_quarantine_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, TabularQuarantineFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_tabular_quarantine_manifest", path=str(mp)) from exc
