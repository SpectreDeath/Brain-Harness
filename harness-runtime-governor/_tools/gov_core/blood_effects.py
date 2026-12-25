"""Thin pure-stdlib adapter exposing `_compose.blood_effects` through `gov_core`."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from .envelope import (
    CoverageDeclaration,
    FacetAvailability,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "blood_effects.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.blood_effects import (  # noqa: E402
    BLOOD_EFFECTS_LIMITATIONS,
    BLOOD_EFFECTS_MANIFEST_SCHEMA,
    BLOOD_EFFECTS_RECEIPT_SCHEMA,
    BLOOD_EFFECTS_REPORT_SCHEMA,
    PROPERTY_GATE_SCHEMA,
    REPLAY_TOKEN_SCHEMA,
    BloodEffectsFailure,
    evaluate_blood_effects_manifest,
    verify_blood_effects_receipt,
    verify_replay_token,
)

BLOOD_EFFECTS_FACET_SCHEMA = "gov_core.blood_effects/1"


def _map_blood_failure(exc: BloodEffectsFailure, *, operation: str, path: Path | str | None = None) -> TargetFailure:
    kind_map = {
        "undeclared_effect": "access",
        "undeclared_failure": "access",
        "missing_handler": "access",
        "fake_leak_to_prod": "access",
        "duplicate_step_id": "conflict",
        "forged_replay": "integrity",
        "integrity": "integrity",
        "malformed": "malformed",
        "selection": "selection",
    }
    return TargetFailure(
        kind_map.get(exc.failure_kind, "malformed"),
        exc.reason,
        operation=operation,
        path=path,
        integrity_check=exc.integrity_check,
    )


def evaluate_blood_effects(
    manifest: dict[str, Any],
    *,
    surface_override: str | None = None,
    source_label: str = "<memory>",
) -> dict[str, Any]:
    """Evaluate a blood-effects manifest and wrap the result in a sealed `gov_core.envelope/1`."""
    try:
        report = evaluate_blood_effects_manifest(manifest, surface_override=surface_override)
        verify_blood_effects_receipt(report["receipt"])
        for tok in report["replay_tokens"]:
            verify_replay_token(tok, receipt=report["receipt"], require_receipt=True)
    except BloodEffectsFailure as exc:
        raise _map_blood_failure(exc, operation="evaluate_blood_effects", path=source_label) from exc

    step_count = int(report["effects_audit"]["step_count"])
    pg = report.get("property_gate")
    prop_count = int(pg["property_count"]) if isinstance(pg, dict) else 0
    total_items = step_count + prop_count

    cov = CoverageDeclaration(
        scope="blood_effects",
        status="unknown" if total_items == 0 else "partial",
        truncated=False,
        omitted_count=len(report["effects_audit"]["unknown_fails_steps"]),
    )
    facet_data = {
        "schema": BLOOD_EFFECTS_FACET_SCHEMA,
        **report,
    }
    sigs = [
        make_signature(
            "blood_effects",
            f"status={report['status']},surface={report['surface']},used_fakes={report['used_fakes']},prod_eligible={report['prod_eligible']}",
            {
                "step_count": step_count,
                "property_count": prop_count,
                "replay_token_count": len(report["replay_tokens"]),
                "fails_coverage_status": report["effects_audit"]["fails_coverage_status"],
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=source_label,
        detected_kind="blood_effects_report",
        facets={
            "blood_effects": make_facet(
                "blood_effects",
                facet_data,
                availability=FacetAvailability(True),
                coverage=cov,
                item_count=total_items,
            )
        },
        signatures=sigs,
        limitations=list(BLOOD_EFFECTS_LIMITATIONS),
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(facet_data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)),
    )


def run_blood_effects_manifest(
    manifest_path: str | Path,
    *,
    surface_override: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read a blood-effects manifest JSON, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`."""
    b = budgets or Budgets()
    mp = Path(manifest_path).resolve()
    raw = bounded_read_bytes(mp, b.max_bytes, operation="blood_effects_manifest_read")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"Invalid blood-effects manifest JSON: {exc}", operation="run_blood_effects_manifest", path=mp) from exc

    env = evaluate_blood_effects(
        manifest,
        surface_override=surface_override,
        source_label=sanitize_path(mp),
    )
    data = env["facets"]["blood_effects"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Blood-effects checker, boundary fake swap, and property-test gate report")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": BLOOD_EFFECTS_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "surface": data["surface"],
        "used_fakes": data["used_fakes"],
        "fake_services": data["fake_services"],
        "prod_eligible": data["prod_eligible"],
        "status": data["status"],
        "absence_claimable": False,
        "effects_audit": data["effects_audit"],
        "boundary_summary": data["boundary_summary"],
        "property_gate": data["property_gate"],
        "receipt": data["receipt"],
        "replay_tokens": data["replay_tokens"],
        "limitations": list(BLOOD_EFFECTS_LIMITATIONS),
        "kg_triples_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }


def verify_replay_token_file(
    token_path: str | Path,
    *,
    receipt_path: str | Path,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a replay token JSON file against a sealed receipt JSON (or full blood-effects report JSON)."""
    b = budgets or Budgets()
    tp = Path(token_path).resolve()
    rp = Path(receipt_path).resolve()
    try:
        token = json.loads(bounded_read_bytes(tp, b.max_bytes, operation="verify_replay_token_read").decode("utf-8"))
        receipt_doc = json.loads(bounded_read_bytes(rp, b.max_bytes, operation="verify_replay_receipt_read").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"Invalid replay token or receipt JSON: {exc}", operation="verify_replay_token_file", path=tp) from exc
    eff_receipt = receipt_doc["receipt"] if isinstance(receipt_doc, dict) and isinstance(receipt_doc.get("receipt"), dict) else receipt_doc
    try:
        return verify_replay_token(token, receipt=eff_receipt, require_receipt=True)
    except BloodEffectsFailure as exc:
        raise _map_blood_failure(exc, operation="verify_replay_token_file", path=tp) from exc


__all__ = [
    "BLOOD_EFFECTS_FACET_SCHEMA",
    "BLOOD_EFFECTS_LIMITATIONS",
    "BLOOD_EFFECTS_MANIFEST_SCHEMA",
    "BLOOD_EFFECTS_RECEIPT_SCHEMA",
    "BLOOD_EFFECTS_REPORT_SCHEMA",
    "PROPERTY_GATE_SCHEMA",
    "REPLAY_TOKEN_SCHEMA",
    "evaluate_blood_effects",
    "run_blood_effects_manifest",
    "verify_replay_token_file",
]
