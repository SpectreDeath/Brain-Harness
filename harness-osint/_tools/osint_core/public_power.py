"""Public-power record parsers & opt-in live HTTPS adapters (USAspending, IRS 990, CourtListener, FEC/LDA)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_http_get, bounded_read_bytes

PLUGIN = "osint_core.public_power"


def _load_json_payload(
    target_or_path: str | Path,
    *,
    live: bool,
    live_url: str,
    operation: str,
    budgets: Budgets,
) -> tuple[Any, bytes, dict[str, Any]]:
    if not live:
        p = Path(target_or_path)
        if not p.exists() or not p.is_file():
            raise TargetFailure("selection", f"Offline {operation} JSON {target_or_path!r} missing", operation=operation, path=p)
        raw = bounded_read_bytes(p, budgets.max_bytes, operation=operation)
        prov = make_source_provenance(source_mode="offline_capture")
    else:
        resp = bounded_http_get(live_url, budgets=budgets, operation=operation)
        raw = resp["body"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=budgets.cache_ttl_seconds,
            fallback_reason="response truncated at max_fetch_bytes" if resp["truncated"] else None,
        )
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid {operation} JSON: {exc}", operation=operation) from exc
    return doc, raw, prov


def inspect_usaspending(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse USAspending.gov federal award/grant JSON captures or query GET v2/awards when ``live=True``."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    live_url = f"https://api.usaspending.gov/api/v2/awards/{quote(t_str)}/"
    doc, raw, prov = _load_json_payload(target_or_path, live=live, live_url=live_url, operation="usaspending", budgets=b)
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "USAspending JSON root must be an object", operation="usaspending")

    items = doc.get("results") if isinstance(doc.get("results"), list) else [doc]
    awards: list[dict[str, Any]] = []
    truncated = len(items) > b.max_records or bool(prov.get("fallback_reason"))
    omitted = max(0, len(items) - b.max_records)

    for rec in items[: b.max_records]:
        if not isinstance(rec, dict):
            continue
        recip = rec.get("recipient") if isinstance(rec.get("recipient"), dict) else {}
        agency = rec.get("awarding_agency") if isinstance(rec.get("awarding_agency"), dict) else {}
        top_t = agency.get("toptier_agency") if isinstance(agency.get("toptier_agency"), dict) else {}
        awards.append({
            "award_id": rec.get("generated_unique_award_id") or rec.get("piid") or rec.get("Award ID") or rec.get("id"),
            "recipient_name": recip.get("recipient_name") or rec.get("Recipient Name"),
            "recipient_uei": recip.get("recipient_uei") or rec.get("Recipient UEI"),
            "parent_recipient_name": recip.get("parent_recipient_name"),
            "parent_uei": recip.get("parent_recipient_uei"),
            "awarding_agency": top_t.get("name") or rec.get("Awarding Agency"),
            "total_obligation": rec.get("total_obligation") if rec.get("total_obligation") is not None else rec.get("Award Amount"),
            "naics": (rec.get("latest_transaction_contract_data") or {}).get("naics") if isinstance(rec.get("latest_transaction_contract_data"), dict) else rec.get("naics"),
            "category": rec.get("category") or rec.get("type_description"),
        })

    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="records", truncated=truncated) if truncated else CoverageDeclaration.complete(scope="records")
    facets = {"federal_awards": make_facet("federal_awards", {"award_count": len(awards), "awards": awards}, coverage=cov, item_count=len(awards))}
    sigs = [make_signature("award_recipient", str(a["recipient_name"]), {"uei": str(a.get("recipient_uei") or "")}) for a in awards[:24] if a.get("recipient_name")]
    art = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_usaspending", f"USAspending awards ({len(awards)})")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="power_usaspending", plugin=PLUGIN, source_provenance=prov, budgets=b)


def inspect_nonprofit990(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse ProPublica Nonprofit Explorer (IRS Form 990) JSON or query API v2 when ``live=True``."""
    b = budgets or Budgets()
    ein_digits = re.sub(r"\D", "", str(target_or_path))
    live_url = f"https://projects.propublica.org/nonprofits/api/v2/organizations/{ein_digits}.json"
    doc, raw, prov = _load_json_payload(target_or_path, live=live, live_url=live_url, operation="nonprofit990", budgets=b)
    if not isinstance(doc, dict) or not isinstance(doc.get("organization"), dict):
        raise TargetFailure("malformed", "expected ProPublica 990 JSON with 'organization' object", operation="nonprofit990")

    org = doc["organization"]
    filings_raw = doc.get("filings_with_data") if isinstance(doc.get("filings_with_data"), list) else []
    filings = [
        {
            "tax_prd_yr": f.get("tax_prd_yr"),
            "formtype": f.get("formtype"),
            "totrevenue": f.get("totrevenue"),
            "totfuncexpns": f.get("totfuncexpns"),
            "totassetsend": f.get("totassetsend"),
            "pdf_url": f.get("pdf_url"),
        }
        for f in filings_raw[: min(b.max_records, 50)]
        if isinstance(f, dict)
    ]
    data = {
        "ein": str(org.get("ein") or ein_digits),
        "name": org.get("name"),
        "city": org.get("city"),
        "state": org.get("state"),
        "ntee_code": org.get("ntee_code"),
        "subsection_code": org.get("subsection_code"),
        "filing_count": len(filings),
        "filings": filings,
    }
    cov = CoverageDeclaration.complete(scope="records")
    facets = {"nonprofit_990": make_facet("nonprofit_990", data, coverage=cov, item_count=len(filings) + 1)}
    sigs = [make_signature("nonprofit_ein", str(data["ein"]), {"name": str(org.get("name") or "")})]
    art = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_nonprofit_990", f"IRS 990: {org.get('name') or data['ein']}")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="power_nonprofit990", plugin=PLUGIN, source_provenance=prov, budgets=b)


