"""Passive OSINT indicator extraction and hypothesis-flagged entity pivot correlation."""

from __future__ import annotations

from collections.abc import Sequence
import ipaddress
from pathlib import Path
import re
from typing import Any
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
from .io_guard import Budgets, bounded_read_bytes, redact_sensitive_text, sanitize_path

PLUGIN = "osint_core.entity_pivots"

_EMAIL_RX = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,16}\b")
_IMAGE_ASSET_TLDS = frozenset({"png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "bmp", "avif"})
_URL_RX = re.compile(r"https?://[^\s\"'<>)\]]{4,256}")
_IPV4_RX = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|1?\d\d?)\b")
_ONION_RX = re.compile(r"\b[a-z2-7]{56}\.onion\b")
_ETH_RX = re.compile(r"\b0x[a-fA-F0-9]{40}\b")
_PGP_CTX_RX = re.compile(r"(?i)(?:pgp|gpg|key\s*id|fingerprint)[^A-Za-z0-9]{0,16}(?:0x)?([A-F0-9]{16}|[A-F0-9]{40}|(?:[A-F0-9]{4}\s+){9}[A-F0-9]{4})\b")
_SOCIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github", re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9-]{2,39})(?:[/?#\s\"']|$)")),
    ("gitlab", re.compile(r"https?://(?:www\.)?gitlab\.com/([A-Za-z0-9_.-]{2,39})(?:[/?#\s\"']|$)")),
    ("x_twitter", re.compile(r"https?://(?:www\.)?(?:x\.com|twitter\.com)/([A-Za-z0-9_]{2,30})(?:[/?#\s\"']|$)")),
    ("reddit", re.compile(r"https?://(?:www\.)?reddit\.com/(?:user|u)/([A-Za-z0-9_-]{2,32})(?:[/?#\s\"']|$)")),
    ("youtube", re.compile(r"https?://(?:www\.)?youtube\.com/@([A-Za-z0-9_.-]{2,64})(?:[/?#\s\"']|$)")),
    ("telegram", re.compile(r"https?://(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,32})(?:[/?#\s\"']|$)")),
    ("linkedin", re.compile(r"https?://(?:www\.)?linkedin\.com/(?:in|company)/([A-Za-z0-9-]{2,64})(?:[/?#\s\"']|$)")),
    ("bluesky", re.compile(r"https?://bsky\.app/profile/([A-Za-z0-9._-]{3,128})(?:[/?#\s\"']|$)")),
    ("mastodon", re.compile(r"https?://(?:[A-Za-z0-9.-]*mastodon[A-Za-z0-9.-]*|fosstodon\.org|infosec\.exchange)/@([A-Za-z0-9_]{2,64})(?:[/?#\s\"']|$)")),
    ("keybase", re.compile(r"https?://(?:www\.)?keybase\.io/([A-Za-z0-9_]{2,32})(?:[/?#\s\"']|$)")),
    ("pypi", re.compile(r"https?://pypi\.org/user/([A-Za-z0-9._-]{2,64})(?:[/?#\s\"']|$)")),
    ("npm", re.compile(r"https?://(?:www\.)?npmjs\.com/~([A-Za-z0-9._-]{2,64})(?:[/?#\s\"']|$)")),
)


def _valid_osint_email(email: str) -> bool:
    dom = email.split("@", 1)[1].lower()
    tld = dom.rsplit(".", 1)[-1]
    return tld not in _IMAGE_ASSET_TLDS and not re.match(r"^\d+x\.", email.split("@", 1)[1].lower())


