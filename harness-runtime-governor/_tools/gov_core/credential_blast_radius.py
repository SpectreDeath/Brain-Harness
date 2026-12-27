"""Runtime-governor core seam for t3os #2 credential blast-radius and revocation ledger.

Wires three live offline governance surfaces:
1. ``confinement`` — rejects passwordless-sudo/shared-user sandbox claims (``passwordless_sudo_allowed: false``).
2. ``injection_shield`` — attaches deterministic injection consequence statements per environment.
3. ``policy_compile`` — enforces strict policy floors (``unknown_scope_is_narrow: false``).

De-scoped (unwired) surfaces: ``live_keychain_reader``,
``live_oauth_token_revoker``, ``live_cloud_iam_scanner``,
``live_password_manager_bridge``.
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
if (_REPO_ROOT / "_compose" / "credential_blast_radius.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.credential_blast_radius import (  # noqa: E402
    CREDENTIAL_BLAST_RADIUS_LIMITATIONS,
    DE_SCOPED_SURFACES,
    WIRED_SURFACES,
    CredentialBlastRadiusFailure,
    evaluate_credential_blast_radius,
    export_credential_blast_radius_kg_triples,
    project_to_confinement,
    project_to_injection_shield,
    project_to_policy_compile,
    strict_loads,
)

CREDENTIAL_BLAST_RADIUS_MANIFEST_SCHEMA = "gov_core.credential_blast_radius_manifest/1"
CREDENTIAL_BLAST_RADIUS_FACET_SCHEMA = "gov_core.credential_blast_radius/1"
CREDENTIAL_BLAST_RADIUS_PIPELINE_REPORT_SCHEMA = "gov_core.credential_blast_radius_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "env_id",
        "env_posture",
        "credentials",
        "absence_probe",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise CredentialBlastRadiusFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_credential_blast_radius_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case credential blast-radius manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise CredentialBlastRadiusFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise CredentialBlastRadiusFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != CREDENTIAL_BLAST_RADIUS_MANIFEST_SCHEMA:
        raise CredentialBlastRadiusFailure("invalid_manifest_schema", f"schema must be {CREDENTIAL_BLAST_RADIUS_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise CredentialBlastRadiusFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise CredentialBlastRadiusFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise CredentialBlastRadiusFailure("missing_as_of_utc", "manifest requires as_of_utc")
    fleet_id = (
        _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
        if ("fleet_id" in manifest and manifest["fleet_id"] is not None)
        else "fleet-gov-1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise CredentialBlastRadiusFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise CredentialBlastRadiusFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise CredentialBlastRadiusFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise CredentialBlastRadiusFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise CredentialBlastRadiusFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "confinement"
        )
        if surface not in WIRED_SURFACES:
            raise CredentialBlastRadiusFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "env_id": c.get("env_id"),
            "env_posture": c.get("env_posture", "isolated_user"),
            "fleet_id": fleet_id,
            "credentials": c.get("credentials"),
            "absence_probe": c.get("absence_probe"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_credential_blast_radius(**verify_source)
        kg_obj = export_credential_blast_radius_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "env_id": report["env_id"],
                "env_posture": report["env_posture"],
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "blast_radius_elevated": report["blast_radius_elevated"],
                "revocation_ready": report["revocation_ready"],
                "secret_value_detected": report["secret_value_detected"],
                "passwordless_sudo_rejected": report["passwordless_sudo_rejected"],
                "fleet_wide_verified": False,
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "loss_checklist": report["loss_checklist"],
                "injection_consequence": report["injection_consequence"],
                "confinement_projection": project_to_confinement(report, verify_source=verify_source),
                "injection_shield_projection": project_to_injection_shield(report, verify_source=verify_source),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": CREDENTIAL_BLAST_RADIUS_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(CREDENTIAL_BLAST_RADIUS_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="credential_blast_radius",
        facets={
            "credential_blast_radius": make_facet(
                "credential_blast_radius",
                facet_data,
                coverage=CoverageDeclaration(scope="credential_blast_radius", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("credential_blast_radius", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Credential blast-radius and revocation ledger across confinement, injection_shield, and policy_compile (t3os #2)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": CREDENTIAL_BLAST_RADIUS_PIPELINE_REPORT_SCHEMA,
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


def run_credential_blast_radius_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_credential_blast_radius_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_credential_blast_radius_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, CredentialBlastRadiusFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_credential_blast_radius_manifest", path=str(mp)) from exc
