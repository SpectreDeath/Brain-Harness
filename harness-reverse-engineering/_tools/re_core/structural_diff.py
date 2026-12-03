"""Diffoscope-style recursive structural container/binary facet diff & HTML side-by-side brief."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .envelope import canonical_json, sha256_hex
from .html_brief import esc, meta_grid, render_page, section, table


def structural_diff_envelopes(left_env: dict[str, Any], right_env: dict[str, Any]) -> dict[str, Any]:
    """Compare two canonical envelopes recursively by facet with 3-valued status (unchanged/changed/unknown)."""
    lf = left_env.get("facets") or {}
    rf = right_env.get("facets") or {}
    all_names = sorted(set(lf) | set(rf))
    facet_diffs: list[dict[str, Any]] = []
    statuses: set[str] = set()

    for fname in all_names:
        le = lf.get(fname)
        re_ = rf.get(fname)
        l_avail = bool((le or {}).get("availability", {}).get("available", False))
        r_avail = bool((re_ or {}).get("availability", {}).get("available", False))
        l_cov = (le or {}).get("coverage") or {}
        r_cov = (re_ or {}).get("coverage") or {}

        if not l_avail or not r_avail or l_cov.get("status") == "unknown" or r_cov.get("status") == "unknown":
            status = "unknown"
            note = "Facet missing or unavailable on at least one side"
        else:
            ld_hash = sha256_hex(canonical_json((le or {}).get("data")))
            rd_hash = sha256_hex(canonical_json((re_ or {}).get("data")))
            if ld_hash == rd_hash and not l_cov.get("truncated") and not r_cov.get("truncated"):
                status = "unchanged"
                note = "Exact structural data match"
            elif ld_hash != rd_hash:
                status = "changed"
                note = "Facet content diverged"
            else:
                status = "unknown"
                note = "Matching prefixes under truncated coverage cannot prove identity"
        statuses.add(status)
        facet_diffs.append({
            "facet": fname,
            "status": status,
            "left_state": (le or {}).get("state", "missing"),
            "right_state": (re_ or {}).get("state", "missing"),
            "note": note,
        })

    if "changed" in statuses:
        overall = "changed"
    elif "unknown" in statuses or not statuses:
        overall = "unknown"
    else:
        overall = "unchanged"

    body = {
        "schema": "re_core.structural_diff/1",
        "overall_status": overall,
        "left": left_env.get("artifact"),
        "right": right_env.get("artifact"),
        "facet_diffs": facet_diffs,
    }
    body["summary_digest"] = sha256_hex(canonical_json(body))
    return body


def render_structural_diff_html(diff_report: dict[str, Any]) -> str:
    """Render XSS-safe dark-mode side-by-side HTML diff brief via html_brief."""
    l_art = diff_report.get("left") or {}
    r_art = diff_report.get("right") or {}
    meta = [
        ("Overall Status", str(diff_report.get("overall_status")).upper()),
        ("Left Target", str(l_art.get("path"))),
        ("Right Target", str(r_art.get("path"))),
        ("Left Kind", str(l_art.get("detected_kind"))),
        ("Right Kind", str(r_art.get("detected_kind"))),
        ("Summary Digest", str(diff_report.get("summary_digest"))[:24] + "..."),
    ]
    rows = [
        [d["facet"], d["status"].upper(), d["left_state"], d["right_state"], d["note"]]
        for d in diff_report.get("facet_diffs", [])
    ]
    sections_html = [
        section("Structural Diff Summary", meta_grid(meta)),
        section("Facet-by-Facet Delta", table(["Facet", "Status", "Left State", "Right State", "Detail"], rows)),
    ]
    return render_page(f"Structural Diff: {esc(l_art.get('path', 'left'))} vs {esc(r_art.get('path', 'right'))}", heading="Recursive Structural Diff", sections=sections_html)
