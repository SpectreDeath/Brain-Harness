"""Passive infrastructure OSINT parsers & opt-in live HTTPS collectors (RDAP, DoH DNS, CT logs, Web surface)."""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
from typing import Any, Iterable
from urllib.parse import quote, urlparse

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
from .io_guard import (
    BudgetExceededError,
    Budgets,
    TargetFailure,
    bounded_http_get,
    bounded_read_bytes,
    redact_sensitive_text,
)

PLUGIN = "osint_core.infra_recon"

DNS_TYPE_NAMES: dict[int, str] = {
    1: "A",
    2: "NS",
    5: "CNAME",
    6: "SOA",
    12: "PTR",
    15: "MX",
    16: "TXT",
    28: "AAAA",
    257: "CAA",
}


def _load_input_bytes(target_or_path: str | Path, *, live: bool, live_url: str, operation: str, budgets: Budgets) -> tuple[bytes, dict[str, Any]]:
    p = Path(target_or_path)
    if not live:
        if p.exists() and p.is_file():
            data = bounded_read_bytes(p, budgets.max_bytes, operation=operation)
            return data, make_source_provenance(source_mode="offline_capture", source_url=None)
        text = str(target_or_path).strip()
        if text.startswith(("{", "[")):
            return text.encode("utf-8"), make_source_provenance(source_mode="offline_capture", source_url=None)
        if not p.exists():
            raise TargetFailure(
                "selection",
                f"Offline file {target_or_path!r} does not exist (pass --live to query {live_url})",
                operation=operation,
                path=p,
            )
    resp = bounded_http_get(live_url, budgets=budgets, operation=operation)
    prov = make_source_provenance(
        source_mode="cached" if resp.get("cached") else "live",
        source_url=resp["url"],
        fetched_at_utc=resp["fetched_at_utc"],
        ttl_seconds=budgets.cache_ttl_seconds,
        fallback_reason="response truncated at max_fetch_bytes" if resp["truncated"] else None,
    )
    return resp["body"], prov


def _extract_vcard_summary(vcard_array: Any, *, redact_pii: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not (isinstance(vcard_array, list) and len(vcard_array) == 2 and vcard_array[0] == "vcard" and isinstance(vcard_array[1], list)):
        return out
    for item in vcard_array[1]:
        if not (isinstance(item, list) and len(item) >= 4):
            continue
        key = str(item[0]).lower()
        val = item[3]
        if isinstance(val, list):
            val = " ".join(str(x) for x in val if x)
        sval = str(val)
        if key in ("fn", "org", "kind"):
            out[key] = sval
        elif key in ("email", "tel", "adr"):
            if redact_pii:
                if key == "email" and "@" in sval:
                    domain = sval.split("@", 1)[1]
                    out.setdefault("email_domains", []).append(domain)
                out[f"{key}_present"] = True
            else:
                out.setdefault(key, []).append(sval)
    return out


def inspect_rdap(
    target_or_path: str | Path,
    *,
    live: bool = False,
    redact_pii: bool = True,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse an offline RDAP JSON capture or fetch public RDAP registration metadata when ``live=True``."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    is_ip = bool(re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}|[0-9a-fA-F:]+:[0-9a-fA-F:]*", t_str))
    live_url = f"https://rdap.org/{'ip' if is_ip else 'domain'}/{quote(t_str)}" if live else "https://rdap.org/"
    raw, prov = _load_input_bytes(target_or_path, live=live, live_url=live_url, operation="rdap", budgets=b)

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid RDAP JSON: {exc}", operation="rdap", format="rdap") from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "RDAP root must be a JSON object", operation="rdap", format="rdap")

    obj_class = str(doc.get("objectClassName") or ("ip network" if "startAddress" in doc else "domain"))
    handle = doc.get("handle")
    ldh_name = doc.get("ldhName") or doc.get("unicodeName") or doc.get("name")
    statuses = [str(s) for s in (doc.get("status") or [])]
    nameservers = [
        str(ns.get("ldhName") or ns.get("unicodeName") or "")
        for ns in (doc.get("nameservers") or [])
        if isinstance(ns, dict)
    ]
    events = {
        str(ev.get("eventAction")): str(ev.get("eventDate"))
        for ev in (doc.get("events") or [])
        if isinstance(ev, dict) and ev.get("eventAction")
    }
    entities: list[dict[str, Any]] = []
    for ent in (doc.get("entities") or [])[: b.max_records]:
        if not isinstance(ent, dict):
            continue
        entities.append({
            "handle": ent.get("handle"),
            "roles": [str(r) for r in (ent.get("roles") or [])],
            "vcard": _extract_vcard_summary(ent.get("vcardArray"), redact_pii=redact_pii),
        })

    secure_dns = doc.get("secureDNS") if isinstance(doc.get("secureDNS"), dict) else {}
    data = {
        "object_class": obj_class,
        "handle": handle,
        "name": ldh_name,
        "statuses": statuses,
        "nameservers": [n for n in nameservers if n],
        "events": events,
        "entities": entities,
        "dnssec_signed": secure_dns.get("delegationSigned"),
        "start_address": doc.get("startAddress"),
        "end_address": doc.get("endAddress"),
        "country": doc.get("country"),
        "pii_redacted": redact_pii,
    }
    cov = CoverageDeclaration.partial(truncated=True) if prov.get("fallback_reason") else CoverageDeclaration.complete()
    facets = {"rdap_registration": make_facet("rdap_registration", data, coverage=cov, item_count=len(entities) + len(nameservers))}
    sigs = [make_signature("rdap_entity", str(ldh_name or handle or "rdap"), {"object_class": obj_class, "statuses": statuses[:4]})]
    for ns in data["nameservers"][:16]:
        sigs.append(make_signature("nameserver", ns, {}))

    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_rdap", f"RDAP {obj_class}: {ldh_name or handle or 'capture'}")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="infra_rdap", plugin=PLUGIN, source_provenance=prov, budgets=b)


