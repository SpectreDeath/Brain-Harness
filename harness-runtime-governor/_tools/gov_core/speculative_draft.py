"""Runtime-governor core seam for Strata #2 speculative draft-verify.

Wires three live offline surfaces:
1. ``step_budget_governor`` — draft steps always consume step-budget slots;
   only verified committed steps carry committed status.
2. ``budget_ledger`` — draft + verifier spend projected as debits; unknown or
   partial spend stays ``null``/``unknown``/``partial`` (never ``0``) and blocks
   savings claims.
3. ``capability_scorecard`` — per-class acceptance counts & Wilson confidence
   intervals projected to scorecard vocabulary with ``promotion_eligible=false``
   whenever cost is incomplete or acceptance fails to clear the floor.

De-scoped (unwired) surfaces: ``live_model_gateway_drafter``,
``live_mtp_head``, ``live_tool_execution_sandbox``, ``auto_prompt_lookup_daemon``.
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
if (_REPO_ROOT / "_compose" / "speculative_draft.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.speculative_draft import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SPECULATIVE_DRAFT_LIMITATIONS,
    WIRED_SURFACES,
    SpeculativeDraftFailure,
    evaluate_draft_verify,
    export_draft_verify_kg_triples,
    project_to_budget_ledger_debits,
    project_to_scorecard_summary,
    project_to_step_budget_steps,
    strict_loads,
)

SPECULATIVE_DRAFT_MANIFEST_SCHEMA = "gov_core.speculative_draft_manifest/1"
SPECULATIVE_DRAFT_FACET_SCHEMA = "gov_core.speculative_draft/1"
SPECULATIVE_DRAFT_PIPELINE_REPORT_SCHEMA = "gov_core.speculative_draft_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "surface",
        "drafts",
        "verifications",
        "repetition_observations",
        "prior_class_states",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SpeculativeDraftFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_speculative_draft_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case speculative draft-verify manifest and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SpeculativeDraftFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SpeculativeDraftFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != SPECULATIVE_DRAFT_MANIFEST_SCHEMA:
        raise SpeculativeDraftFailure("invalid_manifest_schema", f"schema must be {SPECULATIVE_DRAFT_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SpeculativeDraftFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SpeculativeDraftFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SpeculativeDraftFailure("missing_as_of_utc", "manifest requires as_of_utc")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SpeculativeDraftFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SpeculativeDraftFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SpeculativeDraftFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "case_id" not in c:
            raise SpeculativeDraftFailure("invalid_case", f"cases[{idx}] missing case_id")
        cid = _require_strict_str(c["case_id"], f"cases[{idx}].case_id")
        if cid in seen_case_ids:
            raise SpeculativeDraftFailure("duplicate_case_id", f"Duplicate case_id in manifest: {cid!r}")
        seen_case_ids.add(cid)

        surface = _require_strict_str(c["surface"], f"cases[{idx}].surface") if ("surface" in c and c["surface"] is not None) else "step_budget_governor"

        verify_source = {
            "case_id": cid,
            "surface": surface,
            "as_of_utc": eff_as_of,
            "drafts": c.get("drafts"),
            "verifications": c.get("verifications"),
            "repetition_observations": c.get("repetition_observations"),
            "prior_class_states": c.get("prior_class_states"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_draft_verify(**verify_source)
        kg_obj = export_draft_verify_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "surface": surface,
                "verdict": report["verdict"],
                "batch_count": report["batch_count"],
                "total_draft_steps": report["total_draft_steps"],
                "total_accepted_steps": report["total_accepted_steps"],
                "total_rejected_steps": report["total_rejected_steps"],
                "total_committed_steps": report["total_committed_steps"],
                "cost_status": report["cost_status"],
                "savings_claimable": report["savings_claimable"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "contradictions": report["contradictions"],
                "reasons": report["reasons"],
                "class_acceptance": report["class_acceptance"],
                "batches": report["batches"],
                "step_budget_steps": project_to_step_budget_steps(report),
                "budget_ledger_debits": project_to_budget_ledger_debits(report),
                "scorecard_projection": project_to_scorecard_summary(report),
                "evaluation_seal": report["evaluation_seal"],
                "drafter_is_claim_not_attestation": True,
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": SPECULATIVE_DRAFT_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(SPECULATIVE_DRAFT_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="speculative_draft",
        facets={
            "speculative_draft": make_facet(
                "speculative_draft",
                facet_data,
                coverage=CoverageDeclaration(scope="speculative_draft", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("speculative_draft", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Speculative draft-verify evaluations across step_budget_governor, budget_ledger, and capability_scorecard (Strata #2)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": SPECULATIVE_DRAFT_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_speculative_draft_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_speculative_draft_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_speculative_draft_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, SpeculativeDraftFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_speculative_draft_manifest", path=str(mp)) from exc
