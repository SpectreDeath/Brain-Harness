"""Public corporate & entity registry parsers (SEC EDGAR, GLEIF LEI, OpenSanctions/FollowTheMoney)."""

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

PLUGIN = "osint_core.public_records"


def _parse_sec_edgar(doc: dict[str, Any], max_records: int) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    recent = ((doc.get("filings") or {}).get("recent") or {}) if isinstance(doc.get("filings"), dict) else {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    acc = recent.get("accessionNumber") or []
    filings = [
        {"form": forms[i], "filing_date": dates[i] if i < len(dates) else None, "accession": acc[i] if i < len(acc) else None}
        for i in range(min(len(forms), max_records, 50))
    ]
    data = {
        "registry": "sec_edgar",
        "cik": str(doc.get("cik") or "").zfill(10) if doc.get("cik") is not None else None,
        "legal_name": doc.get("name"),
        "entity_type": doc.get("entityType"),
        "sic": doc.get("sic"),
        "sic_description": doc.get("sicDescription"),
        "ein": doc.get("ein"),
        "state_of_incorporation": doc.get("stateOfIncorporation"),
        "tickers": doc.get("tickers") or [],
        "exchanges": doc.get("exchanges") or [],
        "addresses": doc.get("addresses") or {},
        "recent_filings": filings,
    }
    sigs = [make_signature("corp_cik", str(data["cik"] or ""), {"legal_name": str(data["legal_name"] or "")})]
    return "osint_corp_sec_edgar", data, sigs


def _parse_gleif_lei(doc: dict[str, Any], max_records: int) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    raw_data = doc.get("data")
    items = raw_data if isinstance(raw_data, list) else ([raw_data] if isinstance(raw_data, dict) else [])
    records: list[dict[str, Any]] = []
    for item in items[: min(max_records, 50)]:
        if not isinstance(item, dict):
            continue
        attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else item
        ent = attrs.get("entity") if isinstance(attrs.get("entity"), dict) else {}
        reg = attrs.get("registration") if isinstance(attrs.get("registration"), dict) else {}
        records.append({
            "lei": attrs.get("lei") or item.get("id"),
            "legal_name": (ent.get("legalName") or {}).get("name") if isinstance(ent.get("legalName"), dict) else ent.get("legalName"),
            "status": ent.get("status"),
            "jurisdiction": ent.get("jurisdiction"),
            "legal_address": ent.get("legalAddress"),
            "registered_as": ent.get("registeredAs"),
            "initial_registration": reg.get("initialRegistrationDate"),
            "next_renewal": reg.get("nextRenewalDate"),
            "managing_lou": reg.get("managingLou"),
        })
    data = {"registry": "gleif_lei", "record_count": len(records), "records": records}
    sigs = [make_signature("corp_lei", str(r["lei"] or ""), {"legal_name": str(r["legal_name"] or "")}) for r in records[:16] if r.get("lei")]
    return "osint_corp_gleif_lei", data, sigs


def _parse_ftm_opensanctions(items: list[dict[str, Any]], max_records: int) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    entities: list[dict[str, Any]] = []
    for obj in items[: min(max_records, 200)]:
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
        entities.append({
            "id": obj.get("id"),
            "schema": obj.get("schema"),
            "caption": obj.get("caption"),
            "datasets": obj.get("datasets") or [],
            "topics": props.get("topics") or [],
            "countries": props.get("country") or [],
            "registration_numbers": props.get("registrationNumber") or [],
            "names": (props.get("name") or [])[:10],
        })
    data = {"registry": "opensanctions_ftm", "entity_count": len(entities), "entities": entities}
    sigs = [make_signature("ftm_entity", str(e["id"] or ""), {"schema": str(e["schema"] or ""), "topics": e["topics"][:4]}) for e in entities[:24] if e.get("id")]
    return "osint_corp_opensanctions", data, sigs


def inspect_corporate_filing(
    target_or_path: str | Path,
    *,
    kind: str = "auto",
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse SEC EDGAR submissions, GLEIF LEI records, or OpenSanctions/FollowTheMoney entities."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    eff_kind = kind.lower()

    if not live:
        p = Path(target_or_path)
        if not p.exists() or not p.is_file():
            raise TargetFailure("selection", f"Offline corporate record file {target_or_path!r} missing", operation="corp-filing", path=p)
        raw = bounded_read_bytes(p, b.max_bytes, operation="corp-filing")
        prov = make_source_provenance(source_mode="offline_capture")
    else:
        if eff_kind == "sec" or re.fullmatch(r"(?:CIK)?\d{1,10}", t_str, re.IGNORECASE):
            digits = re.sub(r"\D", "", t_str).zfill(10)
            url = f"https://data.sec.gov/submissions/CIK{digits}.json"
            eff_kind = "sec"
        elif eff_kind == "gleif" or re.fullmatch(r"[A-Z0-9]{20}", t_str):
            url = f"https://api.gleif.org/api/v1/lei-records/{quote(t_str)}"
            eff_kind = "gleif"
        else:
            raise TargetFailure("selection", "Live corporate query requires SEC CIK digits or 20-char GLEIF LEI", operation="corp-filing")
        resp = bounded_http_get(
            url,
            budgets=b,
            operation="corp-filing",
            user_agent="harness-osint research@example.invalid",
        )
        raw = resp["body"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=b.cache_ttl_seconds,
        )

    text = raw.decode("utf-8", errors="replace").strip()
    parsed_items: list[dict[str, Any]] = []
    doc: Any = None
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        for line in text.splitlines():
            line_s = line.strip()
            if not line_s:
                continue
            try:
                obj = json.loads(line_s)
                if isinstance(obj, dict):
                    parsed_items.append(obj)
            except json.JSONDecodeError as exc:
                raise TargetFailure("malformed", f"invalid corporate JSON/JSONL: {exc}", operation="corp-filing") from exc

    if isinstance(doc, dict):
        if "cik" in doc or "filings" in doc or eff_kind == "sec":
            det_kind, fdata, sigs = _parse_sec_edgar(doc, b.max_records)
        elif "data" in doc and isinstance(doc["data"], (dict, list)) and ("lei" in text[:4096].lower() or eff_kind == "gleif"):
            det_kind, fdata, sigs = _parse_gleif_lei(doc, b.max_records)
        elif "schema" in doc and "properties" in doc:
            det_kind, fdata, sigs = _parse_ftm_opensanctions([doc], b.max_records)
        else:
            raise TargetFailure("malformed", "unrecognized corporate registry JSON structure", operation="corp-filing")
    elif isinstance(doc, list):
        dict_items = [x for x in doc if isinstance(x, dict)]
        if dict_items and "schema" in dict_items[0] and "properties" in dict_items[0]:
            det_kind, fdata, sigs = _parse_ftm_opensanctions(dict_items, b.max_records)
        else:
            raise TargetFailure("malformed", "unrecognized corporate JSON list structure", operation="corp-filing")
    elif parsed_items:
        det_kind, fdata, sigs = _parse_ftm_opensanctions(parsed_items, b.max_records)
    else:
        raise TargetFailure("malformed", "empty corporate filing input", operation="corp-filing")

    facets = {"corporate_filing": make_facet("corporate_filing", fdata, coverage=CoverageDeclaration.complete(scope="records"))}
    art = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), det_kind, f"Corporate registry: {fdata.get('registry')}")
    return build_envelope(artifact=art, facets=facets, signatures=sigs, tool="public_corp_filing", plugin=PLUGIN, source_provenance=prov, budgets=b)