def _parse_dns_answers(doc: dict[str, Any], max_records: int) -> list[dict[str, Any]]:
    answers: list[dict[str, Any]] = []
    for rec in (doc.get("Answer") or doc.get("records") or [])[:max_records]:
        if not isinstance(rec, dict):
            continue
        rtype_raw = rec.get("type")
        if isinstance(rtype_raw, int):
            rtype = DNS_TYPE_NAMES.get(rtype_raw, f"TYPE{rtype_raw}")
        else:
            rtype = str(rtype_raw or "").upper()
        answers.append({
            "name": str(rec.get("name") or "").rstrip("."),
            "type": rtype,
            "ttl": rec.get("TTL", rec.get("ttl")),
            "data": str(rec.get("data") or ""),
        })
    return answers


def _parse_spf_directives(spf_record: str) -> dict[str, Any]:
    tokens = spf_record.split()
    includes: list[str] = []
    ip4s: list[str] = []
    ip6s: list[str] = []
    mechanisms: list[str] = []
    redirect: str | None = None
    all_qualifier: str | None = None
    for tok in tokens[1:]:
        low = tok.lower()
        if low.startswith("include:"):
            includes.append(tok.split(":", 1)[1])
        elif low.startswith("ip4:"):
            ip4s.append(tok.split(":", 1)[1])
        elif low.startswith("ip6:"):
            ip6s.append(tok.split(":", 1)[1])
        elif low.startswith("redirect="):
            redirect = tok.split("=", 1)[1]
        elif low.endswith("all") and len(low) <= 4:
            all_qualifier = tok
        else:
            mechanisms.append(tok)
    return {
        "raw": spf_record,
        "includes": includes,
        "ip4": ip4s,
        "ip6": ip6s,
        "redirect": redirect,
        "all_qualifier": all_qualifier,
        "permissive_all": all_qualifier in ("+all", "?all"),
        "other_mechanisms": mechanisms,
    }


