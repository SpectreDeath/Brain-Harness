"""Thin pure-stdlib adapter exposing `_compose.injection_shield` through `gov_core`."""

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
if (_REPO_ROOT / "_compose" / "injection_shield.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.injection_shield import (  # noqa: E402
    SHIELD_ENVELOPE_SCHEMA,
    SHIELD_FRAME_SCHEMA,
    SHIELD_LIMITATIONS,
    SHIELD_MANIFEST_SCHEMA,
    SHIELD_REPORT_SCHEMA,
    ShieldFailure,
    evaluate_shield_manifest,
    scan_untrusted_text,
    verify_untrusted_envelope,
    wrap_untrusted_output,
)

INJECTION_SHIELD_FACET_SCHEMA = "gov_core.injection_shield/1"


def _map_shield_failure(exc: ShieldFailure, *, operation: str, path: Path | str | None = None) -> TargetFailure:
    kind_map = {
        "malformed": "malformed",
        "integrity": "integrity",
        "expired": "integrity",
        "selection": "selection",
        "access": "access",
    }
    return TargetFailure(
        kind_map.get(exc.failure_kind, "malformed"),
        exc.reason,
        operation=operation,
        path=path,
        integrity_check=exc.integrity_check,
    )


def evaluate_injection_shield(
    manifest: dict[str, Any],
    *,
    manifest_dir: Path | None = None,
    now_utc: str | None = None,
    source_label: str = "<memory>",
) -> dict[str, Any]:
    """Evaluate a shield manifest and wrap the result in a sealed `gov_core.envelope/1`."""
    try:
        report = evaluate_shield_manifest(manifest, manifest_dir=manifest_dir, now_utc=now_utc)
    except ShieldFailure as exc:
        raise _map_shield_failure(exc, operation="evaluate_injection_shield", path=source_label) from exc

    # Verify every emitted envelope before returning
    for env in report["envelopes"]:
        try:
            verify_untrusted_envelope(env, now_utc=report["as_of_utc"])
        except ShieldFailure as exc:
            raise _map_shield_failure(exc, operation="evaluate_injection_shield", path=source_label) from exc

    cov = CoverageDeclaration(
        scope="injection_shield",
        status="unknown" if report["item_count"] == 0 else "partial",
        truncated=report["truncated_item_count"] > 0,
        omitted_count=report["truncated_item_count"],
    )
    facet_data = {
        "schema": INJECTION_SHIELD_FACET_SCHEMA,
        **report,
    }
    sigs = [
        make_signature(
            "injection_shield",
            f"status={report['status']},flagged={report['flagged_count']},quarantined={report['quarantined_count']},unknown={report['unknown_count']}",
            {
                "item_count": report["item_count"],
                "binary_item_count": report["binary_item_count"],
                "truncated_item_count": report["truncated_item_count"],
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=source_label,
        detected_kind="injection_shield_report",
        facets={
            "injection_shield": make_facet(
                "injection_shield",
                facet_data,
                availability=FacetAvailability(True),
                coverage=cov,
                item_count=report["item_count"],
            )
        },
        signatures=sigs,
        limitations=list(SHIELD_LIMITATIONS),
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(facet_data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)),
    )


def run_injection_shield_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read a shield manifest JSON, emit envelopes, pack `gov_core.bundle/2`, and export `gov_core.kg_triples/1`."""
    b = budgets or Budgets()
    mp = Path(manifest_path).resolve()
    raw = bounded_read_bytes(mp, b.max_bytes, operation="injection_shield_manifest_read")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"Invalid injection shield manifest JSON: {exc}", operation="run_injection_shield_manifest", path=mp) from exc

    env = evaluate_injection_shield(
        manifest,
        manifest_dir=mp.parent,
        now_utc=now_utc,
        source_label=sanitize_path(mp),
    )
    data = env["facets"]["injection_shield"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Sealed untrusted-output envelopes and injection shield report")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": SHIELD_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "status": data["status"],
        "item_count": data["item_count"],
        "clean_count": data["clean_count"],
        "flagged_count": data["flagged_count"],
        "quarantined_count": data["quarantined_count"],
        "unknown_count": data["unknown_count"],
        "binary_item_count": data["binary_item_count"],
        "truncated_item_count": data["truncated_item_count"],
        "duplicate_content_groups": data["duplicate_content_groups"],
        "benign_control_metrics": data["benign_control_metrics"],
        "unknown_keys": data["unknown_keys"],
        "absence_claimable": False,
        "limitations": list(SHIELD_LIMITATIONS),
        "kg_triples_count": kg_triples["triple_count"],
        "envelopes": data["envelopes"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }


def verify_shield_envelope_file(
    envelope_path: str | Path,
    *,
    content_file: str | Path | None = None,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify a saved `compose_core.untrusted_output_envelope/1` JSON file against optional received bytes."""
    b = budgets or Budgets()
    ep = Path(envelope_path).resolve()
    raw = bounded_read_bytes(ep, b.max_bytes, operation="verify_shield_envelope")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"Invalid envelope JSON: {exc}", operation="verify_shield_envelope_file", path=ep) from exc
    rx_bytes: bytes | None = None
    if content_file is not None:
        rx_bytes = bounded_read_bytes(Path(content_file).resolve(), b.max_bytes, operation="verify_shield_content")
    try:
        return verify_untrusted_envelope(doc, received_bytes=rx_bytes, now_utc=now_utc)
    except ShieldFailure as exc:
        raise _map_shield_failure(exc, operation="verify_shield_envelope_file", path=ep) from exc


__all__ = [
    "INJECTION_SHIELD_FACET_SCHEMA",
    "SHIELD_ENVELOPE_SCHEMA",
    "SHIELD_FRAME_SCHEMA",
    "SHIELD_LIMITATIONS",
    "SHIELD_MANIFEST_SCHEMA",
    "SHIELD_REPORT_SCHEMA",
    "ShieldFailure",
    "evaluate_injection_shield",
    "evaluate_shield_manifest",
    "run_injection_shield_manifest",
    "scan_untrusted_text",
    "verify_shield_envelope_file",
    "verify_untrusted_envelope",
    "wrap_untrusted_output",
]
