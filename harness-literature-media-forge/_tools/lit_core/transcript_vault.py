"""Multimedia transcript parser, verbatim quote verification & Knowledge Vault minting."""

from __future__ import annotations

import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure

_VTT_CUE_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}[.,]\d{3})\s*\n(?P<text>(?:(?!\n\n).)+)",
    re.DOTALL,
)


def parse_transcript_segments(raw_text: str, *, budgets: Budgets | None = None) -> tuple[list[dict[str, str]], int]:
    """Parse VTT/SRT timestamp cues or timestamped lines into structured segments."""
    b = budgets or Budgets()
    segments: list[dict[str, str]] = []
    omitted = 0
    matches = list(_VTT_CUE_RE.finditer(raw_text))
    if matches:
        for idx, m in enumerate(matches):
            if idx < b.max_segments:
                cleaned = " ".join(ln.strip() for ln in m.group("text").splitlines() if ln.strip())
                segments.append({"start": m.group("start"), "end": m.group("end"), "text": cleaned})
            else:
                omitted += 1
        return segments, omitted

    for idx, line in enumerate(raw_text.splitlines()):
        stripped = line.strip()
        if not stripped or stripped.upper().startswith("WEBVTT"):
            continue
        if len(segments) < b.max_segments:
            segments.append({"start": f"line:{idx + 1}", "end": f"line:{idx + 1}", "text": stripped})
        else:
            omitted += 1
    return segments, omitted


def build_isnad_vault_item(
    raw_text: str,
    claims: list[dict[str, Any]],
    *,
    source_id: str,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify verbatim claim quotes against raw transcript text and mint an isnad-verified vault envelope."""
    b = budgets or Budgets()
    if not raw_text.strip():
        raise TargetFailure("selection", "Transcript text cannot be empty", operation="build_isnad_vault_item", path=source_id)

    segments, omitted = parse_transcript_segments(raw_text, budgets=b)
    flat_transcript = " ".join(seg["text"] for seg in segments)
    verified_claims: list[dict[str, Any]] = []
    unverified_quotes: list[str] = []

    for c in claims:
        quote = str(c.get("quote") or "").strip()
        claim_text = str(c.get("claim") or "").strip()
        if not quote or not claim_text:
            raise TargetFailure("malformed", "Each vault claim requires non-empty 'claim' and 'quote'", operation="build_isnad_vault_item")
        present = quote in raw_text or quote in flat_transcript
        anchor = next((s["start"] for s in segments if quote in s["text"]), None)
        entry = {
            "claim": claim_text,
            "quote": quote,
            "verified": present,
            "timestamp_anchor": anchor,
            "quote_sha256": sha256_hex(quote),
        }
        verified_claims.append(entry)
        if not present:
            unverified_quotes.append(quote)

    isnad_status = "VERIFIED" if verified_claims and not unverified_quotes else "UNVERIFIED"
    vault_id = "vault:" + sha256_hex(f"{source_id}:{len(segments)}:{len(verified_claims)}")[:16]
    data = {
        "vault_id": vault_id,
        "source_id": source_id,
        "segment_count": len(segments),
        "claim_count": len(verified_claims),
        "verified_count": sum(1 for c in verified_claims if c["verified"]),
        "unverified_quotes": unverified_quotes,
        "isnad_status": isnad_status,
        "claims": verified_claims,
    }
    cov = CoverageDeclaration(scope="transcript_vault", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("isnad_vault", vault_id, {"isnad_status": isnad_status})]
    return make_envelope(
        target_path=source_id,
        detected_kind="isnad_vault_item",
        facets={"transcript_vault": make_facet("transcript_vault", data, coverage=cov, item_count=len(verified_claims))},
        signatures=sigs,
        sha256=sha256_hex(raw_text),
    )
