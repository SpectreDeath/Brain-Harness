"""Runtime-governor core seam for Strata #6 monotonic anti-replay sequence guard.

Wires two live offline sync-state surfaces:
1. ``knowledge_image_mount`` — monotonic sequence gating on mounted knowledge image manifests.
2. ``residency_profile`` — monotonic sequence gating on synced residency profile artifacts.

De-scoped (unwired) surfaces: ``live_drive_notes_sync``,
``live_fleet_registry_sync``, ``live_signed_remote_feed``.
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
if (_REPO_ROOT / "_compose" / "sync_sequence.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.sync_sequence import (  # noqa: E402
    DE_SCOPED_SURFACES,
    SYNC_SEQUENCE_LIMITATIONS,
    WIRED_SURFACES,
    SyncSequenceFailure,
    evaluate_sync_sequence,
    export_sync_sequence_kg_triples,
    project_to_knowledge_image_mount_guard,
    project_to_residency_profile_guard,
    strict_loads,
)

SYNC_SEQUENCE_MANIFEST_SCHEMA = "gov_core.sync_sequence_manifest/1"
SYNC_SEQUENCE_FACET_SCHEMA = "gov_core.sync_sequence/1"
SYNC_SEQUENCE_PIPELINE_REPORT_SCHEMA = "gov_core.sync_sequence_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "fleet_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "channel",
        "surface",
        "capability_id",
        "prior_state",
        "artifacts",
        "rollback_requests",
        "rebootstrap_declared",
        "rebootstrap_reason",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SyncSequenceFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_sync_sequence_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case sync-sequence manifest across wired surfaces and emit source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise SyncSequenceFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in sync-sequence manifest: {unknown_manifest}")
    if manifest.get("schema") != SYNC_SEQUENCE_MANIFEST_SCHEMA:
        raise SyncSequenceFailure("invalid_manifest_schema", f"schema must be {SYNC_SEQUENCE_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise SyncSequenceFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise SyncSequenceFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise SyncSequenceFailure("missing_as_of_utc", "manifest requires as_of_utc")
    if "fleet_id" in manifest and manifest["fleet_id"] is not None:
        fleet_id = _require_strict_str(manifest["fleet_id"], "manifest.fleet_id")
    else:
        fleet_id = "fleet-gov-1"
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SyncSequenceFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_case_ids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise SyncSequenceFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise SyncSequenceFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "case_id" not in c:
            raise SyncSequenceFailure("invalid_case", f"cases[{idx}] missing case_id")
        cid = _require_strict_str(c["case_id"], f"cases[{idx}].case_id")
        if cid in seen_case_ids:
            raise SyncSequenceFailure("duplicate_case_id", f"Duplicate case_id in manifest: {cid!r}")
        seen_case_ids.add(cid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "knowledge_image_mount"
        )
        if surface not in WIRED_SURFACES:
            raise SyncSequenceFailure("unsupported_surface", f"{cid}: unsupported surface {surface!r}")

        ch = _require_strict_str(c["channel"], f"cases[{idx}].channel") if c.get("channel") is not None else None
        cap_id = (
            _require_strict_str(c["capability_id"], f"cases[{idx}].capability_id")
            if ("capability_id" in c and c["capability_id"] is not None)
            else None
        )

        verify_source = {
            "case_id": cid,
            "channel": ch,
            "surface": surface,
            "fleet_id": fleet_id,
            "capability_id": cap_id,
            "as_of_utc": eff_as_of,
            "prior_state": c.get("prior_state"),
            "artifacts": c.get("artifacts"),
            "rollback_requests": c.get("rollback_requests"),
            "rebootstrap_declared": c.get("rebootstrap_declared", False),
            "rebootstrap_reason": c.get("rebootstrap_reason"),
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_sync_sequence(**verify_source)
        kg_obj = export_sync_sequence_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "case_id": cid,
                "channel": report["channel"],
                "surface": surface,
                "verdict": report["verdict"],
                "reasons": report["reasons"],
                "contradictions": report["contradictions"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "record_count": report["record_count"],
                "accepted_count": report["accepted_count"],
                "bootstrapped_count": report["bootstrapped_count"],
                "rollback_count": report["rollback_count"],
                "refused_replay_count": report["refused_replay_count"],
                "refused_downgrade_count": report["refused_downgrade_count"],
                "refused_stale_count": report["refused_stale_count"],
                "conflict_count": report["conflict_count"],
                "refused_rollback_count": report["refused_rollback_count"],
                "unknown_count": report["unknown_count"],
                "rollback_receipts": report["rollback_receipts"],
                "resulting_state": report["resulting_state"],
                "knowledge_image_mount_projection": project_to_knowledge_image_mount_guard(report),
                "residency_profile_projection": project_to_residency_profile_guard(report),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": SYNC_SEQUENCE_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SYNC_SEQUENCE_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="sync_sequence",
        facets={
            "sync_sequence": make_facet(
                "sync_sequence",
                facet_data,
                coverage=CoverageDeclaration(scope="sync_sequence", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("sync_sequence", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Monotonic anti-replay sequence guard evaluations across knowledge_image_mount and residency_profile (Strata #6)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": SYNC_SEQUENCE_PIPELINE_REPORT_SCHEMA,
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


def run_sync_sequence_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_sync_sequence_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_sync_sequence_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, SyncSequenceFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_sync_sequence_manifest", path=str(mp)) from exc
