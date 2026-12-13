"""Multi-artifact inventory clustering (`cluster_artifacts`) with unresolved uniqueness & paged families."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Any, Sequence

from .directory_identity import compute_directory_identity
from .envelope import (
    CoverageDeclaration,
    build_envelope,
    canonical_json,
    evidence_id as compute_evidence_id,
    make_artifact,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes, sanitize_path

PLUGIN = "re_core.artifact_clustering"
DEFAULT_CLUSTER_MAX_MEMBERS = 64
DEFAULT_CLUSTER_MAX_INDEX_NODES = 250_000
DEFAULT_CLUSTER_MAX_WORKING_BYTES = 268_435_456


def _extract_inventory_from_envelope(env: dict[str, Any], label: str) -> dict[str, Any]:
    art = env.get("artifact") or {}
    facets = env.get("facets") or {}
    members: list[dict[str, str]] = []
    scope = "root"
    status = "complete"
    truncated = False
    reason = None

    for fname, fobj in facets.items():
        if not isinstance(fobj, dict):
            continue
        cov = fobj.get("coverage") or {}
        if cov.get("status") in {"partial", "unknown"}:
            status = cov["status"]
        if cov.get("truncated"):
            truncated = True
        if cov.get("scope"):
            scope = str(cov["scope"])
        avail = fobj.get("availability") or {}
        if avail.get("available") is False:
            status = "unknown"
            reason = str(avail.get("reason") or f"facet {fname} unavailable")

        fdata = fobj.get("data")
        raw_members = None
        if isinstance(fdata, dict):
            raw_members = fdata.get("members") or fdata.get("entries") or fdata.get("records")
        elif isinstance(fdata, list):
            raw_members = fdata
        if isinstance(raw_members, list):
            for idx, m in enumerate(raw_members):
                if isinstance(m, dict):
                    path_k = str(m.get("name") or m.get("path") or m.get("path_text") or m.get("logical_path") or f"item-{idx}")
                    sha_v = str(m.get("sha256") or m.get("content_sha256") or "")
                    members.append({"path": path_k, "sha256": sha_v})

    root_sha = str(art.get("sha256") or "")
    if not root_sha or root_sha == "partial":
        status = "unknown"
        reason = reason or "missing complete root sha256"

    return {
        "label": label,
        "evidence_id": str(env.get("evidence_id") or ""),
        "root_sha256": root_sha,
        "coverage_scope": scope,
        "coverage_status": status if not truncated else ("partial" if status == "complete" else status),
        "reason": reason,
        "members": members,
    }


def _normalize_member_input(item: Any, idx: int, budgets: Budgets) -> dict[str, Any]:
    if isinstance(item, (str, Path)):
        p = Path(item)
        label = sanitize_path(p)
        if p.is_dir():
            ident = compute_directory_identity(p, max_members=budgets.max_members, max_file_bytes=budgets.max_member_bytes, max_total_bytes=budgets.max_bytes)
            mems = [{"path": r.path_text, "sha256": r.content_sha256.hex() if r.content_sha256 else ""} for r in ident.records if r.kind == 1]
            return {
                "label": label,
                "evidence_id": f"ev:{ident.sha256}" if ident.sha256 else "",
                "root_sha256": ident.sha256 or "",
                "coverage_scope": "container-entries",
                "coverage_status": ident.status,
                "reason": "; ".join(ident.limitations) if ident.status != "complete" else None,
                "members": mems,
            }
        raise TargetFailure("selection", f"cluster_artifacts directory target does not exist or is not directory: {label}", format="clustering", path=p)

    if not isinstance(item, dict):
        raise TargetFailure("malformed", f"cluster member [{idx}] must be an object or path", format="clustering")
    label = str(item.get("label") or f"member-{idx}")
    ev = item.get("evidence") if "evidence" in item else item
    if isinstance(ev, (str, Path)):
        raw_ev = bounded_read_bytes(Path(ev), budgets.max_bytes, operation="load_cluster_evidence")
        ev = json.loads(raw_ev.decode("utf-8"))
        if isinstance(ev, dict) and {"schema", "artifact", "facets", "signatures", "provider"}.issubset(ev.keys()):
            expected = compute_evidence_id({k: ev[k] for k in ("schema", "artifact", "facets", "signatures", "provider")})
            if ev.get("evidence_id") != expected:
                raise TargetFailure("integrity", f"cluster member {label!r} failed evidence_id verification", format="envelope", integrity_check="evidence_id_sha256")
    if not isinstance(ev, dict):
        raise TargetFailure("malformed", f"cluster member {label!r} missing valid evidence object", format="clustering")
    if "facets" in ev and "artifact" in ev:
        return _extract_inventory_from_envelope(ev, label)
    if "root_sha256" in ev or "sha256" in ev:
        return {
            "label": label,
            "evidence_id": str(ev.get("evidence_id") or ""),
            "root_sha256": str(ev.get("root_sha256") or ev.get("sha256") or ""),
            "coverage_scope": str(ev.get("coverage_scope") or "container-entries"),
            "coverage_status": str(ev.get("coverage_status") or ev.get("status") or "complete"),
            "reason": ev.get("reason"),
            "members": [
                {"path": str(m.get("path") or m.get("name") or ""), "sha256": str(m.get("sha256") or m.get("content_sha256") or "")}
                for m in (ev.get("members") or [])
                if isinstance(m, dict)
            ],
        }
    raise TargetFailure("malformed", f"unrecognized inventory payload for member {label!r}", format="clustering")


def cluster_artifacts(
    members: Sequence[Any],
    *,
    shared_member_minimum: int | None = None,
    max_members: int = DEFAULT_CLUSTER_MAX_MEMBERS,
    max_index_nodes: int = DEFAULT_CLUSTER_MAX_INDEX_NODES,
    offset: int = 0,
    limit: int = 64,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Partition artifact inventories into ``root-sha256`` families while isolating incomplete/scope-mismatched members (#4589)."""
    b = budgets or Budgets()
    if offset < 0 or limit <= 0:
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="clustering")
    if len(members) > max_members:
        raise BudgetExceededError("max_members", max_members, len(members), operation="cluster_artifacts")

    normed = [_normalize_member_input(m, i, b) for i, m in enumerate(members)]
    complete_scopes = [m["coverage_scope"] for m in normed if m["coverage_status"] == "complete"]
    majority_scope = Counter(complete_scopes).most_common(1)[0][0] if complete_scopes else "root"

    placed: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    for m in normed:
        if m["coverage_status"] != "complete":
            unplaced.append({
                "label": m["label"],
                "evidence_id": m["evidence_id"],
                "coverage_status": m["coverage_status"],
                "coverage_scope": m["coverage_scope"],
                "reason": m["reason"] or f"incomplete inventory coverage ({m['coverage_status']})",
            })
        elif m["coverage_scope"] != majority_scope:
            unplaced.append({
                "label": m["label"],
                "evidence_id": m["evidence_id"],
                "coverage_status": m["coverage_status"],
                "coverage_scope": m["coverage_scope"],
                "reason": f"coverage scope {m['coverage_scope']!r} differs from strict majority {majority_scope!r}",
            })
        else:
            placed.append(m)

    total_nodes = sum(len(m["members"]) for m in placed)
    if total_nodes > max_index_nodes:
        raise BudgetExceededError("max_index_nodes", max_index_nodes, total_nodes, operation="cluster_artifacts")

    by_root: dict[str, list[dict[str, Any]]] = {}
    for m in placed:
        by_root.setdefault(m["root_sha256"], []).append(m)

    all_families: list[dict[str, Any]] = []
    members_without_family = 0
    for rsha, grp in sorted(by_root.items()):
        if len(grp) >= 2:
            all_families.append({
                "family_id": f"fam:{rsha[:16]}",
                "tier": "root-sha256",
                "root_sha256": rsha,
                "member_count": len(grp),
                "labels": [g["label"] for g in grp],
            })
        else:
            members_without_family += 1

    eff_shared_min = shared_member_minimum if shared_member_minimum is not None else max(2, len(placed))
    content_index: dict[str, dict[str, Any]] = {}
    for m in placed:
        for ent in m["members"]:
            csha = ent["sha256"]
            if not csha:
                continue
            slot = content_index.setdefault(csha, {"sha256": csha, "labels": set(), "paths": set()})
            slot["labels"].add(m["label"])
            slot["paths"].add(ent["path"])

    shared_items: list[dict[str, Any]] = []
    partial_items: list[dict[str, Any]] = []
    singleton_items: list[dict[str, Any]] = []
    for csha, slot in sorted(content_index.items()):
        rec = {"sha256": csha, "member_count": len(slot["labels"]), "labels": sorted(slot["labels"]), "paths": sorted(slot["paths"])[:8]}
        if len(slot["labels"]) >= eff_shared_min and len(placed) >= 2:
            shared_items.append(rec)
        elif len(slot["labels"]) >= 2:
            partial_items.append(rec)
        else:
            singleton_items.append(rec)

    all_complete = len(unplaced) == 0 and len(placed) > 0
    if len(placed) == 0:
        status = "unknown"
    elif unplaced:
        status = "partial"
    else:
        status = "partitioned"

    paged_families = all_families[offset : offset + limit]
    next_off = (offset + len(paged_families)) if (offset + len(paged_families)) < len(all_families) else None
    unique_members_val: int | None = len(singleton_items) if all_complete else None
    unresolved_groups = singleton_items if not all_complete else []

    data = {
        "status": status,
        "tier": "root-sha256",
        "coverage": {
            "scope": majority_scope,
            "shared_member_minimum": eff_shared_min,
            "all_members_complete": all_complete,
        },
        "summary": {
            "input_member_count": len(normed),
            "placed_member_count": len(placed),
            "unplaced_member_count": len(unplaced),
            "family_count": len(all_families),
            "members_without_family": members_without_family,
            "shared_content_groups": len(shared_items),
            "partially_shared_content_groups": len(partial_items),
            "unique_members": unique_members_val,
            "unresolved_member_groups": len(unresolved_groups),
        },
        "page": {
            "offset": offset,
            "limit": limit,
            "returned": len(paged_families),
            "total": len(all_families),
            "next_offset": next_off,
        },
        "families": paged_families,
        "unplaced_members": unplaced,
        "content_index": {
            "shared": shared_items[:64],
            "partially_shared": partial_items[:64],
            "unique": singleton_items[:64] if all_complete else [],
            "unresolved_members": unresolved_groups[:64],
        },
    }
    cov = CoverageDeclaration.complete(majority_scope if majority_scope in {"root", "container-entries", "dossier"} else "root") if all_complete else CoverageDeclaration.partial(len(unplaced), scope="container-entries", truncated=True)
    facet = make_facet("artifact_clustering", data, coverage=cov, item_count=len(all_families))
    art = make_artifact("<cluster_artifacts>", sha256_hex(canonical_json(data["summary"])), len(normed), "artifact-cluster-report", f"Clustered {len(normed)} artifact(s) into {len(all_families)} family(ies)")
    return build_envelope(
        artifact=art,
        facets={"artifact_clustering": facet},
        signatures=[make_signature("artifact_clustering", status, data["summary"])],
        tool="cluster_artifacts",
        plugin=PLUGIN,
        budgets=b,
    )
