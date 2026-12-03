"""Passive Phase 12 CAPA-lite capabilities, deobfuscation transforms & structural diff orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._cap_rules import analyze_capabilities_bytes
from ._deobf_transforms import apply_transform_chain, crib_xor_bytes, extract_stackstrings_heuristic
from .envelope import build_envelope, make_artifact, make_facet, make_signature
from .io_guard import Budgets, bounded_read_bytes, sanitize_path, sha256_file
from .structural_diff import render_structural_diff_html, structural_diff_envelopes
from .triage import triage_target


def analyze_capabilities(
    path: str | Path,
    *,
    extra_rules_path: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Evaluate CAPA-lite static capability rules + cryptographic constants without executing target."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="capabilities")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="capabilities_hash")
    res = analyze_capabilities_bytes(p, raw, extra_rules_path=Path(extra_rules_path) if extra_rules_path else None, max_records=b.max_records)
    art = make_artifact(sanitize_path(p), digest, len(raw), res["binary_kind"], f"Capabilities ({res['capability_count']} caps, {res['crypto_constant_count']} crypto)")
    facets = {
        "capabilities": make_facet("capabilities", res["capabilities"], item_count=res["capability_count"]),
        "crypto_constants": make_facet("crypto_constants", res["crypto_constants"], item_count=res["crypto_constant_count"]),
    }
    sigs = [make_signature("capability", c["id"], {"attack": c.get("attack")}) for c in res["capabilities"][:25]]
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="capability_deobf.capabilities", budgets=b)


def run_passive_deobfuscation(
    path: str | Path,
    *,
    chain: list[str] | None = None,
    key_hex: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run XOR crib search, FLOSS-style stackstring heuristic, and optional bounded decode chain."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="deobf")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="deobf_hash")
    xor_hits = crib_xor_bytes(raw)
    stack_hits = extract_stackstrings_heuristic(raw)
    chain_out = apply_transform_chain(raw, chain or [], key_hex=key_hex, max_decomp=b.max_member_bytes) if chain else None
    facets: dict[str, dict[str, Any]] = {
        "xor_crib_hits": make_facet("xor_crib_hits", xor_hits, item_count=len(xor_hits)),
        "stackstrings_heuristic": make_facet("stackstrings_heuristic", stack_hits, item_count=len(stack_hits)),
    }
    if chain_out is not None:
        facets["transform_output"] = make_facet("transform_output", chain_out)
    art = make_artifact(sanitize_path(p), digest, len(raw), "deobf-scan", f"XOR hits={len(xor_hits)}, stackstrings={len(stack_hits)}")
    return build_envelope(artifact=art, facets=facets, signatures=[make_signature("deobf", "passive_scan", {"xor_hits": len(xor_hits)})], tool="capability_deobf.deobf", budgets=b)


def diff_structures(
    left_path: str | Path,
    right_path: str | Path,
    *,
    render_html: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Perform deep Diffoscope-style recursive facet diff across two files or directories."""
    b = budgets or Budgets()
    l_env = triage_target(left_path, budgets=b)
    r_env = triage_target(right_path, budgets=b)
    diff_rep = structural_diff_envelopes(l_env, r_env)
    if render_html:
        out_p = Path(render_html)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(render_structural_diff_html(diff_rep), encoding="utf-8")
        diff_rep["html_brief"] = sanitize_path(out_p)
    return diff_rep
