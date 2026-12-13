"""Layer 2: Probabilistic & identifier-based transitive entity resolution (inferred: true)."""

from __future__ import annotations

import re
from typing import Any, Sequence

from .entity_pivots import extract_envelope_entities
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
from .opinions import averaging_fuse, cumulative_fuse, from_evidence, gate_opinion

PLUGIN = "osint_entity_resolution"

_LEGAL_SUFFIXES = frozenset({
    "inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "corp", "corporation",
    "co", "company", "gmbh", "ag", "plc", "bv", "nv", "sa", "sarl", "pte", "pty",
})
_IGNORE_TOKENS = frozenset({"", "unknown", "redacted", "none", "na", "null", "localhost"})
_RULE_WEIGHTS: dict[str, float] = {
    "shared_cik": 0.96,
    "shared_ein": 0.96,
    "shared_lei": 0.96,
    "shared_uei": 0.96,
    "shared_pgp_fp": 0.95,
    "shared_tls_fp": 0.92,
    "shared_email": 0.88,
    "shared_tracker": 0.88,
    "shared_domain": 0.84,
    "shared_handle": 0.80,
    "normalized_org_name": 0.68,
}


def normalize_org_name(name: str) -> str:
    """Fold case, strip punctuation, and strip trailing legal entity suffixes."""
    cleaned = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    if not cleaned:
        return ""
    tokens = cleaned.split()
    while len(tokens) > 1 and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    norm = " ".join(tokens)
    if len(norm) < 3 or norm in _IGNORE_TOKENS or "[redacted" in name.lower():
        return ""
    return norm


def _is_usable(value: str) -> bool:
    low = value.strip().lower()
    return bool(low) and low not in _IGNORE_TOKENS and not low.startswith("[redacted")


def _extract_keys(env: dict[str, Any]) -> tuple[dict[str, set[str]], list[str]]:
    ents = extract_envelope_entities(env)
    facets = env.get("facets") or {}
    raw_names: set[str] = set()
    keys: dict[str, set[str]] = {
        "cik": set(),
        "ein": set(),
        "lei": set(),
        "uei": set(),
        "pgp_fp": set(),
        "tls_fp": set(),
        "domain": set(d for d in ents.get("domain", set()) if _is_usable(d)),
        "email": set(e for e in ents.get("email", set()) if _is_usable(e)),
        "handle": set(h for h in ents.get("handle", set()) if _is_usable(h)),
        "tracker": set(t for t in ents.get("tracker", set()) if _is_usable(t)),
        "org_norm": set(),
    }

    for author in ents.get("author", set()):
        if _is_usable(author):
            raw_names.add(author)
            norm = normalize_org_name(author)
            if norm:
                keys["org_norm"].add(norm)

    corp = (facets.get("corporate_filing") or {}).get("data") or {}
    for rec in [corp, *(corp.get("records") or [])]:
        if not isinstance(rec, dict):
            continue
        if rec.get("cik") and _is_usable(str(rec["cik"])):
            keys["cik"].add(str(rec["cik"]).strip().lstrip("0") or str(rec["cik"]).strip())
        for fk, tk in (("ein", "ein"), ("lei", "lei")):
            if rec.get(fk) and _is_usable(str(rec[fk])):
                keys[tk].add(str(rec[fk]).strip().upper())
        if rec.get("legal_name") and _is_usable(str(rec["legal_name"])):
            raw_names.add(str(rec["legal_name"]))
            norm = normalize_org_name(str(rec["legal_name"]))
            if norm:
                keys["org_norm"].add(norm)

    fa = (facets.get("federal_awards") or {}).get("data") or {}
    for aw in fa.get("awards") or []:
        if isinstance(aw, dict) and aw.get("recipient_uei") and _is_usable(str(aw["recipient_uei"])):
            keys["uei"].add(str(aw["recipient_uei"]).strip().upper())

    np990 = (facets.get("nonprofit_990") or {}).get("data") or {}
    if np990.get("ein") and _is_usable(str(np990["ein"])):
        keys["ein"].add(re.sub(r"[^0-9A-Za-z]", "", str(np990["ein"])).upper())

    pgp = (facets.get("pgp_public_key") or {}).get("data") or {}
    if pgp.get("fingerprint") and _is_usable(str(pgp["fingerprint"])):
        keys["pgp_fp"].add(str(pgp["fingerprint"]).strip().upper())

    tls_d = (facets.get("tls_certificate") or {}).get("data") or {}
    if tls_d.get("sha256_fingerprint") and _is_usable(str(tls_d["sha256_fingerprint"])):
        keys["tls_fp"].add(str(tls_d["sha256_fingerprint"]).strip().lower())

    return keys, sorted(raw_names)


