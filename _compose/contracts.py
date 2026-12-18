"""Pure-stdlib shared contract primitives for ``_compose`` and ``_tools/*_core``."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
import hashlib
import inspect
import json
from typing import Any
from urllib.parse import urlsplit

UNSEALED_ENVELOPE_KEYS = frozenset({"evidence_id", "budgets_applied"})
DEFAULT_ENVELOPE_REQUIRED_KEYS = ("schema", "artifact", "facets", "signatures", "provider", "source_provenance")
DEFAULT_AGENT_RESULT_BUDGET_BYTES = 16_384

BRIDGEABLE_ENTITY_PREFIXES: tuple[str, ...] = (
    "person:",
    "org:",
    "other:",
    "actor:",
    "entity:",
    "pivot:",
    "ent:",
    "domain:",
    "site:",
)
DEFAULT_ENTITY_KEYS: tuple[str, ...] = ("entity", "legal_name", "account_alias", "organization", "company", "recipient_name")
DEFAULT_ACTOR_KEYS: tuple[str, ...] = ("owner", "author", "suspect")
DEFAULT_DOMAIN_KEYS: tuple[str, ...] = ("domain", "website", "url")
DEFAULT_SITE_KEYS: tuple[str, ...] = ("site", "site_id", "zone")


def extract_domain_host(raw: str) -> str:
    """Normalize a bare domain or HTTP(S) URL into a lowercase hostname if valid."""
    txt = str(raw or "").strip().lower()
    if not txt:
        return ""
    host = (urlsplit(txt).hostname or "").strip().lower() if "://" in txt else txt.split("/")[0].split(":")[0].strip().lower()
    return host if ("." in host and not host.startswith(".")) else ""


def extract_record_entities(
    records: Sequence[dict[str, Any]],
    *,
    max_items: int = 50,
) -> dict[str, list[str]]:
    """Extract deduplicated organizations, actors, domains, and sites from tabular records."""
    entities: list[str] = []
    authors: list[str] = []
    domains: list[str] = []
    sites: list[str] = []
    seen_ent: set[str] = set()
    seen_auth: set[str] = set()
    seen_dom: set[str] = set()
    seen_site: set[str] = set()

    for rec in records[:max_items]:
        if not isinstance(rec, dict):
            continue
        for key in DEFAULT_ENTITY_KEYS:
            val = rec.get(key)
            if isinstance(val, str) and val.strip() and val.strip() not in seen_ent and len(entities) < max_items:
                seen_ent.add(val.strip())
                entities.append(val.strip())
        for key in DEFAULT_ACTOR_KEYS:
            val = rec.get(key)
            if isinstance(val, str) and val.strip() and val.strip().lower() != "unknown" and val.strip() not in seen_auth and len(authors) < max_items:
                seen_auth.add(val.strip())
                authors.append(val.strip())
        for key in DEFAULT_DOMAIN_KEYS:
            val = rec.get(key)
            if isinstance(val, str):
                host = extract_domain_host(val)
                if host and host not in seen_dom and len(domains) < max_items:
                    seen_dom.add(host)
                    domains.append(host)
        for key in DEFAULT_SITE_KEYS:
            val = rec.get(key)
            if isinstance(val, str) and val.strip() and val.strip() not in seen_site and len(sites) < max_items:
                seen_site.add(val.strip())
                sites.append(val.strip())
    return {"entities": entities, "authors": authors, "domains": domains, "sites": sites}


def project_record_entity_triples(
    records: Sequence[dict[str, Any]],
    *,
    subject: str,
    provenance: str,
    max_items: int = 50,
) -> list[dict[str, Any]]:
    """Project standardized ``org:``, ``actor:``, ``pivot:domain:``, and ``site:`` triples from records."""
    return project_extracted_entity_triples(
        extract_record_entities(records, max_items=max_items),
        subject=subject,
        provenance=provenance,
    )


def project_extracted_entity_triples(
    ext: dict[str, list[str]],
    *,
    subject: str,
    provenance: str,
) -> list[dict[str, Any]]:
    """Project an ``extract_record_entities`` result into bridgeable ``kg_triples/1`` edges."""
    triples: list[dict[str, Any]] = []
    for ent in ext["entities"]:
        triples.append({"subject": subject, "predicate": "mentions_entity", "object": f"org:{ent}", "provenance": provenance, "inferred": False})
    for auth in ext["authors"]:
        triples.append({"subject": subject, "predicate": "has_actor", "object": f"actor:{auth}", "provenance": provenance, "inferred": False})
    for host in ext["domains"]:
        triples.append({"subject": subject, "predicate": "mentions_domain", "object": f"pivot:domain:{host}", "provenance": provenance, "inferred": False})
    for site in ext["sites"]:
        triples.append({"subject": subject, "predicate": "references_site", "object": f"site:{site}", "provenance": provenance, "inferred": False})
    return triples


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 ``YYYY-MM-DDTHH:MM:SSZ`` format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(data: Any) -> str:
    """Serialize ``data`` deterministically with sorted keys and compact separators."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    """Return lowercase hex SHA-256 digest of UTF-8 text or bytes."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def compute_evidence_id(payload: Any) -> str:
    """Compute canonical ``ev:<sha256>`` digest over a payload mapping."""
    return "ev:" + sha256_hex(canonical_json(payload))


