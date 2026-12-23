"""Phase 13 cross-harness interchange bridges (SARIF 2.1.0, Knowledge Graph triples), retained views & delivery budgets."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlsplit
from .envelope import canonical_json, sha256_hex
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes, sanitize_path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_HAS_COMPOSE = (_REPO_ROOT / "_compose" / "contracts.py").is_file()
if _HAS_COMPOSE and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    if not _HAS_COMPOSE:
        raise ImportError("_compose/contracts.py not found in standalone copy")
    from _compose.contracts import (  # noqa: E402
        UNSEALED_ENVELOPE_KEYS,
        bundle_checksum,
        extract_domain_host,
        verify_envelope_integrity as _verify_envelope_contract,
    )
except ImportError:
    UNSEALED_ENVELOPE_KEYS = frozenset({"evidence_id", "budgets_applied"})

    def extract_domain_host(raw: str) -> str:
        txt = str(raw or "").strip().lower()
        if not txt:
            return ""
        host = (urlsplit(txt).hostname or "").strip().lower() if "://" in txt else txt.split("/")[0].split(":")[0].strip().lower()
        return host if ("." in host and not host.startswith(".")) else ""

    def bundle_checksum(prefix: str, core_body: dict[str, Any]) -> str:
        return f"{prefix.rstrip(':')}:{sha256_hex(canonical_json(core_body))}"

    def _verify_envelope_contract(
        envelope: dict[str, Any],
        *,
        required_keys: Sequence[str] = ("schema", "artifact", "facets", "signatures", "provider", "source_provenance"),
        unsealed_keys: Sequence[str] = tuple(UNSEALED_ENVELOPE_KEYS),
        error_cls: type[Exception] = ValueError,
        operation: str = "verify_envelope_integrity",
        source_label: str = "<envelope>",
        missing_kind: str = "malformed",
        format_name: str | None = None,
        integrity_check: str = "evidence_id",
    ) -> None:
        if not isinstance(envelope, dict):
            raise error_cls("malformed", f"Envelope must be a JSON object in {source_label}", operation=operation, format=format_name)  # type: ignore[call-arg]
        missing = [k for k in required_keys if k not in envelope]
        if missing:
            raise error_cls(  # type: ignore[call-arg]
                missing_kind,
                f"Envelope missing required keys in {source_label}: {', '.join(missing)}",
                operation=operation,
                integrity_check=integrity_check if missing_kind == "integrity" else None,
                format=format_name,
            )
        ev = envelope.get("evidence_id")
        if not isinstance(ev, str) or not ev.startswith("ev:"):
            raise error_cls("integrity", f"Envelope missing ev: digest in {source_label}", operation=operation, integrity_check=integrity_check, format=format_name)  # type: ignore[call-arg]
        unsealed = set(unsealed_keys)
        expected = "ev:" + sha256_hex(canonical_json({k: v for k, v in envelope.items() if k not in unsealed}))
        if ev != expected:
            raise error_cls(  # type: ignore[call-arg]
                "integrity",
                f"Envelope evidence_id checksum mismatch in {source_label}: {ev} != {expected}",
                operation=operation,
                integrity_check=integrity_check,
                format=format_name,
            )

DEFAULT_AGENT_RESULT_BUDGET_BYTES = 32 * 1024
MIN_AGENT_RESULT_BUDGET_BYTES = 4096
EVIDENCE_BUNDLE_SCHEMA = "re_core.evidence_bundle/2"


def _json_byte_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _truncate_oversized_item(item: Any, source_index: int, needed_bytes: int, max_bytes: int) -> dict[str, Any]:
    raw_txt = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    keep_chars = max(64, (max_bytes - 512) // 4)
    return {
        "source_index": source_index,
        "oversized": True,
        "oversized_byte_size": needed_bytes,
        "preview": raw_txt[:keep_chars],
        "note": f"Single row ({needed_bytes}B) exceeds max_response_bytes ({max_bytes}B); raise --max-response-bytes or advance to next_offset.",
    }


def project_retained_view(
    envelope: dict[str, Any],
    *,
    collection: str,
    offset: int = 0,
    limit: int = 64,
    fields: list[str] | None = None,
    filter_field: str | None = None,
    filter_prefix: str | None = None,
    max_response_bytes: int | None = None,
    allow_oversized_single: bool = True,
) -> dict[str, Any]:
    """Deterministic offset/limit/field/byte-budget projection preserving source_index and oversized continuation."""
    if offset < 0 or limit <= 0:
        raise TargetFailure("selection", "offset must be >= 0 and limit > 0", format="retained-view")
    if max_response_bytes is not None and max_response_bytes < MIN_AGENT_RESULT_BUDGET_BYTES:
        raise TargetFailure(
            "selection",
            f"max_response_bytes must be >= {MIN_AGENT_RESULT_BUDGET_BYTES}",
            format="retained-view",
        )

    facets = envelope.get("facets") or {}
    facet_entry = facets.get(collection)
    if facet_entry is None:
        for fval in facets.values():
            fdata = fval.get("data")
            if isinstance(fdata, dict) and isinstance(fdata.get(collection), list):
                rows = fdata[collection]
                break
        else:
            return {
                "collection": collection,
                "status": "absent",
                "total": 0,
                "page": {"offset": offset, "limit": limit, "returned": 0, "total": 0, "next_offset": None},
                "items": [],
            }
    else:
        if not (facet_entry.get("availability") or {}).get("available", False):
            return {
                "collection": collection,
                "status": "unknown",
                "reason": facet_entry["availability"].get("reason"),
                "total": 0,
                "page": {"offset": offset, "limit": limit, "returned": 0, "total": 0, "next_offset": None},
                "items": [],
            }
        fdata = facet_entry.get("data")
        rows = fdata if isinstance(fdata, list) else (list(fdata.values()) if isinstance(fdata, dict) else [])

    indexed: list[tuple[int, Any]] = list(enumerate(rows))
    if filter_prefix is not None:
        pfx = str(filter_prefix).lower()
        filtered: list[tuple[int, Any]] = []
        for orig_idx, item in indexed:
            if isinstance(item, dict):
                val = item.get(filter_field or "name")
                if val is not None and str(val).lower().startswith(pfx):
                    filtered.append((orig_idx, item))
            elif filter_field is None and str(item).lower().startswith(pfx):
                filtered.append((orig_idx, item))
        indexed = filtered

    total_matched = len(indexed)
    sliced = indexed[offset : offset + limit]
    if fields is not None:
        projected: list[Any] = []
        for src_idx, item in sliced:
            if isinstance(item, dict):
                row: dict[str, Any] = {"source_index": src_idx}
                for f in fields:
                    if f in item:
                        row[f] = item[f]
                projected.append(row)
            else:
                projected.append({"source_index": src_idx, "value": item})
    else:
        projected = [dict(item, source_index=src_idx) if (filter_prefix is not None and isinstance(item, dict) and "source_index" not in item) else item for src_idx, item in sliced]

    def _build_page(items: list[Any], *, oversized_row: bool = False) -> dict[str, Any]:
        returned = len(items)
        next_off = (offset + returned) if (offset + returned) < total_matched else None
        out: dict[str, Any] = {
            "evidence_id": envelope.get("evidence_id"),
            "collection": collection,
            "status": "available",
            "total": total_matched,
            "offset": offset,
            "limit": limit,
            "page": {
                "offset": offset,
                "limit": limit,
                "returned": returned,
                "total": total_matched,
                "next_offset": next_off,
            },
            "items": items,
        }
        if filter_prefix is not None:
            out["unfiltered_total"] = len(rows)
        if oversized_row:
            out["oversized_continuation"] = True
        return out

    result = _build_page(projected)
    if max_response_bytes is not None and _json_byte_size(result) > max_response_bytes:
        lo, hi = 0, len(projected)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = _build_page(projected[:mid])
            if _json_byte_size(cand) <= max_response_bytes:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if best == 0 and projected:
            needed = _json_byte_size(_build_page(projected[:1]))
            if not allow_oversized_single:
                raise BudgetExceededError("max_response_bytes", max_response_bytes, needed, operation="retained-view")
            src_idx0 = sliced[0][0]
            fallback_item = _truncate_oversized_item(projected[0], src_idx0, needed, max_response_bytes)
            result = _build_page([fallback_item], oversized_row=True)
            result["budget_trimmed"] = True
            return result
        result = _build_page(projected[:best])
        result["budget_trimmed"] = True
    return result


def summarize_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    """Produce a compact, schema-preserving summary envelope citing the parent evidence_id."""
    facets_summary: dict[str, Any] = {}
    for name, fentry in sorted((envelope.get("facets") or {}).items()):
        fdata = fentry.get("data")
        item_count = len(fdata) if isinstance(fdata, (list, dict)) else (1 if fdata is not None else 0)
        facets_summary[name] = {
            "state": fentry.get("state"),
            "availability": fentry.get("availability"),
            "coverage": fentry.get("coverage"),
            "item_count": item_count,
        }
    return {
        "schema": envelope.get("schema"),
        "parent_evidence_id": envelope.get("evidence_id"),
        "artifact": envelope.get("artifact"),
        "provider": envelope.get("provider"),
        "facets_summary": facets_summary,
        "signature_count": len(envelope.get("signatures") or []),
    }


def deliver_budgeted_envelope(
    envelope: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
    saved_evidence_path: str | None = None,
) -> dict[str, Any]:
    """Apply REA v7.0 agent-result budget rules (#15396, #15591): summary-first when over budget, or refuse if summary itself overflows."""
    if detail not in {"auto", "summary", "complete"}:
        raise TargetFailure("selection", f"invalid detail {detail!r}; expected auto, summary, or complete", format="delivery")
    if max_result_bytes < MIN_AGENT_RESULT_BUDGET_BYTES:
        raise TargetFailure("selection", f"max_result_bytes must be >= {MIN_AGENT_RESULT_BUDGET_BYTES}", format="delivery")

    complete_bytes = _json_byte_size(envelope)
    if detail == "complete" or (detail == "auto" and complete_bytes <= max_result_bytes):
        return envelope

    summary = summarize_envelope(envelope)
    ev_ref = saved_evidence_path or "<saved_envelope.json>"
    largest_coll = max(
        ((k, v.get("item_count", 0)) for k, v in summary["facets_summary"].items()),
        key=lambda kv: kv[1],
        default=("strings_iocs", 0),
    )[0]
    delivery = {
        "mode": "summary",
        "parent_evidence_id": envelope.get("evidence_id"),
        "complete_bytes": complete_bytes,
        "agent_result_budget_bytes": max_result_bytes,
        "next": {
            "command": f"re_triage.py view {ev_ref} --collection {largest_coll} --offset 0 --limit 32",
            "collection": largest_coll,
            "offset": 0,
        },
    }
    answer = {"summary": summary, "delivery": delivery}
    answer_bytes = _json_byte_size(answer)
    if answer_bytes > max_result_bytes:
        raise BudgetExceededError("max_result_bytes", max_result_bytes, answer_bytes, operation="delivery")
    return answer


def _iter_envelopes(envelope_or_bundle: dict[str, Any], *, verify_integrity: bool = True) -> tuple[list[dict[str, Any]], str | None]:
    """Return ``(envelopes, bundle_id)`` from either a single envelope or an evidence_format=2 bundle."""
    if not isinstance(envelope_or_bundle, dict):
        raise TargetFailure("malformed", "Expected envelope or evidence_format=2 bundle object", format="envelope")
    if envelope_or_bundle.get("evidence_format") == 2 and isinstance(envelope_or_bundle.get("entries"), list):
        if verify_integrity:
            inspect_evidence_bundle(envelope_or_bundle, verify_integrity=True)
        envs: list[dict[str, Any]] = []
        for idx, entry in enumerate(envelope_or_bundle["entries"]):
            if not isinstance(entry, dict) or not isinstance(entry.get("envelope"), dict):
                raise TargetFailure("malformed", f"bundle entry {idx} missing envelope object", format="evidence_bundle")
            envs.append(entry["envelope"])
        return envs, str(envelope_or_bundle.get("bundle_id") or "")
    if verify_integrity:
        verify_envelope_integrity(envelope_or_bundle)
    return [envelope_or_bundle], None


def verify_envelope_integrity(envelope: dict[str, Any]) -> None:
    """Recompute and verify ``evidence_id`` over the canonical envelope body."""
    _verify_envelope_contract(
        envelope,
        required_keys=("schema", "artifact", "facets", "signatures", "provider"),
        unsealed_keys=UNSEALED_ENVELOPE_KEYS,
        error_cls=TargetFailure,
        operation="verify_envelope_integrity",
        missing_kind="integrity",
        format_name="envelope",
        integrity_check="evidence_id_sha256",
    )


def load_verified_retained_evidence(
    path: str | Path,
    *,
    expected_evidence_id: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Load and authenticate retained CLI/session Evidence before reusing it (#19323)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="load_retained_evidence")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid retained evidence JSON in {sanitize_path(p)}: {exc}", format="envelope", path=p) from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "retained evidence must be a JSON object", format="envelope", path=p)
    if doc.get("evidence_format") == 2 and isinstance(doc.get("entries"), list):
        inspect_evidence_bundle(doc, verify_integrity=True)
        if expected_evidence_id:
            match = inspect_evidence_bundle(doc, evidence_id_filter=expected_evidence_id, verify_integrity=False)
            return match["entries"][0]["envelope"]
        return doc
    verify_envelope_integrity(doc)
    if expected_evidence_id and doc.get("evidence_id") != expected_evidence_id:
        raise TargetFailure(
            "integrity",
            f"retained evidence_id {doc.get('evidence_id')!r} != expected {expected_evidence_id!r}; rerun analysis cleanly",
            format="envelope",
            path=p,
            integrity_check="evidence_id_sha256",
        )
    return doc


def _bundle_checksum(core_body: dict[str, Any]) -> str:
    return bundle_checksum("bnd", core_body)


def pack_evidence_bundle(
    envelopes: Sequence[dict[str, Any]],
    *,
    bundle_metadata: dict[str, Any] | None = None,
    verify_integrity: bool = True,
) -> dict[str, Any]:
    """Pack one or more canonical envelopes into a tamper-evident ``evidence_format: 2`` bundle."""
    if not envelopes:
        raise TargetFailure("selection", "pack_evidence_bundle requires at least one envelope", format="evidence_bundle")
    entries: list[dict[str, Any]] = []
    for env in envelopes:
        if verify_integrity:
            verify_envelope_integrity(env)
        art = env.get("artifact") or {}
        entries.append({
            "evidence_id": env.get("evidence_id"),
            "artifact_sha256": art.get("sha256"),
            "detected_kind": art.get("detected_kind"),
            "target": sanitize_path(str(art.get("path") or "")),
            "envelope": env,
        })

    core_body = {
        "schema": EVIDENCE_BUNDLE_SCHEMA,
        "evidence_format": 2,
        "entry_count": len(entries),
        "bundle_metadata": dict(bundle_metadata or {}),
        "entries": entries,
    }
    return {
        **core_body,
        "bundle_id": _bundle_checksum(core_body),
    }


def inspect_evidence_bundle(
    bundle: dict[str, Any],
    *,
    kind: str | None = None,
    sha256: str | None = None,
    evidence_id_filter: str | None = None,
    verify_integrity: bool = True,
) -> dict[str, Any]:
    """Verify bundle integrity and optionally filter entries by kind, SHA-256 (or prefix), or evidence_id."""
    if not isinstance(bundle, dict) or bundle.get("evidence_format") != 2 or not isinstance(bundle.get("entries"), list):
        raise TargetFailure("malformed", "target is not a valid evidence_format=2 bundle", format="evidence_bundle")

    entries = bundle["entries"]
    if verify_integrity:
        core_body = {
            "schema": bundle.get("schema", EVIDENCE_BUNDLE_SCHEMA),
            "evidence_format": 2,
            "entry_count": bundle.get("entry_count", len(entries)),
            "bundle_metadata": bundle.get("bundle_metadata") if isinstance(bundle.get("bundle_metadata"), dict) else {},
            "entries": entries,
        }
        expected_bundle_id = _bundle_checksum(core_body)
        if bundle.get("bundle_id") != expected_bundle_id:
            raise TargetFailure(
                "integrity",
                f"bundle_id mismatch (expected {expected_bundle_id}, got {bundle.get('bundle_id')!r})",
                format="evidence_bundle",
                integrity_check="bundle_id_sha256",
            )
        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict) or not isinstance(entry.get("envelope"), dict):
                raise TargetFailure("malformed", f"bundle entry {idx} missing envelope object", format="evidence_bundle")
            verify_envelope_integrity(entry["envelope"])
            if entry.get("evidence_id") != entry["envelope"].get("evidence_id"):
                raise TargetFailure(
                    "integrity",
                    f"bundle entry {idx} evidence_id disagrees with embedded envelope",
                    format="evidence_bundle",
                    integrity_check="evidence_id_sha256",
                )

    sha_q = sha256.lower() if sha256 is not None else None
    matched: list[dict[str, Any]] = []
    for entry in entries:
        if kind is not None and entry.get("detected_kind") != kind:
            continue
        if sha_q is not None and not str(entry.get("artifact_sha256") or "").lower().startswith(sha_q):
            continue
        if evidence_id_filter is not None and entry.get("evidence_id") != evidence_id_filter:
            continue
        matched.append(entry)

    if evidence_id_filter is not None and not matched:
        raise TargetFailure(
            "selection",
            f"evidence_id {evidence_id_filter!r} not found in bundle {bundle.get('bundle_id')}",
            format="evidence_bundle",
        )

    return {
        "schema": bundle.get("schema", EVIDENCE_BUNDLE_SCHEMA),
        "evidence_format": 2,
        "bundle_id": bundle.get("bundle_id"),
        "bundle_metadata": bundle.get("bundle_metadata") or {},
        "total_entries": len(entries),
        "matched_count": len(matched),
        "entries": matched,
    }


def deliver_budgeted_bundle(
    inspected_bundle: dict[str, Any],
    *,
    detail: str = "auto",
    max_result_bytes: int = DEFAULT_AGENT_RESULT_BUDGET_BYTES,
) -> dict[str, Any]:
    """Apply agent-result delivery budgets to an inspected bundle (summary-first when over budget)."""
    if detail not in {"auto", "summary", "complete"}:
        raise TargetFailure("selection", f"invalid detail {detail!r}; expected auto, summary, or complete", format="delivery")
    if max_result_bytes < MIN_AGENT_RESULT_BUDGET_BYTES:
        raise TargetFailure("selection", f"max_result_bytes must be >= {MIN_AGENT_RESULT_BUDGET_BYTES}", format="delivery")

    complete_bytes = _json_byte_size(inspected_bundle)
    if detail == "complete" or (detail == "auto" and complete_bytes <= max_result_bytes):
        return inspected_bundle

    compact_entries = [
        {
            "evidence_id": e.get("evidence_id"),
            "artifact_sha256": e.get("artifact_sha256"),
            "detected_kind": e.get("detected_kind"),
            "target": e.get("target"),
            "envelope_summary": summarize_envelope(e["envelope"]),
        }
        for e in inspected_bundle.get("entries") or []
    ]
    compact = {
        **{k: v for k, v in inspected_bundle.items() if k != "entries"},
        "delivery_mode": "summary",
        "complete_bytes": complete_bytes,
        "agent_result_budget_bytes": max_result_bytes,
        "entries": compact_entries,
    }
    compact_bytes = _json_byte_size(compact)
    if compact_bytes > max_result_bytes:
        raise BudgetExceededError("max_result_bytes", max_result_bytes, compact_bytes, operation="bundle-inspect")
    return compact


def export_sarif_security_findings(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Project security-relevant facets from a single envelope or ``evidence_format=2`` bundle into SARIF 2.1.0."""
    envelopes, _ = _iter_envelopes(envelope_or_bundle)
    results: list[dict[str, Any]] = []
    rules: dict[str, dict[str, Any]] = {}

    for envelope in envelopes:
        art = envelope.get("artifact") or {}
        art_uri = sanitize_path(str(art.get("path") or "artifact"))
        facets = envelope.get("facets") or {}

        def _add(rule_id: str, msg: str, level: str = "warning", uri: str = art_uri) -> None:
            if rule_id not in rules:
                rules[rule_id] = {"id": rule_id, "shortDescription": {"text": rule_id}}
            results.append({
                "ruleId": rule_id,
                "level": level,
                "message": {"text": msg},
                "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}}}],
            })

        # 1. Release / strings exposure hits
        for fname in ("release_exposure", "strings_iocs"):
            fdata = (facets.get(fname) or {}).get("data") or {}
            hits = fdata.get("findings") or fdata.get("secret_exposure_hits") or []
            for h in hits:
                _add(f"exposure/{h.get('rule_id', 'secret')}", f"Redacted exposure in {sanitize_path(str(h.get('path', 'target')))}: {h.get('preview', '')}", "error")

        # 2. Pickle AST security findings
        pdata = (facets.get("pickle_findings") or {}).get("data") or []
        for pf in pdata:
            lvl = "error" if pf.get("severity") == "critical" else "warning"
            _add(f"pickle/{pf.get('module')}.{pf.get('name')}", f"Unsafe pickle opcode {pf.get('op')} -> {pf.get('module')}.{pf.get('name')} at offset {pf.get('offset')}", lvl)

        # 3. CAPA capability findings
        cdata = (facets.get("capabilities") or {}).get("data") or []
        for cap in cdata:
            lvl = "warning" if cap.get("severity") == "high" else "note"
            _add(str(cap.get("id", "capability")), f"{cap.get('name')} ({cap.get('attack')})", lvl)

        # 4. Electron dangerous enabled fuses
        edata = (facets.get("electron_fuses") or {}).get("data") or {}
        for sl in edata.get("slices", []):
            for w in sl.get("wires", []):
                for imp in w.get("runtime_implications", []):
                    if imp.get("subject") in ("electron_run_as_node", "node_cli_inspect_arguments") and imp.get("effect") == "honored":
                        _add(f"electron/{imp['subject']}", f"Electron fuse {imp['subject']} is ENABLED/honored", "warning")

    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "harness-reverse-engineering", "version": "7.0-wave4", "rules": list(rules.values())}},
            "results": results,
        }],
    }


def export_knowledge_graph_triples(envelope_or_bundle: dict[str, Any]) -> dict[str, Any]:
    """Emit normalized (subject, predicate, object, provenance) triples from an envelope or bundle."""
    envelopes, bundle_id = _iter_envelopes(envelope_or_bundle)
    edges: list[dict[str, str]] = []
    first_subj = "artifact:unknown"

    for idx, envelope in enumerate(envelopes):
        art = envelope.get("artifact") or {}
        ev_id = envelope.get("evidence_id") or "ev:unknown"
        subj = f"artifact:{art.get('sha256') or sanitize_path(str(art.get('path') or 'unknown'))}"
        if idx == 0:
            first_subj = subj
        if bundle_id:
            edges.append({"subject": bundle_id, "predicate": "contains_artifact", "object": subj, "provenance": ev_id})
        edges.append({"subject": subj, "predicate": "has_kind", "object": str(art.get("detected_kind") or "unknown"), "provenance": ev_id})
        clean_path = sanitize_path(str(art.get("path") or ""))
        edges.append({"subject": subj, "predicate": "has_path", "object": clean_path, "provenance": ev_id})
        if clean_path:
            edges.append({"subject": subj, "predicate": "targets_artifact_path", "object": f"target:{clean_path}", "provenance": ev_id})

        facets = envelope.get("facets") or {}
        iocs = (facets.get("strings_iocs") or {}).get("data") or {}
        seen_hosts: set[str] = set()
        for u in (iocs.get("urls") or [])[:50]:
            u_str = str(u)
            edges.append({"subject": subj, "predicate": "references_url", "object": u_str, "provenance": ev_id})
            host = extract_domain_host(u_str)
            if host and host not in seen_hosts:
                seen_hosts.add(host)
                edges.append({"subject": subj, "predicate": "references_domain", "object": f"domain:{host}", "provenance": ev_id})
        for d in (iocs.get("domains") or [])[:50]:
            host = extract_domain_host(str(d))
            if host and host not in seen_hosts:
                seen_hosts.add(host)
                edges.append({"subject": subj, "predicate": "references_domain", "object": f"domain:{host}", "provenance": ev_id})
        for ip in (iocs.get("ipv4_addresses") or [])[:50]:
            edges.append({"subject": subj, "predicate": "references_ip", "object": str(ip), "provenance": ev_id})
            edges.append({"subject": subj, "predicate": "references_ip_pivot", "object": f"pivot:ip:{ip}", "provenance": ev_id})
        for cap in (facets.get("capabilities") or {}).get("data") or []:
            edges.append({"subject": subj, "predicate": "exhibits_capability", "object": str(cap.get("id")), "provenance": ev_id})
            if cap.get("attack"):
                edges.append({"subject": f"capability:{cap['id']}", "predicate": "maps_to_attack", "object": str(cap["attack"]), "provenance": ev_id})
        for imp in ((facets.get("pe_imports") or {}).get("data") or {}).get("imports", [])[:50]:
            edges.append({"subject": subj, "predicate": "imports_dll", "object": str(imp.get("dll")), "provenance": ev_id})
        sbom = (facets.get("sbom") or {}).get("data") or {}
        for pkg in (sbom.get("dependencies") or sbom.get("packages") or [])[:50]:
            pname = pkg.get("name") or pkg.get("path")
            if pname:
                edges.append({"subject": subj, "predicate": "embeds_package", "object": f"{pname}@{pkg.get('version', '?')}", "provenance": ev_id})

    root_subj = bundle_id if bundle_id else first_subj
    return {"schema": "re_core.kg_triples/1", "subject": root_subj, "triple_count": len(edges), "triples": edges}