def inspect_court_docket(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse CourtListener/RECAP docket JSON or query REST v4 dockets when ``live=True``."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    live_url = f"https://www.courtlistener.com/api/rest/v4/dockets/{quote(t_str)}/"
    doc, raw, prov = _load_json_payload(target_or_path, live=live, live_url=live_url, operation="court-docket", budgets=b)
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "CourtListener JSON root must be an object", operation="court-docket")

    items = doc.get("results") if isinstance(doc.get("results"), list) else [doc]
    dockets: list[dict[str, Any]] = []
    for d in items[: min(b.max_records, 100)]:
        if not isinstance(d, dict):
            continue
        parties = [p.get("name") for p in (d.get("parties") or []) if isinstance(p, dict) and p.get("name")]
        dockets.append({
            "id": d.get("id"),
            "case_name": d.get("case_name") or d.get("caseName"),
            "docket_number": d.get("docket_number") or d.get("docketNumber"),
            "court": d.get("court_id") or d.get("court"),
            "date_filed": d.get("date_filed") or d.get("dateFiled"),
            "assigned_to": d.get("assigned_to_str") or d.get("judge"),
            "parties": parties[:50],
            "absolute_url": d.get("absolute_url"),
        })
    facets = {"court_dockets": make_facet("court_dockets", {"docket_count": len(dockets), "dockets": dockets}, coverage=CoverageDeclaration.complete(scope="records"), item_count=len(dockets))}
    sigs = [make_signature("court_case", str(dk.get("docket_number") or dk.get("case_name") or ""), {"court": str(dk.get("court") or "")}) for dk in dockets[:24]]
    art = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_court_docket", f"CourtListener dockets ({len(dockets)})")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="power_court_docket", plugin=PLUGIN, source_provenance=prov, budgets=b)


def inspect_lobbying_fec(
    target_or_path: str | Path,
    *,
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse FEC campaign finance JSON or Senate LDA lobbying disclosure JSON."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    live_url = f"https://lda.senate.gov/api/v1/filings/{quote(t_str)}/"
    doc, raw, prov = _load_json_payload(target_or_path, live=live, live_url=live_url, operation="lobbying", budgets=b)
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "FEC/LDA JSON root must be an object", operation="lobbying")

    items = doc.get("results") if isinstance(doc.get("results"), list) else [doc]
    text_sample = json.dumps(items[:3]).lower()
    is_fec = "committee_id" in text_sample or "candidate_id" in text_sample or "contribution_receipt_amount" in text_sample

    records: list[dict[str, Any]] = []
    entities: set[str] = set()
    for rec in items[: min(b.max_records, 200)]:
        if not isinstance(rec, dict):
            continue
        if is_fec:
            cname = rec.get("committee_name") or rec.get("contributor_name") or rec.get("name")
            if cname:
                entities.add(str(cname))
            records.append({
                "kind": "fec",
                "committee_id": rec.get("committee_id"),
                "candidate_id": rec.get("candidate_id"),
                "name": cname,
                "state": rec.get("state") or rec.get("contributor_state"),
                "amount": rec.get("contribution_receipt_amount") or rec.get("disbursement_amount") or rec.get("receipts"),
                "cycle": rec.get("cycle") or rec.get("two_year_transaction_period"),
            })
        else:
            reg = (rec.get("registrant") or {}).get("name") if isinstance(rec.get("registrant"), dict) else rec.get("registrant_name")
            cli = (rec.get("client") or {}).get("name") if isinstance(rec.get("client"), dict) else rec.get("client_name")
            for nm in (reg, cli):
                if nm:
                    entities.add(str(nm))
            records.append({
                "kind": "senate_lda",
                "filing_uuid": rec.get("filing_uuid"),
                "filing_year": rec.get("filing_year"),
                "registrant": reg,
                "client": cli,
                "income": rec.get("income"),
                "expenses": rec.get("expenses"),
            })

    det_kind = "osint_fec_finance" if is_fec else "osint_senate_lda"
    facets = {"influence_filings": make_facet("influence_filings", {"kind": det_kind, "record_count": len(records), "entities": sorted(entities), "records": records}, coverage=CoverageDeclaration.complete(scope="records"), item_count=len(records))}
    sigs = [make_signature("influence_entity", e, {"kind": det_kind}) for e in sorted(entities)[:24]]
    art = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), det_kind, f"FEC/LDA filings ({len(records)})")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="power_lobbying_fec", plugin=PLUGIN, source_provenance=prov, budgets=b)
