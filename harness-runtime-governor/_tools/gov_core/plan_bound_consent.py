"""Runtime-governor core seam for t3os #1 plan-bound consent for irreversible actions.

Wires three live offline governance surfaces:
1. ``approval_store`` — Human Approval Inbox binding (``blanket_irreversible_allowed: false``, ``self_approval_allowed: false``).
2. ``preflight_plan`` — pre-execution refusal gate over target identity digests (``pre_execution_refused``).
3. ``policy_compile`` — strict policy floor projection (``unknown_action_is_reversible: false``).

De-scoped (unwired) surfaces: ``live_disk_partitioner``,
``live_credential_keychain``, ``live_cloud_iam_mutator``,
``live_os_installer``.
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
if (_REPO_ROOT / "_compose" / "plan_bound_consent.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.plan_bound_consent import (  # noqa: E402
    DE_SCOPED_SURFACES,
    PLAN_BOUND_CONSENT_LIMITATIONS,
    WIRED_SURFACES,
    PlanBoundConsentFailure,
    evaluate_plan_consent,
    export_plan_consent_kg_triples,
    project_to_approval_store,
    project_to_policy_compile,
    project_to_preflight_plan,
    strict_loads,
)

PLAN_BOUND_CONSENT_MANIFEST_SCHEMA = "gov_core.plan_bound_consent_manifest/1"
PLAN_BOUND_CONSENT_FACET_SCHEMA = "gov_core.plan_bound_consent/1"
PLAN_BOUND_CONSENT_PIPELINE_REPORT_SCHEMA = "gov_core.plan_bound_consent_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "plan",
        "consent",
        "requested_actions",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise PlanBoundConsentFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_plan_bound_consent_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case plan-bound consent manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise PlanBoundConsentFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in plan-bound-consent manifest: {unknown_manifest}")
    if manifest.get("schema") != PLAN_BOUND_CONSENT_MANIFEST_SCHEMA:
        raise PlanBoundConsentFailure("invalid_manifest_schema", f"schema must be {PLAN_BOUND_CONSENT_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise PlanBoundConsentFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise PlanBoundConsentFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise PlanBoundConsentFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise PlanBoundConsentFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise PlanBoundConsentFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise PlanBoundConsentFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise PlanBoundConsentFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "approval_store"
        )
        if surface not in WIRED_SURFACES:
            raise PlanBoundConsentFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "fleet_id": fleet_id,
            "plan": c.get("plan"),
            "consent": c.get("consent"),
            "requested_actions": c.get("requested_actions"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_plan_consent(**verify_source)
        kg_src = verify_source if (c.get("plan") is not None or c.get("consent") is not None or c.get("requested_actions") is not None) else None
        kg_obj = export_plan_consent_kg_triples(report, verify_source=kg_src)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "plan_id": report["plan_id"],
                "plan_digest": report["plan_digest"],
                "consent_id": report["consent_id"],
                "verdict": report["verdict"],
                "proceed_allowed": report["proceed_allowed"],
                "consent_required": report["consent_required"],
                "claim_blocked": report["claim_blocked"],
                "secret_value_detected": report["secret_value_detected"],
                "fleet_wide_verified": False,
                "refusals": report["refusals"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "approval_store_projection": project_to_approval_store(report, verify_source=kg_src),
                "preflight_plan_projection": project_to_preflight_plan(report, verify_source=kg_src),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=kg_src),
                "evaluation_seal": report["evaluation_seal"],
                "plan_parsed_never_executed": True,
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": PLAN_BOUND_CONSENT_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PLAN_BOUND_CONSENT_LIMITATIONS),
        "plan_parsed_never_executed": True,
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="plan_bound_consent",
        facets={
            "plan_bound_consent": make_facet(
                "plan_bound_consent",
                facet_data,
                coverage=CoverageDeclaration(scope="plan_bound_consent", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("plan_bound_consent", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Plan-bound consent for irreversible and account-touching actions across approval_store, preflight_plan, and policy_compile (t3os #1)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": PLAN_BOUND_CONSENT_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "plan_parsed_never_executed": True,
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_plan_bound_consent_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_plan_bound_consent_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_plan_bound_consent_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, PlanBoundConsentFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_plan_bound_consent_manifest", path=str(mp)) from exc