def resolve_entities(
    envelopes: Sequence[dict[str, Any]],
    *,
    min_confidence: float = 0.5,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Transitively cluster envelopes sharing org aliases or strong registry/network IDs (``inferred: true``)."""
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

    per_env: list[dict[str, Any]] = []
    inverted: dict[tuple[str, str], list[int]] = {}
    key_to_rule = {
        "cik": "shared_cik",
        "ein": "shared_ein",
        "lei": "shared_lei",
        "uei": "shared_uei",
        "pgp_fp": "shared_pgp_fp",
        "tls_fp": "shared_tls_fp",
        "email": "shared_email",
        "tracker": "shared_tracker",
        "domain": "shared_domain",
        "handle": "shared_handle",
        "org_norm": "normalized_org_name",
    }

    for idx, env in enumerate(envelopes):
        keys, raw_names = _extract_keys(env)
        per_env.append({
            "evidence_id": str(env.get("evidence_id") or f"ev:idx-{idx}"),
            "target": sanitize_path(str((env.get("artifact") or {}).get("path") or "artifact")),
            "keys": keys,
            "raw_names": raw_names,
        })
        for ktype, vals in keys.items():
            rule = key_to_rule[ktype]
            for val in sorted(vals):
                inverted.setdefault((rule, val), []).append(idx)

    edge_rules: list[tuple[str, str, list[int]]] = []
    for (rule, val), idxs in sorted(inverted.items()):
        uniq_idxs = sorted(set(idxs))
        if len(uniq_idxs) >= 2:
            anchor = uniq_idxs[0]
            for other in uniq_idxs[1:]:
                union(anchor, other)
            edge_rules.append((rule, val, uniq_idxs))

    comp_members: dict[int, list[int]] = {}
    for idx in range(n):
        comp_members.setdefault(find(idx), []).append(idx)

    clusters: list[dict[str, Any]] = []
    for root, idxs in sorted(comp_members.items()):
        if len(idxs) < 2:
            continue
        idx_set = set(idxs)
        rules_used: list[dict[str, Any]] = []
        complement_fail = 1.0
        for rule, val, edge_idxs in edge_rules:
            if any(i in idx_set for i in edge_idxs):
                w = _RULE_WEIGHTS.get(rule, 0.6)
                complement_fail *= 1.0 - w
                rules_used.append({
                    "rule": rule,
                    "key": val,
                    "weight": w,
                    "evidence_ids": [per_env[i]["evidence_id"] for i in edge_idxs],
                })
        if not rules_used:
            continue
        confidence = round(min(0.99, 1.0 - complement_fail), 3)
        if confidence < min_confidence:
            continue

        raw_names = sorted({rn for i in idxs for rn in per_env[i]["raw_names"]})
        norm_names = sorted({nn for i in idxs for nn in per_env[i]["keys"]["org_norm"]})
        merged_ids: dict[str, list[str]] = {}
        for ktype in ("cik", "ein", "lei", "uei", "domain", "email", "tracker", "handle", "pgp_fp", "tls_fp"):
            vals = sorted({v for i in idxs for v in per_env[i]["keys"][ktype]})
            if vals:
                merged_ids[ktype] = vals[:32]

        canonical_key = (
            (merged_ids.get("lei") or [None])[0]
            or (merged_ids.get("cik") or [None])[0]
            or (merged_ids.get("ein") or [None])[0]
            or (norm_names or [None])[0]
            or (merged_ids.get("domain") or [None])[0]
            or f"cluster:{len(clusters) + 1}"
        )
        ev_ids = sorted({per_env[i]["evidence_id"] for i in idxs})
        targets = sorted({per_env[i]["target"] for i in idxs})

        # Keep entity-identity Subjective Logic opinion strictly distinct from ACH hypothesis opinions
        group_ops: dict[str, list[Any]] = {}
        for rinfo in rules_used:
            w = float(rinfo["weight"])
            op_r = from_evidence(w * 4.0, (1.0 - w) * 4.0, a=0.5, W=2.0, claim_type="entity_identity")
            for eid in rinfo["evidence_ids"]:
                group_ops.setdefault(eid, []).append(op_r)
        indep_ops = [averaging_fuse(ops, base_rate=0.5) for _, ops in sorted(group_ops.items())]
        ent_op = cumulative_fuse(
            indep_ops,
            base_rate=0.5,
            claim_type="entity_identity",
            independence_mode="grouped_average_then_cumulative",
        )
        ent_op_dict = ent_op.to_dict()
        id_gate = gate_opinion(ent_op, b_min=0.65, u_max=0.35, p_max=0.35)

        clusters.append({
            "cluster_id": f"ent:{sha256_hex(','.join(ev_ids))[:12]}",
            "canonical_name": norm_names[0] if norm_names else canonical_key,
            "canonical_key": str(canonical_key),
            "raw_names": raw_names[:32],
            "identifiers": merged_ids,
            "linking_rules": rules_used[:32],
            "evidence_ids": ev_ids,
            "targets": targets,
            "confidence": confidence,
            "entity_opinion": ent_op_dict,
            "confidence_interval": ent_op_dict["interval"],
            "identity_gate": id_gate,
            "inferred": True,
        })

    cov = CoverageDeclaration.complete(scope="records")
    facets = {
        "entity_clusters": make_facet(
            "entity_clusters",
            {
                "envelope_count": n,
                "cluster_count": len(clusters),
                "min_confidence": min_confidence,
                "clusters": clusters[: b.max_records],
            },
            coverage=cov,
            item_count=len(clusters),
        )
    }
    sigs = [
        make_signature(
            "entity_cluster",
            f"{c['cluster_id']}:{c['canonical_name']}",
            {"confidence": c["confidence"], "inferred": True, "evidence_count": len(c["evidence_ids"])},
        )
        for c in clusters[:32]
    ]
    art = make_artifact(
        "<entity_resolution>",
        sha256_hex(",".join(sorted(p["evidence_id"] for p in per_env))),
        n,
        "osint_entity_resolution",
        f"Resolved {len(clusters)} inferred entity cluster(s) across {n} envelopes",
    )
    return build_envelope(
        artifact=art,
        facets=facets,
        signatures=sigs,
        tool="resolve_entities",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(),
        budgets=b,
    )
