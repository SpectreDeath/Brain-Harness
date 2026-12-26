"""Knowledge Graph core seam for bi-temporal edge manifests & snapshots (Trend2 #4)."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, canonical_json, make_envelope, make_facet, sha256_hex
from .io_guard import Budgets, TargetFailure
from .kg_bundle import pack_kg_bundle

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "bitemporal.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.bitemporal import (  # noqa: E402
    BITEMPORAL_LIMITATIONS,
    BiTemporalFailure,
    add_edge,
    build_snapshot,
    export_bitemporal_kg_triples,
    independent_active_support_edges,
    invalidate_edge,
    query_as_of_known,
    query_as_of_valid,
    strict_loads,
    verify_as_of_result,
    verify_snapshot,
)

BITEMPORAL_MANIFEST_SCHEMA = "kg_core.bitemporal_manifest/1"
BITEMPORAL_FACET_SCHEMA = "kg_core.bitemporal/1"
BITEMPORAL_PIPELINE_REPORT_SCHEMA = "kg_core.bitemporal_pipeline_report/1"


def _map_failure(exc: BiTemporalFailure, *, operation: str, path: Path | None = None) -> TargetFailure:
    return TargetFailure("malformed", str(exc), operation=operation, path=str(path) if path else None)


def evaluate_bitemporal_manifest(
    manifest: dict[str, Any],
    *,
    as_of_export_utc: str | None = None,
) -> dict[str, Any]:
    """Replay declared ingest/invalidate events, evaluate dual-axis as-of queries, and verify seals."""
    if not isinstance(manifest, dict):
        raise BiTemporalFailure("invalid_manifest", "manifest must be a JSON object")
    if manifest.get("schema") != BITEMPORAL_MANIFEST_SCHEMA:
        raise BiTemporalFailure("invalid_manifest_schema", f"schema must be {BITEMPORAL_MANIFEST_SCHEMA!r}")

    snapshot_id = str(manifest.get("snapshot_id") or "bitemporal-snap-1")
    snap = build_snapshot([], snapshot_id=snapshot_id)
    event_log: list[dict[str, Any]] = []
    intermediate_snapshots: dict[str, dict[str, Any]] = {}

    for idx, ev in enumerate(manifest.get("events") or []):
        if not isinstance(ev, dict):
            raise BiTemporalFailure("invalid_event", f"events[{idx}] must be an object")
        op = ev.get("op")
        ev_label = str(ev.get("label") or f"event-{idx}")
        if op == "ingest":
            snap = add_edge(snap, ev["edge"], system_now_utc=ev.get("system_now_utc"))
            event_log.append(
                {
                    "label": ev_label,
                    "op": "ingest",
                    "edge_id": ev["edge"].get("edge_id"),
                    "edge_count": snap["edge_count"],
                    "conflict_count": snap["conflict_count"],
                    "snapshot_seal": snap["snapshot_seal"],
                }
            )
        elif op == "invalidate":
            snap = invalidate_edge(snap, ev["request"])
            event_log.append(
                {
                    "label": ev_label,
                    "op": "invalidate",
                    "edge_id": ev["request"].get("edge_id"),
                    "edge_count": snap["edge_count"],
                    "conflict_count": snap["conflict_count"],
                    "snapshot_seal": snap["snapshot_seal"],
                }
            )
        else:
            raise BiTemporalFailure("invalid_event_op", f"Unsupported event op {op!r}")
        if ev.get("capture_as"):
            intermediate_snapshots[str(ev["capture_as"])] = snap

    verify_snapshot(snap)

    query_results: dict[str, dict[str, Any]] = {}
    for q in manifest.get("as_of_queries") or []:
        qid = str(q["query_id"])
        target_snap = intermediate_snapshots.get(str(q["snapshot_ref"])) if q.get("snapshot_ref") else snap
        if target_snap is None:
            raise BiTemporalFailure("unknown_snapshot_ref", f"Unknown snapshot_ref {q.get('snapshot_ref')!r}")
        axis = q.get("axis")
        if axis == "valid":
            res = query_as_of_valid(target_snap, q["as_of"], subject=q.get("subject"), predicate=q.get("predicate"))
        elif axis == "known":
            res = query_as_of_known(target_snap, q["as_of"], subject=q.get("subject"), predicate=q.get("predicate"))
        else:
            raise BiTemporalFailure("invalid_axis", f"Invalid query axis {axis!r}")
        verify_as_of_result(res, target_snap)
        query_results[qid] = res

    corroboration_checks: dict[str, dict[str, Any]] = {}
    for cc in manifest.get("corroboration_checks") or []:
        cid = str(cc["check_id"])
        corroboration_checks[cid] = independent_active_support_edges(
            snap,
            subject=cc["subject"],
            predicate=cc["predicate"],
            as_of_valid_t=cc.get("as_of_valid_t"),
            as_of_known_t=cc.get("as_of_known_t"),
        )

    export_t = as_of_export_utc or manifest.get("as_of_export_utc")
    kg_triples = export_bitemporal_kg_triples(snap, as_of_utc=export_t)

    return {
        "schema": BITEMPORAL_FACET_SCHEMA,
        "snapshot_id": snapshot_id,
        "snapshot_seal": snap["snapshot_seal"],
        "edge_count": snap["edge_count"],
        "conflict_count": snap["conflict_count"],
        "events": event_log,
        "as_of_results": query_results,
        "corroboration_checks": corroboration_checks,
        "final_snapshot": snap,
        "kg_triples": kg_triples,
        "absence_claimable": False,
    }


def run_bitemporal_manifest(
    manifest_path: str | Path,
    *,
    as_of_export_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read manifest strictly, evaluate bi-temporal graph, pack ``kg_core.bundle/2``, and export KG triples."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    if not mpath.exists() or not mpath.is_file():
        raise TargetFailure("access", f"Missing bi-temporal manifest: {mpath.name}", operation="run_bitemporal_manifest", path=str(mpath))
    if mpath.stat().st_size > b.max_bytes:
        raise TargetFailure("selection", f"Manifest exceeds {b.max_bytes} bytes: {mpath.name}", operation="run_bitemporal_manifest", path=str(mpath))
    try:
        manifest = strict_loads(mpath.read_text(encoding="utf-8"))
        facet_data = evaluate_bitemporal_manifest(manifest, as_of_export_utc=as_of_export_utc)
    except BiTemporalFailure as exc:
        raise _map_failure(exc, operation="run_bitemporal_manifest", path=mpath) from exc

    kg_triples = facet_data.pop("kg_triples")
    digest = sha256_hex(canonical_json(facet_data))
    env = make_envelope(
        target_path=str(mpath),
        detected_kind="bitemporal_edges",
        facets={
            "bitemporal": make_facet(
                "bitemporal",
                facet_data,
                availability=FacetAvailability(True),
                coverage=CoverageDeclaration(
                    scope="temporal",
                    status="complete",
                    truncated=False,
                    omitted_count=0,
                ),
                item_count=facet_data["edge_count"],
            )
        },
        limitations=list(BITEMPORAL_LIMITATIONS),
        source_mode="offline_capture",
        sha256=digest,
    )
    bundle = pack_kg_bundle([env], case_id=facet_data["snapshot_id"], notes="Bi-temporal edge snapshot & dual-axis as-of evaluation")

    return {
        "schema": BITEMPORAL_PIPELINE_REPORT_SCHEMA,
        "case_id": facet_data["snapshot_id"],
        "snapshot_id": facet_data["snapshot_id"],
        "snapshot_seal": facet_data["snapshot_seal"],
        "edge_count": facet_data["edge_count"],
        "conflict_count": facet_data["conflict_count"],
        "as_of_query_count": len(facet_data["as_of_results"]),
        "corroboration_checks": facet_data["corroboration_checks"],
        "absence_claimable": False,
        "limitations": list(BITEMPORAL_LIMITATIONS),
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
