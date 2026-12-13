"""Layer 2: Structured Analysis of Competing Hypotheses (ACH) matrix scoring."""

from __future__ import annotations

import re
from typing import Any, Sequence

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    canonical_json,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, sanitize_path
from .opinions import averaging_fuse, cumulative_fuse, from_evidence, gate_opinion

PLUGIN = "osint_ach_matrix"

_STOPWORDS = frozenset({
    "that", "this", "with", "from", "have", "were", "been", "being", "their", "there",
    "which", "about", "would", "could", "should", "into", "over", "under", "between",
    "only", "also", "other", "hypothesis", "entity", "target",
})


def _normalize_hypothesis(item: str | dict[str, Any], idx: int) -> dict[str, Any]:
    if isinstance(item, str):
        label = item.strip()
        hid = f"H{idx + 1}"
        m = re.match(r"^(H\d+)\s*[:\-]\s*(.+)$", label, re.IGNORECASE)
        if m:
            hid, label = m.group(1).upper(), m.group(2).strip()
        kws = [w for w in re.findall(r"[a-z0-9_.-]{4,}", label.lower()) if w not in _STOPWORDS]
        return {
            "id": hid,
            "label": label,
            "support_keywords": kws[:12],
            "contradict_keywords": [],
            "expected_domains": [],
            "excluded_domains": [],
            "required_facets": [],
            "assessments": {},
        }
    hid = str(item.get("id") or f"H{idx + 1}")
    label = str(item.get("label") or hid)
    return {
        "id": hid,
        "label": label,
        "support_keywords": [str(x).lower() for x in (item.get("support_keywords") or [])],
        "contradict_keywords": [str(x).lower() for x in (item.get("contradict_keywords") or [])],
        "expected_domains": [str(x).lower().lstrip("*.") for x in (item.get("expected_domains") or [])],
        "excluded_domains": [str(x).lower().lstrip("*.") for x in (item.get("excluded_domains") or [])],
        "required_facets": [str(x) for x in (item.get("required_facets") or [])],
        "assessments": {str(k): str(v) for k, v in (item.get("assessments") or {}).items()},
    }