def extract_indicators_from_bytes(
    raw: bytes,
    *,
    target_label: str = "<bytes>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Extract redacted OSINT indicators (URLs, domains, emails, handles, public IPs, crypto, onion hosts)."""
    b = budgets or Budgets()
    decoded = raw[: b.max_bytes].decode("utf-8", errors="replace")
    scrubbed, redaction_hits = redact_sensitive_text(decoded)
    cap = min(b.max_records, 500)

    urls = sorted(set(_URL_RX.findall(scrubbed)))[:cap]
    domains = sorted({urlparse(u).netloc.lower().split(":")[0] for u in urls if urlparse(u).netloc})[:cap]
    emails = sorted({e for e in _EMAIL_RX.findall(scrubbed) if _valid_osint_email(e)})[:cap]

    public_ipv4: list[str] = []
    non_public_ipv4: list[str] = []
    for ip_str in sorted(set(_IPV4_RX.findall(scrubbed)))[:cap]:
        ip_obj = ipaddress.IPv4Address(ip_str)
        if ip_obj.is_global and not (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast):
            public_ipv4.append(ip_str)
        else:
            non_public_ipv4.append(ip_str)

    onions = sorted(set(_ONION_RX.findall(scrubbed)))[:cap]
    eth_addrs = sorted(set(_ETH_RX.findall(scrubbed)))[:cap]
    pgp_fprs = sorted({"".join(m.group(1).split()).upper() for m in _PGP_CTX_RX.finditer(scrubbed)})[:cap]

    handles: list[dict[str, str]] = []
    seen_h: set[tuple[str, str]] = set()
    for platform, rx in _SOCIAL_PATTERNS:
        for m in rx.finditer(scrubbed):
            h = m.group(1)
            if h.lower() in ("home", "explore", "search", "share", "intent", "watch", "features", "about", "login", "signup"):
                continue
            key = (platform, h.lower())
            if key not in seen_h and len(handles) < cap:
                seen_h.add(key)
                handles.append({"platform": platform, "handle": h})

    data = {
        "urls": urls,
        "domains": domains,
        "emails": emails,
        "ipv4_addresses": public_ipv4,
        "non_public_ipv4_addresses": non_public_ipv4,
        "social_handles": handles,
        "onion_hosts": onions,
        "eth_addresses": eth_addrs,
        "pgp_fingerprints": pgp_fprs,
        "redaction_rules_triggered": sorted(set(redaction_hits)),
    }
    total = len(urls) + len(emails) + len(public_ipv4) + len(handles) + len(onions) + len(eth_addrs) + len(pgp_fprs)
    facets = {
        "osint_indicators": make_facet(
            "osint_indicators",
            data,
            coverage=CoverageDeclaration.complete(scope="indicators"),
            item_count=total,
        )
    }
    sigs: list[dict[str, Any]] = []
    for dom in domains[:24]:
        sigs.append(make_signature("domain", dom, {}))
    for h_obj in handles[:24]:
        sigs.append(make_signature("social_handle", f"{h_obj['platform']}:{h_obj['handle']}", {}))

    art = make_artifact(target_label, sha256_hex(raw), len(raw), "osint_indicators", f"Extracted OSINT indicators ({total})", mime_type="text/plain")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="extract_osint_indicators", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)


def extract_osint_indicators(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="indicators")
    return extract_indicators_from_bytes(raw, target_label=str(p), budgets=b)


def _envelope_entities(env: dict[str, Any]) -> dict[str, set[str]]:
    """Extract normalized pivot keys from any OSINT envelope."""
    domains: set[str] = set()
    emails: set[str] = set()
    handles: set[str] = set()
    authors: set[str] = set()
    gps_bins: set[str] = set()

    facets = env.get("facets") or {}
    ind = (facets.get("osint_indicators") or {}).get("data") or {}
    domains.update(str(d).lower() for d in ind.get("domains") or [])
    emails.update(str(e).lower() for e in ind.get("emails") or [])
    handles.update(f"{h['platform']}:{h['handle'].lower()}" for h in ind.get("social_handles") or [] if isinstance(h, dict))

    rdap = (facets.get("rdap_registration") or {}).get("data") or {}
    if rdap.get("name"):
        domains.add(str(rdap["name"]).lower())
    for ns in rdap.get("nameservers") or []:
        domains.add(str(ns).lower())

    dns_d = (facets.get("dns_records") or {}).get("data") or {}
    if dns_d.get("domain"):
        domains.add(str(dns_d["domain"]).lower())

    ct_d = (facets.get("ct_certificates") or {}).get("data") or {}
    for sub in ct_d.get("unique_subdomains") or []:
        domains.add(str(sub).lstrip("*.").lower())

    ws = (facets.get("web_surface") or {}).get("data") or {}
    for host in ws.get("external_hosts") or []:
        domains.add(str(host).lower())
    trackers: set[str] = {f"{t['kind']}:{t['id']}" for t in ws.get("tracker_ids") or [] if isinstance(t, dict) and t.get("id")}

    tls_d = (facets.get("tls_certificate") or {}).get("data") or {}
    for san in tls_d.get("all_sans") or []:
        domains.add(str(san).lstrip("*.").lower())

    gh = (facets.get("github_profile") or {}).get("data") or {}
    if gh.get("login"):
        handles.add(f"github:{str(gh['login']).lower()}")
    if gh.get("email"):
        emails.add(str(gh["email"]).lower())
    if gh.get("blog_domain"):
        domains.add(str(gh["blog_domain"]).lower())
    for ca in gh.get("commit_author_pivots") or []:
        if isinstance(ca, dict) and ca.get("email") and not ca.get("is_github_noreply"):
            emails.add(str(ca["email"]).lower())

    pkg = (facets.get("package_registry") or {}).get("data") or {}
    for em in pkg.get("emails") or []:
        emails.add(str(em).lower())

    corp = (facets.get("corporate_filing") or {}).get("data") or {}
    if corp.get("legal_name"):
        authors.add(str(corp["legal_name"]))
    for rec in corp.get("records") or []:
        if isinstance(rec, dict) and rec.get("legal_name"):
            authors.add(str(rec["legal_name"]))

    fa = (facets.get("federal_awards") or {}).get("data") or {}
    for aw in fa.get("awards") or []:
        if isinstance(aw, dict):
            for k in ("recipient_name", "parent_recipient_name"):
                if aw.get(k):
                    authors.add(str(aw[k]))

    np990 = (facets.get("nonprofit_990") or {}).get("data") or {}
    if np990.get("name"):
        authors.add(str(np990["name"]))

    dk = (facets.get("court_dockets") or {}).get("data") or {}
    for item in dk.get("dockets") or []:
        if isinstance(item, dict):
            for party in item.get("parties") or []:
                authors.add(str(party))

    inf = (facets.get("influence_filings") or {}).get("data") or {}
    for ent in inf.get("entities") or []:
        authors.add(str(ent))

    tab = (facets.get("tabular_profile") or {}).get("data") or {}
    for d in tab.get("extracted_domains") or []:
        domains.add(str(d).lower())
    for e in tab.get("extracted_emails") or []:
        emails.add(str(e).lower())

    tr = (facets.get("transcript") or {}).get("data") or {}
    for d in tr.get("mentioned_domains") or []:
        domains.add(str(d).lower())
    for sp in tr.get("speakers") or []:
        authors.add(str(sp))

    em = (facets.get("email_headers") or {}).get("data") or {}
    for hh in em.get("hop_hosts") or []:
        domains.add(str(hh).lower())

    pgp = (facets.get("pgp_public_key") or {}).get("data") or {}
    for uid in pgp.get("user_ids") or []:
        for m in _EMAIL_RX.findall(str(uid)):
            emails.add(m.lower())

    meta = (facets.get("document_metadata") or {}).get("data") or {}
    for key in ("Artist", "CameraOwnerName", "Author", "Creator"):
        if meta.get(key):
            authors.add(str(meta[key]))
    info = meta.get("info_fields") if isinstance(meta.get("info_fields"), dict) else {}
    for key in ("Author", "Creator"):
        if info.get(key):
            authors.add(str(info[key]))
    props = meta.get("properties") if isinstance(meta.get("properties"), dict) else {}
    for key in ("creator", "lastModifiedBy", "initial-creator"):
        if props.get(key):
            authors.add(str(props[key]))

    gps = (facets.get("gps_coordinates") or {}).get("data") or {}
    if isinstance(gps, dict) and gps.get("latitude") is not None and gps.get("longitude") is not None:
        gps_bins.add(f"{round(float(gps['latitude']), 2)},{round(float(gps['longitude']), 2)}")

    return {"domain": domains, "email": emails, "handle": handles, "author": authors, "tracker": trackers, "gps_area": gps_bins}


