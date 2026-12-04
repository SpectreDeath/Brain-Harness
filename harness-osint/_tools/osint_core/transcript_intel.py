"""Timed spoken transcript & broadcast caption OSINT parser (YouTube JSON, WebVTT, SRT)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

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

PLUGIN = "osint_core.transcript_intel"

_TIME_CUE_RX = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_TAG_RX = re.compile(r"<[^>]{1,64}>")
_SPEAKER_RX = re.compile(r"^(?:>>\s*)?([A-Z][A-Z0-9 ._-]{1,32}):\s+(.+)$")
_URL_RX = re.compile(r"https?://[^\s\"'<>)\]]{4,256}")


def _cue_to_sec(h: str | None, m: str, s: str, ms: str) -> float:
    return round(int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0, 3)


def inspect_transcript(
    path_or_text: str | Path,
    *,
    keyword: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse YouTube Transcript Fetcher JSON, WebVTT (.vtt), or SRT (.srt) captions with timestamp citations."""
    b = budgets or Budgets()
    p = Path(path_or_text)
    if p.exists() and p.is_file():
        raw = bounded_read_bytes(p, b.max_bytes, operation="transcript")
        label = str(p)
    else:
        raise TargetFailure("selection", f"Transcript file {path_or_text!r} does not exist", operation="transcript", path=p)

    text = raw.decode("utf-8", errors="replace").lstrip("\ufeff \t\r\n")
    segments: list[dict[str, Any]] = []
    fmt = "unknown"
    video_id: str | None = None
    unavail_reason: str | None = None
    truncated = False
    omitted = 0

    if text.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"invalid transcript JSON: {exc}", operation="transcript", path=p) from exc
        if not isinstance(doc, dict):
            raise TargetFailure("malformed", "transcript JSON must be an object", operation="transcript", path=p)
        fmt = "youtube_json"
        video_id = doc.get("video_id")
        if doc.get("status") == "error" or doc.get("captions_available") is False:
            unavail_reason = f"{doc.get('error_code', 'UNAVAILABLE')}: {doc.get('error', 'transcript unavailable')}"
        else:
            raw_segs = doc.get("transcript") if isinstance(doc.get("transcript"), list) else []
            if len(raw_segs) > b.max_records:
                truncated = True
                omitted = len(raw_segs) - b.max_records
            for seg in raw_segs[: b.max_records]:
                if not isinstance(seg, dict):
                    continue
                clean_t, _ = redact_sensitive_text(_TAG_RX.sub("", str(seg.get("text") or "")).strip())
                if clean_t:
                    segments.append({
                        "start_s": float(seg.get("start") or 0.0),
                        "duration_s": float(seg.get("duration") or 0.0),
                        "text": clean_t,
                    })
    elif text.startswith("WEBVTT") or _TIME_CUE_RX.search(text[:2048]):
        fmt = "webvtt" if text.startswith("WEBVTT") else "srt"
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            m = _TIME_CUE_RX.search(lines[i])
            if not m:
                i += 1
                continue
            start_s = _cue_to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
            end_s = _cue_to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
            i += 1
            cue_lines: list[str] = []
            while i < len(lines) and lines[i].strip():
                cue_lines.append(_TAG_RX.sub("", lines[i]).strip())
                i += 1
            joined = " ".join(c for c in cue_lines if c)
            clean_t, _ = redact_sensitive_text(joined)
            if clean_t:
                if len(segments) >= b.max_records:
                    truncated = True
                    omitted += 1
                else:
                    segments.append({"start_s": start_s, "duration_s": round(max(0.0, end_s - start_s), 3), "text": clean_t})
    else:
        raise TargetFailure("unrecognized", "expected YouTube transcript JSON, WebVTT, or SRT cues", operation="transcript", path=p)

    if unavail_reason:
        facets = {"transcript": make_facet("transcript", availability=FacetAvailability(False, unavail_reason))}
        art = make_artifact(label, sha256_hex(raw), len(raw), "osint_transcript", f"Transcript unavailable ({video_id or fmt})")
        return build_envelope(artifact=art, facets=facets, signatures=[], tool="transcript_intel", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)

    speakers: set[str] = set()
    urls: set[str] = set()
    hits: list[dict[str, Any]] = []
    kw_low = keyword.lower() if keyword else None

    for seg in segments:
        sp = _SPEAKER_RX.match(seg["text"])
        if sp:
            speakers.add(sp.group(1).strip())
        for u in _URL_RX.findall(seg["text"]):
            urls.add(u)
        if kw_low and kw_low in seg["text"].lower():
            hits.append({"start_s": seg["start_s"], "citation": f"[t={seg['start_s']}s]", "excerpt": seg["text"][:240]})

    domains = sorted({urlparse(u).netloc.lower() for u in urls if urlparse(u).netloc})
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="timeline", truncated=truncated) if truncated else CoverageDeclaration.complete(scope="timeline")
    data = {
        "format": fmt,
        "video_id": video_id,
        "segment_count": len(segments),
        "speakers": sorted(speakers),
        "mentioned_urls": sorted(urls)[:100],
        "mentioned_domains": domains[:100],
        "keyword_hits": hits[:100],
        "segments": segments[:500],
    }
    facets = {"transcript": make_facet("transcript", data, coverage=cov, item_count=len(segments))}
    sigs = [make_signature("transcript_speaker", sp, {}) for sp in sorted(speakers)[:16]]
    sigs.extend(make_signature("transcript_domain", d, {}) for d in domains[:16])
    art = make_artifact(label, sha256_hex(raw), len(raw), "osint_transcript", f"Transcript {fmt} ({len(segments)} cues)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="transcript_intel", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)
