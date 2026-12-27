"""Runtime-governor core seam for t3os #7 known-catch doctor and redacted diagnostic bundle.

Wires three live offline governance surfaces:
1. ``steering_inbox`` — surfaces unmatched symptoms, open catches, declared warn-normal caveats, stale registry warnings, and share-request state.
2. ``policy_compile`` — enforces read-only doctor policy floors, max registry age, mutating-check refusals, and advice-only catch detection.
3. ``confinement`` — gates diagnostic bundle export on verified redaction, full-bundle-shown digest-bound consent, and local copy retention.

De-scoped (unwired) surfaces: ``live_system_doctor_probe``,
``live_feedback_uploader``, ``live_hardware_test_runner``,
``live_log_collector``.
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
if (_REPO_ROOT / "_compose" / "known_catch_doctor.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.known_catch_doctor import (  # noqa: E402
    DE_SCOPED_SURFACES,
    KNOWN_CATCH_DOCTOR_LIMITATIONS,
    WIRED_SURFACES,
    KnownCatchDoctorFailure,
    evaluate_known_catch_doctor,
    export_known_catch_doctor_kg_triples,
    project_to_confinement,
    project_to_policy_compile,
    project_to_steering_inbox,
    strict_loads,
)

KNOWN_CATCH_DOCTOR_MANIFEST_SCHEMA = "gov_core.known_catch_doctor_manifest/1"
KNOWN_CATCH_DOCTOR_FACET_SCHEMA = "gov_core.known_catch_doctor/1"
KNOWN_CATCH_DOCTOR_PIPELINE_REPORT_SCHEMA = "gov_core.known_catch_doctor_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "catches",
        "checks",
        "observed_symptoms",
        "bundle",
        "share_consent",
        "share_requested",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise KnownCatchDoctorFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_known_catch_doctor_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case known-catch doctor manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise KnownCatchDoctorFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != KNOWN_CATCH_DOCTOR_MANIFEST_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_manifest_schema", f"schema must be {KNOWN_CATCH_DOCTOR_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise KnownCatchDoctorFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise KnownCatchDoctorFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise KnownCatchDoctorFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "node-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise KnownCatchDoctorFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise KnownCatchDoctorFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise KnownCatchDoctorFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise KnownCatchDoctorFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "steering_inbox"
        )
        if surface not in WIRED_SURFACES:
            raise KnownCatchDoctorFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        share_req = c.get("share_requested", False)
        if not isinstance(share_req, bool):
            raise KnownCatchDoctorFailure("type_error", f"cases[{idx}].share_requested must be strict bool")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "node_id": node_id,
            "catches": c.get("catches"),
            "checks": c.get("checks"),
            "observed_symptoms": c.get("observed_symptoms"),
            "bundle": c.get("bundle"),
            "share_consent": c.get("share_consent"),
            "share_requested": share_req,
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_known_catch_doctor(**verify_source)
        kg_obj = export_known_catch_doctor_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "status_freshness": report["status_freshness"],
                "is_stale": report["is_stale"],
                "registry_stale": report["registry_stale"],
                "doctor_read_only_verified": report["doctor_read_only_verified"],
                "bundle_present": report["bundle_present"],
                "bundle_redaction_verified": report["bundle_redaction_verified"],
                "bundle_enumerated_fields": report["bundle_enumerated_fields"],
                "bundle_redacted_field_count": report["bundle_redacted_field_count"],
                "share_requested": report["share_requested"],
                "share_allowed": report["share_allowed"],
                "local_copy_retained": report["local_copy_retained"],
                "fleet_wide_verified": False,
                "refusals": report["refusals"],
                "contradictions": report["contradictions"],
                "caveats": report["caveats"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "check_audits": report["check_audits"],
                "catch_audits": report["catch_audits"],
                "symptom_lookups": report["symptom_lookups"],
                "steering_inbox_projection": project_to_steering_inbox(report, verify_source=verify_source),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=verify_source),
                "confinement_projection": project_to_confinement(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": KNOWN_CATCH_DOCTOR_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(KNOWN_CATCH_DOCTOR_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="known_catch_doctor",
        facets={
            "known_catch_doctor": make_facet(
                "known_catch_doctor",
                facet_data,
                coverage=CoverageDeclaration(scope="known_catch_doctor", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("known_catch_doctor", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Known-catch doctor and redacted diagnostic bundle across steering_inbox, policy_compile, and confinement (t3os #7)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": KNOWN_CATCH_DOCTOR_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_known_catch_doctor_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_known_catch_doctor_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_known_catch_doctor_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, KnownCatchDoctorFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_known_catch_doctor_manifest", path=str(mp)) from exc