def _envelope_text(env: dict[str, Any]) -> tuple[str, set[str]]:
    facets = env.get("facets") or {}
    payload = {
        "artifact": env.get("artifact"),
        "facets": facets,
        "signatures": env.get("signatures"),
    }
    blob = canonical_json(payload).lower()
    domains = set(re.findall(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,24}\b", blob))
    return blob, domains


def _score_cell(ev_id: str, env_blob: str, env_domains: set[str], facet_names: set[str], hyp: dict[str, Any]) -> tuple[str, str]:
    override = hyp["assessments"].get(ev_id)
    if override:
        ov = override.strip().upper()
        if ov.startswith("I"):
            return "Inconsistent", "explicit_analyst_refutation"
        if ov.startswith("C"):
            return "Consistent", "explicit_analyst_corroboration"
        if ov.startswith("N"):
            return "Neutral", "explicit_analyst_neutral"

    for ck in hyp["contradict_keywords"]:
        if ck and ck in env_blob:
            return "Inconsistent", f"contradict_keyword:{ck}"
    for ed in hyp["excluded_domains"]:
        if ed and any(d == ed or d.endswith("." + ed) for d in env_domains):
            return "Inconsistent", f"excluded_domain:{ed}"

    for sk in hyp["support_keywords"]:
        if sk and sk in env_blob:
            return "Consistent", f"support_keyword:{sk}"
    for exd in hyp["expected_domains"]:
        if exd and any(d == exd or d.endswith("." + exd) for d in env_domains):
            return "Consistent", f"expected_domain:{exd}"
    for rf in hyp["required_facets"]:
        if rf in facet_names:
            return "Consistent", f"facet_present:{rf}"

    return "Neutral", "non_discriminating"


def _is_meta_or_caveat_envelope(env: dict[str, Any]) -> bool:
    """Return True for meta-notes or caveat-only records that must not count as r/s evidence."""
    if bool(env.get("meta_only")):
        return True
    art = env.get("artifact") or {}
    if bool(art.get("is_meta")) or bool(art.get("is_caveat")):
        return True
    kind = str(art.get("kind") or "").strip().lower()
    if kind in {"osint_case_meta", "case_meta", "osint_caveat", "caveat", "meta_note", "analyst_caveat"}:
        return True
    facets = env.get("facets") or {}
    if facets and set(facets.keys()).issubset({"caveat", "meta_note", "case_meta"}):
        return True
    return False


def _source_group_key(env: dict[str, Any], target: str, domains: set[str]) -> str:
    """Identify independent source lineage root so duplicate captures are averaged, not summed."""
    sp = env.get("source_provenance") or {}
    if isinstance(sp, dict):
        for key in ("source_root", "collection_root", "origin_domain", "collector"):
            val = str(sp.get(key) or "").strip()
            if val:
                return f"{key}:{val.lower()}"
    art = env.get("artifact") or {}
    if isinstance(art, dict) and art.get("source_root"):
        return f"art:{str(art['source_root']).strip().lower()}"
    if domains:
        return f"dom:{sorted(domains)[0]}"
    return f"tgt:{target.lower()}"


def build_ach_matrix(
    envelopes: Sequence[dict[str, Any]],
    hypotheses: Sequence[str | dict[str, Any]],
    *,
    disconfirmation_weight: float = 2.0,
    base_rate: float = 0.5,
    post_merge_verified: bool | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Score each evidence envelope against competing hypotheses using ACH + grouped Subjective Logic opinions.

    Note: ``disconfirmation_weight`` defaults to ``2.0`` (``s = 2 * inconsistent``) to preserve
    the existing ACH disconfirmation penalty explicitly; pass ``1.0`` for unweighted binomial ``(r, s)``.
    """
    b = budgets or Budgets()
    if disconfirmation_weight <= 0.0:
        raise ValueError(f"disconfirmation_weight must be > 0, got {disconfirmation_weight}")
    norm_hyps = [_normalize_hypothesis(h, idx) for idx, h in enumerate(hypotheses[:16])]

    rows: list[dict[str, Any]] = []
    excluded_meta_ids: list[str] = []
    totals: dict[str, dict[str, Any]] = {
        h["id"]: {
            "hypothesis_id": h["id"],
            "label": h["label"],
            "consistent_count": 0,
            "inconsistent_count": 0,
            "neutral_count": 0,
            "weighted_score": 0,
            "disconfirming_evidence_ids": [],
            "supporting_evidence_ids": [],
        }
        for h in norm_hyps
    }
    group_votes: dict[str, dict[str, list[Any]]] = {h["id"]: {} for h in norm_hyps}

    for idx, env in enumerate(envelopes[: b.max_records]):
        ev_id = str(env.get("evidence_id") or f"ev:idx-{idx}")
        target = sanitize_path(str((env.get("artifact") or {}).get("path") or "artifact"))
        if _is_meta_or_caveat_envelope(env):
            excluded_meta_ids.append(ev_id)
            rows.append({
                "evidence_id": ev_id,
                "target": target,
                "diagnosticity": "excluded_meta",
                "cells": {h["id"]: {"verdict": "ExcludedMeta", "rationale": "meta_or_caveat_row"} for h in norm_hyps},
            })
            continue

        blob, doms = _envelope_text(env)
        facet_names = set((env.get("facets") or {}).keys())
        src_group = _source_group_key(env, target, doms)

        cells: dict[str, dict[str, str]] = {}
        verdict_set: set[str] = set()
        for h in norm_hyps:
            verdict, rationale = _score_cell(ev_id, blob, doms, facet_names, h)
            verdict_set.add(verdict)
            cells[h["id"]] = {"verdict": verdict, "rationale": rationale}
            st = totals[h["id"]]
            if verdict == "Inconsistent":
                st["inconsistent_count"] += 1
                st["weighted_score"] -= int(round(disconfirmation_weight)) if float(disconfirmation_weight).is_integer() else disconfirmation_weight
                st["disconfirming_evidence_ids"].append(ev_id)
                group_votes[h["id"]].setdefault(src_group, []).append(
                    from_evidence(0.0, float(disconfirmation_weight), a=base_rate, W=2.0, claim_type="ach_hypothesis")
                )
            elif verdict == "Consistent":
                st["consistent_count"] += 1
                st["weighted_score"] += 1
                st["supporting_evidence_ids"].append(ev_id)
                group_votes[h["id"]].setdefault(src_group, []).append(
                    from_evidence(1.0, 0.0, a=base_rate, W=2.0, claim_type="ach_hypothesis")
                )
            else:
                st["neutral_count"] += 1

        if "Inconsistent" in verdict_set and len(verdict_set) >= 2:
            diag = "high"
        elif len(verdict_set) >= 2:
            diag = "medium"
        else:
            diag = "low"

        rows.append({
            "evidence_id": ev_id,
            "target": target,
            "source_group": src_group,
            "diagnosticity": diag,
            "cells": cells,
        })

    # Per Heuer's ACH: least-refuted hypothesis leads; tie-break by weighted_score and consistent_count.
    rankings = sorted(
        totals.values(),
        key=lambda r: (r["inconsistent_count"], -r["weighted_score"], -r["consistent_count"], r["hypothesis_id"]),
    )
    for rank_idx, r in enumerate(rankings, start=1):
        hid = r["hypothesis_id"]
        groups = group_votes[hid]
        indep_ops = [averaging_fuse(ops, base_rate=base_rate) for _, ops in sorted(groups.items())]
        h_op = cumulative_fuse(
            indep_ops,
            base_rate=base_rate,
            claim_type="ach_hypothesis",
            independence_mode="grouped_average_then_cumulative",
        )
        op_dict = h_op.to_dict()
        gate = gate_opinion(h_op, b_min=0.60, u_max=0.35, p_max=0.35)
        r["rank"] = rank_idx
        r["analytical_judgment"] = True
        r["effective_source_groups"] = len(indep_ops)
        r["disconfirmation_weight"] = disconfirmation_weight
        r["hypothesis_opinion"] = op_dict
        r["confidence_interval"] = op_dict["interval"]
        r["gate"] = gate
        r["gate_verdict"] = gate["decision"]

    cov = CoverageDeclaration.complete(scope="records")
    facets = {
        "ach_matrix": make_facet(
            "ach_matrix",
            {
                "envelope_count": len(envelopes),
                "hypothesis_count": len(norm_hyps),
                "disconfirmation_weight": disconfirmation_weight,
                "post_merge_verified": post_merge_verified,
                "excluded_meta_evidence_ids": excluded_meta_ids,
                "hypotheses": [{"id": h["id"], "label": h["label"]} for h in norm_hyps],
                "rankings": rankings,
                "matrix_rows": rows,
                "leading_hypothesis_id": rankings[0]["hypothesis_id"] if rankings else None,
            },
            coverage=cov,
            item_count=len(norm_hyps),
        )
    }
    sigs = [
        make_signature(
            "ach_hypothesis_rank",
            f"#{r['rank']} {r['hypothesis_id']}",
            {"inconsistent_count": r["inconsistent_count"], "weighted_score": r["weighted_score"], "inferred": True},
        )
        for r in rankings
    ]
    art = make_artifact(
        "<ach_matrix>",
        sha256_hex(canonical_json([h["id"] for h in norm_hyps]) + "|" + ",".join(r["evidence_id"] for r in rows)),
        len(envelopes),
        "osint_ach_matrix",
        f"ACH matrix: {len(norm_hyps)} hypotheses vs. {len(rows)} evidence items",
    )
    return build_envelope(
        artifact=art,
        facets=facets,
        signatures=sigs,
        tool="build_ach_matrix",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(),
        budgets=b,
    )


def render_ach_markdown_table(ach_envelope_or_data: dict[str, Any]) -> str:
    """Render an ACH rankings & disconfirming-evidence Markdown section."""
    if "facets" in ach_envelope_or_data:
        data = ((ach_envelope_or_data.get("facets") or {}).get("ach_matrix") or {}).get("data") or {}
    else:
        data = ach_envelope_or_data
    rankings = data.get("rankings") or []
    if not rankings:
        return "- No ACH hypotheses scored."
    lines = [
        "| Rank | Hypothesis | Inconsistent (`-2`) | Consistent (`+1`) | Score | Belief `[b, b+u]` (`u`) | Disconfirming Evidence IDs |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    for r in rankings:
        disconf = ", ".join(f"`{eid}`" for eid in (r.get("disconfirming_evidence_ids") or [])[:6]) or "*(none)*"
        label = str(r.get("label") or "").replace("|", "\\|")
        op = r.get("hypothesis_opinion") or {}
        if op:
            iv = op.get("interval") or [0.0, 1.0]
            iv_str = f"`[{iv[0]:.2f}, {iv[1]:.2f}]` (`u={op.get('u', 1.0):.2f}` {r.get('gate_verdict', '')})"
        else:
            iv_str = "n/a"
        lines.append(
            f"| #{r.get('rank')} | `{r.get('hypothesis_id')}` {label} | {r.get('inconsistent_count')} "
            f"| {r.get('consistent_count')} | {r.get('weighted_score')} | {iv_str} | {disconf} |"
        )
    return "\n".join(lines)
