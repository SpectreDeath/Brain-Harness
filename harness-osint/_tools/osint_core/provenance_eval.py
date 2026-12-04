"""Layer 2: Source independence & circular-reporting evaluator for OSINT evidence."""

from __future__ import annotations

import re
from typing import Any, Sequence
from urllib.parse import urlparse

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, sanitize_path

PLUGIN = "osint_provenance_eval"

_PRIMARY_KINDS = frozenset({
    "osint_rdap", "osint_dns", "osint_whois", "osint_asn_bgp", "osint_tls_cert",
    "osint_ct_logs", "osint_wayback", "osint_sec_edgar", "osint_gleif_lei",
    "osint_corporate_filing", "osint_usaspending", "osint_federal_awards",
    "osint_nonprofit_990", "osint_court_docket", "osint_fec_committee",
    "osint_lda_lobbying", "osint_influence_filing", "osint_opensanctions",
    "osint_eml_headers", "osint_pgp_key",
})
_PRIMARY_PREFIXES = ("osint_tabular_", "osint_sec_", "osint_gleif_", "osint_fec_", "osint_lda_")
_CORROBORATED_KINDS = frozenset({
    "osint_media_metadata", "osint_pdf_metadata", "osint_office_metadata",
    "osint_jpeg_exif", "osint_png_metadata", "osint_github_profile",
    "osint_package_registry", "osint_transcript",
})
_CORROBORATED_PREFIXES = ("osint_registry_", "osint_office_")
_WIRE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("reuters", re.compile(r"\b(?:reuters|via reuters)\b", re.IGNORECASE)),
    ("associated_press", re.compile(r"\b(?:associated press|ap news|\(ap\))\b", re.IGNORECASE)),
    ("afp", re.compile(r"\b(?:agence france-presse|\bafp\b)\b", re.IGNORECASE)),
    ("bloomberg", re.compile(r"\bbloomberg news\b", re.IGNORECASE)),
    ("pr_newswire", re.compile(r"\b(?:pr newswire|business wire|globenewswire)\b", re.IGNORECASE)),
]


def classify_source_tier(envelope: dict[str, Any]) -> tuple[str, str]:
    """Return ``(tier_name, detected_kind)`` for an OSINT envelope."""
    kind = str((envelope.get("artifact") or {}).get("detected_kind") or "unknown")
    facets = envelope.get("facets") or {}
    if kind in _PRIMARY_KINDS or kind.startswith(_PRIMARY_PREFIXES) or "corporate_filing" in facets:
        return "tier_1_primary", kind
    if kind in _CORROBORATED_KINDS or kind.startswith(_CORROBORATED_PREFIXES):
        return "tier_2_corroborated", kind
    return "tier_3_secondary", kind


def _origin_keys(env: dict[str, Any], tier: str, kind: str) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    prov = env.get("source_provenance") or {}
    facets = env.get("facets") or {}
    art = env.get("artifact") or {}

    src_url = str(prov.get("source_url") or "")
    host = (urlparse(src_url).hostname or "").lower()
    if not host and str(art.get("path") or "").startswith(("http://", "https://")):
        host = (urlparse(str(art.get("path"))).hostname or "").lower()
    if host and tier == "tier_3_secondary":
        keys.append(("same_publisher_domain", f"domain:{host}"))

    # Syndication & circular URL signals inside feeds, reach discovery, or web captures.
    titles: list[str] = []
    urls: list[str] = []
    texts: list[str] = []

    feed_d = (facets.get("news_mentions") or {}).get("data") or {}
    for item in feed_d.get("articles") or []:
        if isinstance(item, dict):
            if item.get("title"):
                titles.append(str(item["title"]))
            if item.get("url"):
                urls.append(str(item["url"]))

    reach_d = (facets.get("reach_items") or facets.get("reach_discovery") or {}).get("data") or {}
    for item in reach_d.get("items") or []:
        if isinstance(item, dict):
            if item.get("title"):
                titles.append(str(item["title"]))
            if item.get("url"):
                urls.append(str(item["url"]))
            if item.get("snippet") or item.get("note"):
                texts.append(str(item.get("snippet") or item.get("note")))

    web_d = (facets.get("web_surface") or {}).get("data") or {}
    if web_d.get("title"):
        titles.append(str(web_d["title"]))
    if web_d.get("canonical_url"):
        urls.append(str(web_d["canonical_url"]))

    for u in urls[:10]:
        p = urlparse(u)
        if p.hostname:
            norm_u = f"{p.hostname.lower()}{p.path.rstrip('/')}"
            keys.append(("shared_canonical_url", norm_u))

    for t in titles[:10]:
        stem = " ".join(re.sub(r"[^a-z0-9]+", " ", t.lower()).split())
        if len(stem.split()) >= 4:
            keys.append(("shared_syndicated_headline", sha256_hex(stem)[:16]))

    blob = "\n".join(titles + texts + [str(art.get("summary") or "")])
    for wire, rx in _WIRE_PATTERNS:
        if rx.search(blob):
            keys.append(("shared_wire_attribution", wire))

    if not keys:
        keys.append(("independent_endpoint", f"{tier}:{kind}:{host or env.get('evidence_id')}"))
    return keys