def inspect_dns(
    target_or_path: str | Path,
    *,
    record_types: Iterable[str] = ("A", "AAAA", "MX", "TXT", "NS", "CNAME"),
    live: bool = False,
    provider: str = "cloudflare",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse DoH JSON DNS answers (or query Cloudflare/Google DoH if ``live=True``) + SPF/DMARC posture."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip().rstrip(".")
    answers: list[dict[str, Any]] = []
    raw_chunks: list[bytes] = []
    truncated = False
    prov = make_source_provenance(source_mode="offline_capture")

    if not live:
        url_hint = f"https://cloudflare-dns.com/dns-query?name={quote(t_str)}&type=A"
        raw, prov = _load_input_bytes(target_or_path, live=False, live_url=url_hint, operation="dns", budgets=b)
        raw_chunks.append(raw)
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TargetFailure("malformed", f"invalid DNS JSON: {exc}", operation="dns", format="doh-json") from exc
        if isinstance(doc, list):
            for part in doc:
                if isinstance(part, dict):
                    answers.extend(_parse_dns_answers(part, b.max_records - len(answers)))
        elif isinstance(doc, dict):
            answers.extend(_parse_dns_answers(doc, b.max_records))
        else:
            raise TargetFailure("malformed", "DNS JSON must be object or list", operation="dns", format="doh-json")
    else:
        for rtype in record_types:
            rt = str(rtype).strip().upper()
            qname = f"_dmarc.{t_str}" if rt == "DMARC" else t_str
            qtype = "TXT" if rt == "DMARC" else rt
            if provider == "google":
                url = f"https://dns.google/resolve?name={quote(qname)}&type={quote(qtype)}"
            else:
                url = f"https://cloudflare-dns.com/dns-query?name={quote(qname)}&type={quote(qtype)}"
            resp = bounded_http_get(url, budgets=b, accept="application/dns-json", operation="dns-doh")
            raw_chunks.append(resp["body"])
            truncated = truncated or resp["truncated"]
            prov = make_source_provenance(
                source_mode="cached" if resp.get("cached") else "live",
                source_url=resp["url"],
                fetched_at_utc=resp["fetched_at_utc"],
                ttl_seconds=b.cache_ttl_seconds,
            )
            doc = json.loads(resp["body"].decode("utf-8", errors="replace"))
            if isinstance(doc, dict):
                answers.extend(_parse_dns_answers(doc, max(0, b.max_records - len(answers))))

    txt_values = [a["data"].strip('"') for a in answers if a["type"] == "TXT"]
    spf_records = [v for v in txt_values if "v=spf1" in v.lower()]
    spf_parsed = [_parse_spf_directives(s) for s in spf_records]
    dmarc_records = [a["data"].strip('"') for a in answers if a["type"] == "TXT" and ("v=dmarc1" in a["data"].lower() or a["name"].startswith("_dmarc."))]
    caa_records = [a["data"] for a in answers if a["type"] == "CAA"]
    bimi_records = [a["data"].strip('"') for a in answers if a["type"] == "TXT" and "v=bimi1" in a["data"].lower()]
    has_txt_coverage = any(a["type"] == "TXT" for a in answers) or (live and "TXT" in [str(x).upper() for x in record_types])

    cov = CoverageDeclaration.partial(truncated=True, scope="records") if truncated else CoverageDeclaration.complete(scope="records")
    dns_facet = make_facet(
        "dns_records",
        {"domain": t_str, "record_count": len(answers), "records": answers, "caa_records": caa_records},
        coverage=cov,
        item_count=len(answers),
    )
    if has_txt_coverage:
        email_auth_facet = make_facet(
            "email_auth_posture",
            {
                "spf": spf_records,
                "spf_parsed": spf_parsed,
                "dmarc": dmarc_records,
                "bimi": bimi_records,
                "has_spf": bool(spf_records),
                "has_dmarc": bool(dmarc_records),
                "permissive_spf": any(p["permissive_all"] for p in spf_parsed),
            },
            coverage=cov,
            item_count=len(spf_records) + len(dmarc_records) + len(bimi_records),
        )
    else:
        email_auth_facet = make_facet(
            "email_auth_posture",
            availability=FacetAvailability(False, "no TXT/DMARC queries present in captured DNS payload"),
        )

    all_raw = b"\n".join(raw_chunks)
    sigs = [make_signature("dns_record", f"{a['type']}:{a['data'][:80]}", {"name": a["name"]}) for a in answers[:32]]
    artifact = make_artifact(str(target_or_path), sha256_hex(all_raw), len(all_raw), "osint_dns", f"DNS/DoH records ({len(answers)})")
    return build_envelope(
        artifact=artifact,
        facets={"dns_records": dns_facet, "email_auth_posture": email_auth_facet},
        signatures=sigs,
        tool="infra_dns",
        plugin=PLUGIN,
        source_provenance=prov,
        budgets=b,
    )


def inspect_ct_logs(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse ``crt.sh`` Certificate Transparency JSON (or query live when ``live=True``)."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip().lower()
    live_url = f"https://crt.sh/?q={quote('%.' + t_str)}&output=json"
    raw, prov = _load_input_bytes(target_or_path, live=live, live_url=live_url, operation="ct-logs", budgets=b)

    try:
        entries = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid Certificate Transparency JSON: {exc}", operation="ct-logs", format="crtsh-json") from exc
    if not isinstance(entries, list):
        raise TargetFailure("malformed", "CT log JSON must be a list of certificate objects", operation="ct-logs", format="crtsh-json")

    truncated = len(entries) > b.max_records
    omitted = max(0, len(entries) - b.max_records)
    subdomains: set[str] = set()
    issuers: dict[str, int] = {}
    cert_summaries: list[dict[str, Any]] = []

    for item in entries[: b.max_records]:
        if not isinstance(item, dict):
            continue
        issuer = str(item.get("issuer_name") or item.get("issuer_ca_id") or "unknown")
        issuers[issuer] = issuers.get(issuer, 0) + 1
        names_raw = str(item.get("name_value") or item.get("common_name") or "")
        names = sorted({n.strip().lower() for n in names_raw.splitlines() if n.strip()})
        subdomains.update(names)
        cert_summaries.append({
            "id": item.get("id"),
            "common_name": item.get("common_name"),
            "names": names[:32],
            "issuer": issuer,
            "not_before": item.get("not_before"),
            "not_after": item.get("not_after"),
        })

    sorted_subs = sorted(subdomains)
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="records", truncated=truncated) if (truncated or prov.get("fallback_reason")) else CoverageDeclaration.complete(scope="records")
    ct_facet = make_facet(
        "ct_certificates",
        {
            "certificate_count": len(cert_summaries),
            "unique_subdomains": sorted_subs[: b.max_records],
            "unique_subdomain_count": len(sorted_subs),
            "issuers": dict(sorted(issuers.items(), key=lambda kv: (-kv[1], kv[0]))),
            "certificates": cert_summaries[:200],
        },
        coverage=cov,
        item_count=len(cert_summaries),
    )
    sigs = [make_signature("ct_subdomain", sub, {}) for sub in sorted_subs[:32]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_ct_logs", f"CT logs ({len(cert_summaries)} certs, {len(sorted_subs)} hostnames)")
    return build_envelope(artifact=artifact, facets={"ct_certificates": ct_facet}, signatures=sigs, tool="infra_ct_logs", plugin=PLUGIN, source_provenance=prov, budgets=b)


class _SimpleHtmlObserver(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title_parts: list[str] = []
        self.meta_tags: list[dict[str, str]] = []
        self.links: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "title":
            self.in_title = True
        elif t == "meta":
            key = amap.get("name") or amap.get("property") or amap.get("http-equiv")
            if key and amap.get("content"):
                self.meta_tags.append({"name": key, "content": amap["content"][:240]})
        elif t in ("a", "link") and amap.get("href"):
            if len(self.links) < 200:
                self.links.append(amap["href"][:512])
        elif t == "script" and amap.get("src"):
            if len(self.scripts) < 100:
                self.scripts.append(amap["src"][:512])

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title and len(self.title_parts) < 16:
            self.title_parts.append(data)


def inspect_web_surface(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse captured HTTP/HTML/robots.txt/security.txt (or fetch live URL when ``live=True``)."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    headers: dict[str, str] = {}
    status_code: int | None = None

    if live:
        url = t_str if t_str.startswith(("http://", "https://")) else f"https://{t_str}"
        resp = bounded_http_get(url, budgets=b, operation="web-surface")
        raw = resp["body"]
        headers = resp["headers"]
        status_code = resp["status_code"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=b.cache_ttl_seconds,
        )
        body_text = raw.decode("utf-8", errors="replace")
    else:
        raw, prov = _load_input_bytes(target_or_path, live=False, live_url=t_str, operation="web-surface", budgets=b)
        body_text = raw.decode("utf-8", errors="replace")
        if body_text.lstrip().startswith("{"):
            try:
                cap = json.loads(body_text)
                if isinstance(cap, dict) and ("headers" in cap or "body" in cap):
                    headers = {str(k).lower(): str(v) for k, v in (cap.get("headers") or {}).items()}
                    status_code = cap.get("status_code")
                    body_text = str(cap.get("body") or "")
            except json.JSONDecodeError:
                pass

    scrubbed_headers: dict[str, str] = {}
    redaction_hits: list[str] = []
    for k, v in headers.items():
        if k in ("authorization", "cookie", "set-cookie", "x-api-key"):
            scrubbed_headers[k] = "<REDACTED>"
            redaction_hits.append(k)
        else:
            rv, hits = redact_sensitive_text(v)
            scrubbed_headers[k] = rv
            redaction_hits.extend(hits)

    low_name = str(target_or_path).lower()
    is_robots = "robots.txt" in low_name or ("user-agent:" in body_text.lower() and "disallow:" in body_text.lower() and "<html" not in body_text.lower())
    is_security_txt = "security.txt" in low_name or ("contact:" in body_text.lower() and "expires:" in body_text.lower() and "<html" not in body_text.lower())

    tech_hints: list[dict[str, Any]] = []
    if scrubbed_headers.get("server"):
        tech_hints.append({"technology": scrubbed_headers["server"], "evidence": "HTTP Server header", "inferred": True})
    if scrubbed_headers.get("x-powered-by"):
        tech_hints.append({"technology": scrubbed_headers["x-powered-by"], "evidence": "HTTP X-Powered-By header", "inferred": True})

    obs = _SimpleHtmlObserver()
    robots_data: dict[str, Any] | None = None
    security_txt_data: dict[str, Any] | None = None

    if is_robots:
        disallow = [ln.split(":", 1)[1].strip() for ln in body_text.splitlines() if ln.lower().startswith("disallow:")]
        sitemaps = [ln.split(":", 1)[1].strip() for ln in body_text.splitlines() if ln.lower().startswith("sitemap:")]
        robots_data = {"disallow_paths": disallow[:200], "sitemaps": sitemaps[:50]}
    elif is_security_txt:
        fields: dict[str, list[str]] = {}
        for ln in body_text.splitlines():
            s = ln.strip()
            if not s or s.startswith("#") or ":" not in s:
                continue
            fk, fv = s.split(":", 1)
            fields.setdefault(fk.strip().lower(), []).append(fv.strip())
        security_txt_data = fields
    else:
        obs.feed(body_text)
        for mt in obs.meta_tags:
            if mt["name"].lower() == "generator":
                tech_hints.append({"technology": mt["content"], "evidence": "<meta name=generator>", "inferred": True})

    external_hosts = sorted({
        urlparse(u).netloc.lower()
        for u in (obs.links + obs.scripts)
        if u.startswith(("http://", "https://")) and urlparse(u).netloc
    })

    tracker_ids: list[dict[str, str]] = []
    for ttype, rx in (
        ("ga_ua", re.compile(r"\bUA-\d{4,10}-\d{1,4}\b")),
        ("ga4", re.compile(r"\bG-[A-Z0-9]{8,12}\b")),
        ("gtm", re.compile(r"\bGTM-[A-Z0-9]{5,10}\b")),
        ("adsense_pub", re.compile(r"\bpub-\d{10,20}\b")),
        ("fb_pixel", re.compile(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"](\d{10,20})['\"]")),
    ):
        for val in sorted(set(rx.findall(body_text)))[:20]:
            tracker_ids.append({"kind": ttype, "id": val})

    verification_tokens = [
        {"name": mt["name"], "content": mt["content"]}
        for mt in obs.meta_tags
        if mt["name"].lower() in ("google-site-verification", "msvalidate.01", "facebook-domain-verification", "yandex-verification")
    ]
    favicon_href = next((lnk for lnk in obs.links if "favicon" in lnk.lower() or lnk.lower().endswith(".ico")), None)

    surface_data = {
        "status_code": status_code,
        "headers": scrubbed_headers,
        "title": "".join(obs.title_parts).strip() or None,
        "meta_tags": obs.meta_tags[:50],
        "external_hosts": external_hosts[:100],
        "script_sources": obs.scripts[:50],
        "robots_txt": robots_data,
        "security_txt": security_txt_data,
        "tech_fingerprints": tech_hints,
        "tracker_ids": tracker_ids,
        "verification_tokens": verification_tokens,
        "favicon_href": favicon_href,
        "redacted_fields": sorted(set(redaction_hits)),
    }
    cov = CoverageDeclaration.partial(truncated=True, scope="headers") if prov.get("fallback_reason") else CoverageDeclaration.complete(scope="headers")
    facets = {"web_surface": make_facet("web_surface", surface_data, coverage=cov, item_count=len(obs.meta_tags) + len(external_hosts) + (1 if robots_data or security_txt_data else 0))}
    sigs = [make_signature("external_host", h, {}) for h in external_hosts[:24]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_web_surface", f"Web surface ({status_code or 'offline'})", mime_type="text/html")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="infra_web_surface", plugin=PLUGIN, source_provenance=prov, budgets=b)
