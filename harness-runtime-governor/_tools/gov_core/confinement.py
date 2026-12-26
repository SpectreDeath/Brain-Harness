"""Runtime-governor core seam for confinement profiles, probe-from-inside verification, workspace & blood-effects checks (Trend2 #6)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "confinement.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.confinement import (  # noqa: E402
    CONFINEMENT_LIMITATIONS,
    PLATFORM_ENFORCEMENT_MATRIX,
    ConfinementFailure,
    build_confinement_profile,
    cross_check_blood_effects,
    evaluate_confinement_profile,
    export_confinement_kg_triples,
    run_confinement_probes,
    verify_confinement_verdict,
    verify_probe_binding,
)

CONFINEMENT_MANIFEST_SCHEMA = "gov_core.confinement_manifest/1"
CONFINEMENT_FACET_SCHEMA = "gov_core.confinement/1"
CONFINEMENT_PIPELINE_REPORT_SCHEMA = "gov_core.confinement_pipeline_report/1"


def attach_confinement_to_workspace_receipt(
    workspace_receipt: Mapping[str, Any],
    verdict: Mapping[str, Any],
    probe_report: Mapping[str, Any],
) -> dict[str, Any]:
    """Attach confinement profile + probe verdict metadata to an isolated workspace receipt WITHOUT upgrading sandbox claims."""
    if not isinstance(workspace_receipt, Mapping):
        raise ConfinementFailure("type_error", "workspace_receipt must be an object")
    out = dict(workspace_receipt)
    # Isolated copy-and-sync workspace is NEVER a security sandbox regardless of attached profile/probes!
    out["confinement_attachment"] = {
        "profile_id": verdict.get("profile_id"),
        "profile_digest": verdict.get("profile_digest"),
        "verdict_seal": verdict.get("verdict_seal"),
        "probe_seal": probe_report.get("probe_seal"),
        "os_enforcement_status": verdict.get("os_enforcement_status"),
        "probe_verdict": probe_report.get("probe_verdict"),
        "overall_verdict": probe_report.get("overall_verdict"),
        "workspace_is_not_sandbox": True,
        "absence_claimable": False,
    }
    return out


def evaluate_confinement_manifest(
    manifest: dict[str, Any],
    *,
    platform_key: str | None = None,
) -> dict[str, Any]:
    """Evaluate a confinement manifest across honest, leaky, deny-all, invalid, and label-mismatch cases."""
    if not isinstance(manifest, dict):
        raise ConfinementFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != CONFINEMENT_MANIFEST_SCHEMA:
        raise ConfinementFailure("invalid_manifest_schema", f"schema must be {CONFINEMENT_MANIFEST_SCHEMA!r}")
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise ConfinementFailure("missing_case_id", "manifest missing required case_id")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ConfinementFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []

    for c in cases:
        if not isinstance(c, dict) or not str(c.get("case_id") or "").strip():
            raise ConfinementFailure("invalid_case", "each case must be an object with case_id")
        cid = str(c["case_id"]).strip()
        backend_kind = str(c.get("backend_kind") or "declared_profile_checker")
        expect_err = bool(c.get("expect_hard_error", False))

        if expect_err:
            try:
                build_confinement_profile(c["profile"], platform_key=platform_key, resolve_existing_symlinks=False)
            except ConfinementFailure as exc:
                entry = {
                    "case_id": cid,
                    "backend_kind": backend_kind,
                    "status": "refused_invalid_profile",
                    "error_code": exc.code,
                    "fallback_used": False,
                    "absence_claimable": False,
                }
                case_results.append(entry)
                combined_triples.append(
                    {
                        "subject": f"conf:{cid}",
                        "predicate": "confinement_case_status",
                        "object": "refused_invalid_profile",
                        "provenance": cid,
                        "inferred": False,
                    }
                )
                continue
            raise ConfinementFailure("expected_hard_error_missed", f"Case {cid!r} expected hard error on invalid profile")

        profile = build_confinement_profile(c["profile"], platform_key=platform_key, resolve_existing_symlinks=False)
        verdict = evaluate_confinement_profile(profile, platform_key=platform_key)
        verify_confinement_verdict(verdict, profile)

        backend = (lambda _p, _q: True) if backend_kind == "leaky_fixture_backend" else None
        probe_report = run_confinement_probes(
            profile,
            c.get("probes") or [],
            backend=backend,
            backend_kind=backend_kind,
            platform_key=platform_key,
        )
        verify_probe_binding(probe_report, profile)

        blood_check = None
        if isinstance(c.get("declared_services"), list):
            blood_check = cross_check_blood_effects(profile, c["declared_services"])

        kg_obj = export_confinement_kg_triples(verdict, probe_report=probe_report)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "profile_id": profile["profile_id"],
                "profile_digest": profile["profile_digest"],
                "backend_kind": backend_kind,
                "status": "evaluated",
                "effective_capabilities": verdict["effective_capabilities"],
                "posture_from_shape": verdict["posture_from_shape"],
                "label_contradicts_shape": verdict["label_contradicts_shape"],
                "confinement_status": verdict["confinement_status"],
                "os_enforcement_status": verdict["os_enforcement_status"],
                "profile_verdict": verdict["profile_verdict"],
                "probe_verdict": probe_report["probe_verdict"],
                "overall_verdict": probe_report["overall_verdict"],
                "probe_count": probe_report["probe_count"],
                "must_fail_breach_count": probe_report["must_fail_breach_count"],
                "ungraded_count": probe_report["ungraded_count"],
                "blood_effects_check": blood_check,
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": CONFINEMENT_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "platform_matrix": PLATFORM_ENFORCEMENT_MATRIX,
        "limitations": list(CONFINEMENT_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="confinement",
        facets={
            "confinement": make_facet(
                "confinement",
                facet_data,
                # Stdlib-only mode has no OS-primitive backend: coverage is partial so absence_claimable stays False.
                coverage=CoverageDeclaration(scope="confinement", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("confinement", case_id, {"case_count": len(case_results)})],
        source_mode="offline_capture",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle([env], case_id=case_id, notes="Confinement profile & probe-from-inside suite (Trend2 #6)")
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": CONFINEMENT_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_confinement_manifest(
    manifest_path: str | Path,
    *,
    platform_key: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_confinement_manifest")
    try:
        return evaluate_confinement_manifest(manifest, platform_key=platform_key)
    except ConfinementFailure as exc:
        raise TargetFailure("malformed", str(exc), operation="run_confinement_manifest", path=str(mp)) from exc