def bundle_checksum(prefix: str, core_body: dict[str, Any]) -> str:
    """Compute canonical ``<prefix>:<sha256>`` digest over a bundle core body."""
    clean = prefix.rstrip(":")
    return f"{clean}:{sha256_hex(canonical_json(core_body))}"


def _build_error(
    error_cls: type[Exception],
    failure_kind: str,
    reason: str,
    *,
    operation: str = "",
    integrity_check: str | None = None,
    format_name: str | None = None,
    path: str | None = None,
) -> Exception:
    try:
        sig = inspect.signature(error_cls.__init__)
        params = sig.parameters
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict[str, Any] = {}
        for key, val in (
            ("operation", operation),
            ("integrity_check", integrity_check),
            ("format", format_name),
            ("path", path),
        ):
            if val is not None and (key != "operation" or val != "") and (accepts_kwargs or key in params):
                kwargs[key] = val
        return error_cls(failure_kind, reason, **kwargs)  # type: ignore[call-arg]
    except TypeError:
        try:
            return error_cls(failure_kind, reason)  # type: ignore[call-arg]
        except TypeError:
            return error_cls(reason)


def verify_envelope_integrity(
    envelope: dict[str, Any],
    *,
    required_keys: Sequence[str] = DEFAULT_ENVELOPE_REQUIRED_KEYS,
    unsealed_keys: Sequence[str] = tuple(UNSEALED_ENVELOPE_KEYS),
    error_cls: type[Exception] = ValueError,
    operation: str = "verify_envelope_integrity",
    source_label: str = "<envelope>",
    missing_kind: str = "malformed",
    format_name: str | None = None,
    integrity_check: str = "evidence_id",
) -> None:
    """Verify ``evidence_id`` SHA-256 integrity with uniform unsealed-field handling."""
    if not isinstance(envelope, dict):
        raise _build_error(
            error_cls,
            "malformed",
            f"Envelope must be a JSON object in {source_label}",
            operation=operation,
            format_name=format_name,
            path=source_label if source_label != "<envelope>" else None,
        )
    missing = [k for k in required_keys if k not in envelope]
    if missing:
        raise _build_error(
            error_cls,
            missing_kind,
            f"Envelope missing required keys in {source_label}: {', '.join(missing)}",
            operation=operation,
            integrity_check=integrity_check if missing_kind == "integrity" else None,
            format_name=format_name,
            path=source_label if source_label != "<envelope>" else None,
        )

    ev = envelope.get("evidence_id")
    if not isinstance(ev, str) or not ev.startswith("ev:"):
        raise _build_error(
            error_cls,
            "integrity",
            f"Envelope missing ev: digest in {source_label}",
            operation=operation,
            integrity_check=integrity_check,
            format_name=format_name,
            path=source_label if source_label != "<envelope>" else None,
        )

    unsealed = set(unsealed_keys)
    body = {k: v for k, v in envelope.items() if k not in unsealed}
    expected = compute_evidence_id(body)
    if ev != expected:
        raise _build_error(
            error_cls,
            "integrity",
            f"Envelope evidence_id checksum mismatch in {source_label}: {ev} != {expected}",
            operation=operation,
            integrity_check=integrity_check,
            format_name=format_name,
            path=source_label if source_label != "<envelope>" else None,
        )


def verify_bundle_checksum(
    bundle: dict[str, Any],
    *,
    expected_prefix: str | None = None,
    error_cls: type[Exception] = ValueError,
    operation: str = "inspect_bundle",
    source_label: str = "<bundle>",
    integrity_check: str = "bundle_id",
    format_name: str | None = None,
) -> str:
    """Verify ``<prefix>:<sha256>`` bundle digest over all fields except ``bundle_id``."""
    bid = bundle.get("bundle_id")
    if not isinstance(bid, str) or ":" not in bid:
        raise _build_error(
            error_cls,
            "integrity",
            f"Bundle missing valid bundle_id in {source_label}",
            operation=operation,
            integrity_check=integrity_check,
            format_name=format_name,
            path=source_label if source_label != "<bundle>" else None,
        )
    prefix, _digest = bid.split(":", 1)
    check_prefix = expected_prefix.rstrip(":") if expected_prefix else prefix
    expected = bundle_checksum(check_prefix, {k: v for k, v in bundle.items() if k != "bundle_id"})
    if bid != expected:
        raise _build_error(
            error_cls,
            "integrity",
            f"Bundle checksum mismatch in {source_label}: {bid} != {expected}",
            operation=operation,
            integrity_check=integrity_check,
            format_name=format_name,
            path=source_label if source_label != "<bundle>" else None,
        )
    return bid