def evaluate_source_independence(
    envelopes: Sequence[dict[str, Any]],
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Measure effective independent sources vs. syndicated/circular reporting clusters."""
    b = budgets or Budgets()
    n = len(envelopes)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, c: int) -> None:
        ra, rc = find(a), find(c)
        if ra != rc:
            parent[rc] = ra

    records: list[dict[str, Any]] = []
    inverted: dict[tuple[str, str], list[int]] = {}
    tier_counts = {"tier_1_primary": 0, "tier_2_corroborated": 0, "tier_3_secondary": 0}

    for idx, env in enumerate(envelopes):
        tier, kind = classify_source_tier(env)
        tier_counts[tier] += 1
        okeys = _origin_keys(env, tier, kind)
        ev_id = str(env.get("evidence_id") or f"ev:idx-{idx}")
        target = sanitize_path(str((env.get("artifact") or {}).get("path") or "artifact"))
        records.append({
            "evidence_id": ev_id,
            "target": target,
            "tier": tier,
            "kind": kind,
            "origin_keys": okeys,
        })
        for reason, kval in okeys:
            if reason != "independent_endpoint":
                inverted.setdefault((reason, kval), []).append(idx)

    overlap_reasons: dict[tuple[int, int], set[str]] = {}
    for (reason, _kval), idxs in sorted(inverted.items()):
        uniq = sorted(set(idxs))
        if len(uniq) >= 2:
            anchor = uniq[0]
            for other in uniq[1:]:
                union(anchor, other)
                overlap_reasons.setdefault((anchor, other), set()).add(reason)

    comp: dict[int, list[int]] = {}
    for idx in range(n):
        comp.setdefault(find(idx), []).append(idx)

    groups: list[dict[str, Any]] = []
    circular_clusters: list[dict[str, Any]] = []
    for root, idxs in sorted(comp.items()):
        ev_ids = sorted({records[i]["evidence_id"] for i in idxs})
        reasons = sorted({
            r
            for i in idxs
            for j in idxs
            for r in overlap_reasons.get((min(i, j), max(i, j)), set())
        })
        grp = {
            "group_id": f"srcgrp:{sha256_hex(','.join(ev_ids))[:12]}",
            "effective_count": 1,
            "raw_capture_count": len(idxs),
            "tiers": sorted({records[i]["tier"] for i in idxs}),
            "evidence_ids": ev_ids,
            "targets": sorted({records[i]["target"] for i in idxs}),
            "circular_indicators": reasons,
        }
        groups.append(grp)
        if len(idxs) >= 2:
            circular_clusters.append(grp)

    eff = len(groups)
    if n == 0:
        risk = "no_evidence"
    elif n == 1:
        risk = "single_source_only"
    elif eff == 1 and n >= 2:
        risk = "high"
    elif eff < n:
        risk = "medium"
    else:
        risk = "low"

    cov = CoverageDeclaration.complete(scope="records")
    facets = {
        "source_independence": make_facet(
            "source_independence",
            {
                "raw_capture_count": n,
                "effective_independent_sources": eff,
                "circular_reporting_risk": risk,
                "tier_counts": tier_counts,
                "circular_clusters": circular_clusters[: b.max_records],
                "independence_groups": groups[: b.max_records],
            },
            coverage=cov,
            item_count=eff,
        )
    }
    sigs = [
        make_signature(
            "circular_reporting_cluster",
            c["group_id"],
            {"raw_capture_count": c["raw_capture_count"], "indicators": c["circular_indicators"]},
        )
        for c in circular_clusters[:32]
    ]
    art = make_artifact(
        "<source_independence>",
        sha256_hex(",".join(sorted(r["evidence_id"] for r in records))),
        n,
        "osint_source_independence",
        f"Source independence: {eff} effective source(s) from {n} capture(s) (risk={risk})",
    )
    return build_envelope(
        artifact=art,
        facets=facets,
        signatures=sigs,
        tool="evaluate_source_independence",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(),
        budgets=b,
    )
