"""Skill-to-core adapters (Agent-Reach Schema v1, Discovery-Index) & temporal OSINT snapshot diffing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .entity_pivots import extract_indicators_from_bytes
from .envelope import (
    CoverageDeclaration,
    FacetAvailability,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, redact_sensitive_text

PLUGIN = "osint_core.osint_bridges"


def _load_json_doc(path_or_obj: str | Path | dict[str, Any] | list[Any], *, operation: str, budgets: Budgets) -> tuple[Any, bytes, str]:
    if isinstance(path_or_obj, (dict, list)):
        raw = json.dumps(path_or_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return path_or_obj, raw, "<memory>"
    p = Path(path_or_obj)
    raw = bounded_read_bytes(p, budgets.max_bytes, operation=operation)
    try:
        return json.loads(raw.decode("utf-8")), raw, str(p)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid JSON in {p.name}: {exc}", operation=operation, path=p) from exc


def adapt_reach_envelope(
    path_or_obj: str | Path | dict[str, Any],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Convert an Agent-Reach Schema v1 envelope into canonical ``osint_core.envelope/1`` with redacted indicators."""
    b = budgets or Budgets()
    doc, raw, label = _load_json_doc(path_or_obj, operation="bridge-reach", budgets=b)
    if not isinstance(doc, dict) or doc.get("schema_version") != 1 or not doc.get("channel") or not doc.get("action"):
        raise TargetFailure("malformed", "expected Agent-Reach Schema v1 object with schema_version=1, channel, action", operation="bridge-reach")

    channel = str(doc["channel"])
    action = str(doc["action"])
    backend = str(doc.get("backend") or "direct")
    ok = bool(doc.get("ok"))
    items = doc.get("items") if isinstance(doc.get("items"), list) else []
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}

    scrubbed_text, _ = redact_sensitive_text(json.dumps(items, ensure_ascii=False))
    scrubbed_items = json.loads(scrubbed_text)

    facets: dict[str, dict[str, Any]] = {}
    if ok:
        facets["reach_items"] = make_facet(
            "reach_items",
            {"channel": channel, "action": action, "backend": backend, "meta": meta, "items": scrubbed_items[: b.max_records]},
            coverage=CoverageDeclaration.complete(scope="records"),
            item_count=len(scrubbed_items),
        )
    else:
        err = doc.get("error") if isinstance(doc.get("error"), dict) else {}
        reason = f"Agent-Reach failed ({err.get('code', 'UNKNOWN')}): {err.get('message', 'no error message')}"
        facets["reach_items"] = make_facet("reach_items", availability=FacetAvailability(False, reason))

    ind_env = extract_indicators_from_bytes(scrubbed_text.encode("utf-8"), target_label=label, budgets=b)
    facets["osint_indicators"] = ind_env["facets"]["osint_indicators"]
    sigs = [make_signature("reach_channel", f"{channel}:{action}", {"backend": backend, "ok": ok})] + ind_env["signatures"]

    prov = make_source_provenance(
        source_mode="offline_capture",
        source_url=str(meta.get("url") or meta.get("source_url") or "") or None,
    )
    art = make_artifact(label, sha256_hex(raw), len(raw), f"osint_reach_{channel}", f"Agent-Reach {channel}/{action} ({len(scrubbed_items)} items)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="bridge_reach", plugin=PLUGIN, source_provenance=prov, budgets=b)


def adapt_discovery_catalog(
    path_or_obj: str | Path | dict[str, Any] | list[Any],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Convert ``discovery-index-scout`` search JSON into canonical ``osint_core.envelope/1``."""
    b = budgets or Budgets()
    doc, raw, label = _load_json_doc(path_or_obj, operation="bridge-discovery", budgets=b)
    if isinstance(doc, dict) and isinstance(doc.get("results"), list):
        raw_items = doc["results"]
    elif isinstance(doc, list):
        raw_items = doc
    else:
        raise TargetFailure("malformed", "expected discovery-index JSON list or {'results': [...]}", operation="bridge-discovery")

    sources: list[dict[str, Any]] = []
    for item in raw_items[: b.max_records]:
        if not isinstance(item, dict):
            continue
        src = item.get("source") if isinstance(item.get("source"), dict) else item
        sources.append({
            "name": src.get("name"),
            "category": src.get("category"),
            "url": src.get("url"),
            "access_method": src.get("access_method"),
            "provenance_tier": src.get("provenance_tier"),
            "score": item.get("score"),
        })

    facets = {
        "discovery_sources": make_facet(
            "discovery_sources",
            {"source_count": len(sources), "sources": sources},
            coverage=CoverageDeclaration.complete(scope="records"),
            item_count=len(sources),
        )
    }
    sigs = [make_signature("discovery_source", str(s.get("name") or s.get("url") or ""), {"tier": str(s.get("provenance_tier") or "")}) for s in sources[:32]]
    art = make_artifact(label, sha256_hex(raw), len(raw), "osint_discovery_catalog", f"Discovery Index catalog ({len(sources)} sources)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="bridge_discovery", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)


def _extract_comparable_sets(env_or_bundle: dict[str, Any]) -> tuple[dict[str, set[str]], bool, list[str]]:
    if env_or_bundle.get("evidence_format") == 2 and isinstance(env_or_bundle.get("entries"), list):
        envs = [e["envelope"] for e in env_or_bundle["entries"] if isinstance(e, dict) and isinstance(e.get("envelope"), dict)]
    else:
        envs = [env_or_bundle]

    sets: dict[str, set[str]] = {
        "subdomains": set(),
        "nameservers": set(),
        "dns_records": set(),
        "external_hosts": set(),
        "trackers": set(),
        "cert_sans": set(),
        "domains": set(),
        "emails": set(),
        "social_handles": set(),
        "asns": set(),
    }
    any_partial = False
    timestamps: list[str] = []

    for env in envs:
        ts = (env.get("source_provenance") or {}).get("fetched_at_utc")
        if ts:
            timestamps.append(str(ts))
        facets = env.get("facets") or {}
        for fval in facets.values():
            if not isinstance(fval, dict):
                continue
            cov = fval.get("coverage") or {}
            if cov.get("status") != "complete" or cov.get("truncated"):
                any_partial = True

        ct = (facets.get("ct_certificates") or {}).get("data") or {}
        sets["subdomains"].update(str(x).lower() for x in ct.get("unique_subdomains") or [])

        rdap = (facets.get("rdap_registration") or {}).get("data") or {}
        sets["nameservers"].update(str(x).lower() for x in rdap.get("nameservers") or [])

        dns_d = (facets.get("dns_records") or {}).get("data") or {}
        sets["dns_records"].update(f"{r.get('type')}:{r.get('data')}" for r in dns_d.get("records") or [] if isinstance(r, dict))

        ws = (facets.get("web_surface") or {}).get("data") or {}
        sets["external_hosts"].update(str(x).lower() for x in ws.get("external_hosts") or [])
        sets["trackers"].update(f"{t.get('kind')}:{t.get('id')}" for t in ws.get("tracker_ids") or [] if isinstance(t, dict))

        tls_d = (facets.get("tls_certificate") or {}).get("data") or {}
        sets["cert_sans"].update(str(x).lower() for x in tls_d.get("all_sans") or [])

        ind = (facets.get("osint_indicators") or {}).get("data") or {}
        sets["domains"].update(str(x).lower() for x in ind.get("domains") or [])
        sets["emails"].update(str(x).lower() for x in ind.get("emails") or [])
        sets["social_handles"].update(f"{h.get('platform')}:{h.get('handle')}" for h in ind.get("social_handles") or [] if isinstance(h, dict))

        asn_d = (facets.get("asn_bgp") or {}).get("data") or {}
        sets["asns"].update(str(x) for x in asn_d.get("asns") or [])

    return sets, any_partial, sorted(timestamps)


def diff_osint_snapshots(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Compare two OSINT envelopes or case bundles across time without claiming unverified removals."""
    b = budgets or Budgets()
    l_sets, l_partial, l_ts = _extract_comparable_sets(left)
    r_sets, r_partial, r_ts = _extract_comparable_sets(right)

    deltas: dict[str, dict[str, Any]] = {}
    total_changes = 0
    for key in sorted(l_sets.keys()):
        added = sorted(r_sets[key] - l_sets[key])
        removed = sorted(l_sets[key] - r_sets[key])
        unchanged = len(l_sets[key] & r_sets[key])
        if added or removed or l_sets[key] or r_sets[key]:
            deltas[key] = {
                "added": added[: b.max_records],
                "removed": removed[: b.max_records],
                "unchanged_count": unchanged,
                "removals_uncertain": bool(removed and (l_partial or r_partial)),
            }
            total_changes += len(added) + len(removed)

    cov = CoverageDeclaration.partial(truncated=True, scope="timeline") if (l_partial or r_partial) else CoverageDeclaration.complete(scope="timeline")
    facets = {
        "temporal_diff": make_facet(
            "temporal_diff",
            {
                "left_timestamps": l_ts,
                "right_timestamps": r_ts,
                "partial_coverage_warning": l_partial or r_partial,
                "total_changes": total_changes,
                "deltas": deltas,
            },
            coverage=cov,
            item_count=total_changes,
        )
    }
    sigs = [make_signature("temporal_change", k, {"added": len(v["added"]), "removed": len(v["removed"])}) for k, v in deltas.items() if v["added"] or v["removed"]]
    digest = sha256_hex(f"{left.get('evidence_id', left.get('bundle_id'))}->{right.get('evidence_id', right.get('bundle_id'))}")
    art = make_artifact("<osint_temporal_diff>", digest, 0, "osint_temporal_diff", f"Temporal OSINT diff ({total_changes} changes)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="osint_temporal_diff", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)