def extract_envelope_entities(env: dict[str, Any]) -> dict[str, set[str]]:
    """Public wrapper returning extracted entity/identifier sets from one sealed envelope."""
    return _envelope_entities(env)


def correlate_entity_pivots(envelopes: Sequence[dict[str, Any]], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Produce explicit hypothesis-flagged (``inferred: true``) entity pivot links across envelopes."""
    b = budgets or Budgets()
    inverted: dict[tuple[str, str], list[dict[str, str]]] = {}

    for env in envelopes:
        ev_id = str(env.get("evidence_id") or "ev:unknown")
        target = sanitize_path(str((env.get("artifact") or {}).get("path") or "artifact"))
        ents = _envelope_entities(env)
        for etype, vals in ents.items():
            for val in sorted(vals):
                inverted.setdefault((etype, val), []).append({"evidence_id": ev_id, "target": target})

    pivots: list[dict[str, Any]] = []
    for (etype, val), refs in sorted(inverted.items()):
        unique_evs = sorted({r["evidence_id"] for r in refs})
        if len(unique_evs) >= 2:
            pivots.append({
                "pivot_type": f"shared_{etype}",
                "value": val,
                "evidence_ids": unique_evs,
                "targets": sorted({r["target"] for r in refs}),
                "basis": f"Exact string/bin match on {etype} across {len(unique_evs)} distinct evidence envelopes",
                "inferred": True,
            })

    cov = CoverageDeclaration.complete(scope="records")
    facets = {
        "entity_pivots": make_facet(
            "entity_pivots",
            {"envelope_count": len(envelopes), "pivot_count": len(pivots), "pivots": pivots[: b.max_records]},
            coverage=cov,
            item_count=len(pivots),
        )
    }
    sigs = [make_signature("entity_pivot", f"{p['pivot_type']}:{p['value']}", {"inferred": True, "count": len(p["evidence_ids"])}) for p in pivots[:32]]
    art = make_artifact("<entity_correlation>", sha256_hex(",".join(sorted(str(e.get("evidence_id")) for e in envelopes))), len(envelopes), "osint_correlation", f"Entity correlation ({len(envelopes)} envelopes, {len(pivots)} pivots)")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="correlate_entity_pivots", plugin=PLUGIN, source_provenance=make_source_provenance(), budgets=b)