def pack_standard_bundle(
    envelopes: Sequence[dict[str, Any]],
    *,
    schema: str,
    prefix: str,
    case_id: str = "case",
    notes: str = "",
    verify_integrity: bool = True,
    required_keys: Sequence[str] = DEFAULT_ENVELOPE_REQUIRED_KEYS,
    error_cls: type[Exception] = ValueError,
) -> dict[str, Any]:
    """Pack verified envelopes into a standard ``<prefix>:<sha256>`` ``bundle/2`` payload."""
    verified: list[dict[str, Any]] = []
    for env in envelopes:
        if verify_integrity:
            verify_envelope_integrity(env, required_keys=required_keys, error_cls=error_cls)
        verified.append(env)
    core_body = {
        "schema": schema,
        "case_id": case_id,
        "created_at_utc": utc_now_iso(),
        "notes": notes,
        "envelope_count": len(verified),
        "evidence_ids": [e["evidence_id"] for e in verified],
        "envelopes": verified,
    }
    return {**core_body, "bundle_id": bundle_checksum(prefix, core_body)}


def inspect_standard_bundle(
    bundle: dict[str, Any],
    *,
    expected_schema: str,
    prefix: str,
    verify: bool = True,
    operation: str = "inspect_bundle",
    required_keys: Sequence[str] = DEFAULT_ENVELOPE_REQUIRED_KEYS,
    error_cls: type[Exception] = ValueError,
) -> dict[str, Any]:
    """Verify and summarize a standard ``bundle/2`` payload."""
    if not isinstance(bundle, dict) or bundle.get("schema") != expected_schema:
        raise _build_error(error_cls, "malformed", f"Not a {expected_schema} payload", operation=operation)
    envelopes = bundle.get("envelopes") or []
    if verify:
        verify_bundle_checksum(bundle, expected_prefix=prefix, error_cls=error_cls, operation=operation)
        for env in envelopes:
            verify_envelope_integrity(env, required_keys=required_keys, error_cls=error_cls, operation=operation)
    return {
        "schema": expected_schema,
        "bundle_id": bundle.get("bundle_id"),
        "case_id": bundle.get("case_id"),
        "envelope_count": len(envelopes),
        "kinds": [((e.get("artifact") or {}).get("detected_kind")) for e in envelopes],
        "evidence_ids": [e.get("evidence_id") for e in envelopes],
    }


def deliver_budgeted_result(
    payload: dict[str, Any],
    *,
    bundle_schema: str,
    inspect_fn: Callable[[dict[str, Any]], dict[str, Any]],
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
) -> dict[str, Any]:
    """Return full payload or compact summary when serialized size exceeds ``max_result_bytes``."""
    raw_bytes = len(canonical_json(payload).encode("utf-8"))
    if detail == "complete" or (detail == "auto" and raw_bytes <= max_result_bytes):
        return payload
    if payload.get("schema") == bundle_schema:
        return {**inspect_fn(payload), "budget_truncated": True, "full_bytes": raw_bytes}
    return payload


_TRUE_STRINGS = frozenset({"true", "1", "yes", "on"})
_FALSE_STRINGS = frozenset({"false", "0", "no", "off"})


def parse_strict_bool(value: Any, *, default: bool = False, field: str = "") -> bool:
    """Parse boolean without truthy string traps (``'false'``/``'0'`` never return ``True``)."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in _TRUE_STRINGS:
            return True
        if low in _FALSE_STRINGS:
            return False
    label = f" for {field!r}" if field else ""
    raise ValueError(f"Expected boolean{label}, got {value!r}")


def confine_manifest_path(
    base_dir: Any,
    raw_target: Any,
    *,
    allowed_root: Any = None,
    operation: str = "manifest_path",
    error_cls: type[Exception] = ValueError,
) -> Any:
    """Resolve a manifest-supplied path and ensure it stays within ``allowed_root`` (or ``base_dir``)."""
    from pathlib import Path

    raw_str = str(raw_target or "").strip()
    if not raw_str:
        raise _build_error(error_cls, "malformed", "Empty manifest path", operation=operation)
    base_res = Path(base_dir).resolve()
    root_res = Path(allowed_root).resolve() if allowed_root is not None else base_res
    cand = Path(raw_str)
    resolved = cand.resolve() if cand.is_absolute() else (base_res / cand).resolve()
    low_parts = {part.lower() for part in resolved.parts}
    if ".git" in low_parts or ".env" in low_parts or "brain harness" in low_parts:
        raise _build_error(error_cls, "access", f"Refusing protected path {raw_str!r}", operation=operation)
    if not resolved.is_relative_to(root_res):
        raise _build_error(
            error_cls,
            "access",
            f"Manifest path {raw_str!r} escapes allowed root {root_res}",
            operation=operation,
        )
    return resolved
