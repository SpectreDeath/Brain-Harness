"""Layer 3: Persistent tamper-evident OSINT case lifecycle workspace ledger (stdlib only)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Sequence

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    canonical_json,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import (
    Budgets,
    TargetFailure,
    bounded_read_bytes,
    redact_sensitive_text,
    sanitize_path,
    utc_now_iso,
)

CASE_RECORD_SCHEMA = "osint_core.case_record/1"
CASE_INDEX_SCHEMA = "osint_core.case_index/1"
VALID_CASE_STATUSES = ("open", "active", "paused", "closed", "archived")
VALID_CASE_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"active", "paused", "closed", "archived"}),
    "active": frozenset({"paused", "closed", "archived"}),
    "paused": frozenset({"active", "closed", "archived"}),
    "closed": frozenset({"active", "archived"}),
    "archived": frozenset({"active"}),
}
_CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")


def validate_case_id(case_id: str) -> str:
    """Validate a safe single-segment case identifier without path traversal."""
    clean = str(case_id or "").strip()
    if not _CASE_ID_RE.fullmatch(clean) or ".." in clean:
        raise TargetFailure(
            "selection",
            f"Invalid case_id {case_id!r}; expected 2-64 chars of [A-Za-z0-9._-]",
            operation="validate_case_id",
        )
    return clean


def _case_paths(cases_dir: str | Path, case_id: str) -> tuple[Path, Path]:
    root = Path(cases_dir).resolve()
    cid = validate_case_id(case_id)
    cdir = (root / cid).resolve()
    if root not in cdir.parents:
        raise TargetFailure("access", f"Case path escapes workspace root: {cid}", operation="case_path")
    return cdir, cdir / "case.json"


def _event_digest(prev_hash: str, event_body: dict[str, Any]) -> str:
    return sha256_hex(f"{prev_hash}:{canonical_json(event_body)}")


def verify_case_chain(record: dict[str, Any], *, case_path: Path | None = None) -> None:
    """Verify hash-chained audit events and required fields on a case record."""
    if not isinstance(record, dict) or record.get("schema") != CASE_RECORD_SCHEMA:
        raise TargetFailure("malformed", "Case file is not a valid osint_core.case_record/1", operation="verify_case_chain", path=case_path, format="json")
    events = record.get("events")
    if not isinstance(events, list) or not events:
        raise TargetFailure("integrity", "Case record missing initial custody event", operation="verify_case_chain", path=case_path, integrity_check="case_event_chain")
    prev = "genesis"
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict) or ev.get("prev_sha256") != prev:
            raise TargetFailure("integrity", f"Case custody chain broken at event #{idx}", operation="verify_case_chain", path=case_path, integrity_check="case_event_chain")
        body = {k: v for k, v in ev.items() if k != "event_sha256"}
        expected = _event_digest(prev, body)
        if ev.get("event_sha256") != expected:
            raise TargetFailure("integrity", f"Case event #{idx} SHA-256 mismatch", operation="verify_case_chain", path=case_path, integrity_check="case_event_chain")
        prev = expected


def _append_case_event(record: dict[str, Any], *, kind: str, summary: str, details: dict[str, Any] | None = None) -> None:
    events = record.setdefault("events", [])
    prev = str(events[-1]["event_sha256"]) if events else "genesis"
    now = utc_now_iso()
    body = {
        "seq": len(events) + 1,
        "timestamp_utc": now,
        "kind": kind,
        "summary": summary,
        "details": details or {},
        "prev_sha256": prev,
    }
    events.append({**body, "event_sha256": _event_digest(prev, body)})
    record["updated_at_utc"] = now
    record["head_sha256"] = events[-1]["event_sha256"]


def _sync_index(cases_root: Path, record: dict[str, Any]) -> None:
    index_path = cases_root / "index.json"
    items: dict[str, dict[str, Any]] = {}
    if index_path.is_file():
        raw = json.loads(bounded_read_bytes(index_path, 4 * 1024 * 1024, operation="read_case_index").decode("utf-8"))
        for row in raw.get("cases") or []:
            if isinstance(row, dict) and row.get("case_id"):
                items[str(row["case_id"])] = row
    cid = str(record["case_id"])
    items[cid] = {
        "case_id": cid,
        "title": record["title"],
        "status": record["status"],
        "lead": record.get("lead", ""),
        "tags": record.get("tags", []),
        "evidence_count": len(record.get("evidence") or []),
        "cloud_link_count": len(record.get("cloud_links") or []),
        "note_count": len(record.get("notes") or []),
        "updated_at_utc": record["updated_at_utc"],
        "head_sha256": record["head_sha256"],
    }
    ordered = [items[k] for k in sorted(items)]
    payload = {"schema": CASE_INDEX_SCHEMA, "case_count": len(ordered), "cases": ordered}
    cases_root.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _wrap_case_envelope(record: dict[str, Any], case_file: Path, *, tool: str, budgets: Budgets | None = None) -> dict[str, Any]:
    raw_bytes = json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
    digest = sha256_hex(raw_bytes)
    art = make_artifact(
        str(case_file),
        digest,
        len(raw_bytes),
        "osint_case_record",
        f"Case {record['case_id']} ({record['status']}, {len(record.get('evidence') or [])} evidence, {len(record.get('cloud_links') or [])} cloud links)",
    )
    facets = {
        "case_record": make_facet(
            "case_record",
            record,
            coverage=CoverageDeclaration.complete("records"),
            item_count=len(record.get("events") or []),
        )
    }
    sigs = [
        make_signature(
            "case_custody",
            record["case_id"],
            {"status": record["status"], "head_sha256": record["head_sha256"], "event_count": len(record.get("events") or [])},
        )
    ]
    return build_envelope(
        artifact=art,
        facets=facets,
        signatures=sigs,
        tool=tool,
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=budgets,
    )


def load_verified_case(cases_dir: str | Path, case_id: str, *, budgets: Budgets | None = None) -> tuple[dict[str, Any], Path]:
    """Read and cryptographically verify a managed case record from disk."""
    b = budgets or Budgets()
    _, case_file = _case_paths(cases_dir, case_id)
    if not case_file.is_file():
        raise TargetFailure("selection", f"Case {case_id!r} does not exist", operation="load_case", path=case_file)
    try:
        record = json.loads(bounded_read_bytes(case_file, b.max_bytes, operation="load_case").decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Corrupt case JSON in {sanitize_path(case_file)}: {exc}", operation="load_case", path=case_file, format="json") from exc
    verify_case_chain(record, case_path=case_file)
    return record, case_file


def save_verified_case(cases_dir: str | Path, record: dict[str, Any], case_file: Path) -> None:
    """Persist an updated case record and synchronize ``index.json``."""
    verify_case_chain(record, case_path=case_file)
    case_file.parent.mkdir(parents=True, exist_ok=True)
    case_file.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _sync_index(Path(cases_dir).resolve(), record)


def append_case_event_and_save(
    cases_dir: str | Path,
    record: dict[str, Any],
    case_file: Path,
    *,
    kind: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a hash-chained custody event, persist case.json, and update index.json."""
    _append_case_event(record, kind=kind, summary=summary, details=details)
    save_verified_case(cases_dir, record, case_file)
    return record


def create_case(
    cases_dir: str | Path,
    *,
    case_id: str,
    title: str,
    lead: str = "",
    tags: Sequence[str] | None = None,
    summary: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Initialize a new persistent OSINT investigation case and return a sealed ``osint_core.envelope/1``."""
    cid = validate_case_id(case_id)
    clean_title = str(title or "").strip()
    if not clean_title:
        raise TargetFailure("selection", "Case title must be non-empty", operation="create_case")
    cdir, case_file = _case_paths(cases_dir, cid)
    if case_file.exists():
        raise TargetFailure("conflict", f"Case {cid!r} already exists", operation="create_case", path=case_file)

    now = utc_now_iso()
    redacted_summary, _ = redact_sensitive_text(summary.strip())
    record: dict[str, Any] = {
        "schema": CASE_RECORD_SCHEMA,
        "case_id": cid,
        "title": clean_title,
        "status": "open",
        "lead": lead.strip(),
        "tags": sorted({t.strip() for t in (tags or []) if t.strip()}),
        "summary": redacted_summary,
        "created_at_utc": now,
        "updated_at_utc": now,
        "evidence": [],
        "cloud_links": [],
        "notes": [],
        "events": [],
    }
    cdir.mkdir(parents=True, exist_ok=True)
    append_case_event_and_save(cases_dir, record, case_file, kind="case_created", summary=f"Created case {cid}: {clean_title}")
    return _wrap_case_envelope(record, case_file, tool="osint_case_create", budgets=budgets)


def list_cases(cases_dir: str | Path, *, status: str | None = None, tag: str | None = None, budgets: Budgets | None = None) -> dict[str, Any]:
    """List persistent OSINT cases from ``cases_dir/index.json`` with optional filters."""
    b = budgets or Budgets()
    root = Path(cases_dir).resolve()
    index_path = root / "index.json"
    if not index_path.is_file():
        return {"schema": CASE_INDEX_SCHEMA, "case_count": 0, "cases": []}
    raw = json.loads(bounded_read_bytes(index_path, b.max_bytes, operation="list_cases").decode("utf-8"))
    rows = [
        r
        for r in (raw.get("cases") or [])
        if isinstance(r, dict)
        and (not status or r.get("status") == status)
        and (not tag or tag in (r.get("tags") or []))
    ]
    return {"schema": CASE_INDEX_SCHEMA, "case_count": len(rows), "cases": rows}


def get_case(cases_dir: str | Path, case_id: str, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load and verify a single managed case record as ``osint_core.envelope/1``."""
    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    return _wrap_case_envelope(record, case_file, tool="osint_case_show", budgets=budgets)


def add_case_evidence(
    cases_dir: str | Path,
    case_id: str,
    *,
    evidence_path: str | Path | None = None,
    evidence_id_ref: str | None = None,
    artifact_sha256: str | None = None,
    kind: str = "capture",
    label: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Attach a local capture/envelope/bundle reference with SHA-256 digest to a managed case."""
    b = budgets or Budgets()
    record, case_file = load_verified_case(cases_dir, case_id, budgets=b)

    sha = artifact_sha256
    ev_ref = evidence_id_ref
    rel_path = ""
    if evidence_path is not None:
        ep = Path(evidence_path)
        raw = bounded_read_bytes(ep, b.max_bytes, operation="add_case_evidence")
        sha = sha or sha256_hex(raw)
        rel_path = sanitize_path(str(ep))
        if ev_ref is None and ep.suffix.lower() == ".json":
            try:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict):
                    ev_ref = parsed.get("evidence_id") or parsed.get("bundle_id")
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
    elif not ev_ref and not sha:
        raise TargetFailure("selection", "Provide evidence_path, evidence_id_ref, or artifact_sha256", operation="add_case_evidence")

    entry = {
        "evidence_ref": ev_ref or (f"sha256:{sha[:16]}" if sha else label),
        "path": rel_path,
        "artifact_sha256": sha,
        "kind": kind.strip() or "capture",
        "label": label.strip(),
        "added_at_utc": utc_now_iso(),
    }
    existing = {(e.get("evidence_ref"), e.get("artifact_sha256"), e.get("path")) for e in record["evidence"]}
    sig = (entry["evidence_ref"], entry["artifact_sha256"], entry["path"])
    if sig in existing:
        raise TargetFailure("conflict", f"Evidence item already attached to case {case_id!r}", operation="add_case_evidence")

    record["evidence"].append(entry)
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="evidence_added",
        summary=f"Attached {entry['kind']} ({entry['evidence_ref']})",
        details={"path": entry["path"], "artifact_sha256": entry["artifact_sha256"]},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_add_evidence", budgets=b)


def add_case_note(
    cases_dir: str | Path,
    case_id: str,
    *,
    note: str,
    author: str = "analyst",
    hypothesis_id: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Record a secret-redacted analytical note in a managed case custody log."""
    clean_note = str(note or "").strip()
    if not clean_note:
        raise TargetFailure("selection", "Case note cannot be empty", operation="add_case_note")
    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    redacted, rules = redact_sensitive_text(clean_note)
    item = {
        "note_id": f"N-{len(record['notes']) + 1:03d}",
        "author": author.strip() or "analyst",
        "hypothesis_id": hypothesis_id,
        "text": redacted,
        "redaction_rules": rules,
        "created_at_utc": utc_now_iso(),
    }
    record["notes"].append(item)
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="note_added",
        summary=f"Recorded analytical note {item['note_id']} by {item['author']}",
        details={"note_id": item["note_id"], "redacted_count": len(rules)},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_note", budgets=budgets)


def transition_case_status(
    cases_dir: str | Path,
    case_id: str,
    *,
    status: str,
    reason: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Transition a case lifecycle state with validated state-machine edges."""
    target = str(status or "").strip().lower()
    if target not in VALID_CASE_STATUSES:
        raise TargetFailure("selection", f"Invalid status {status!r}; expected one of {VALID_CASE_STATUSES}", operation="transition_case_status")
    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    current = str(record.get("status") or "open")
    if target == current:
        raise TargetFailure("conflict", f"Case {case_id!r} is already in status {current!r}", operation="transition_case_status")
    if target not in VALID_CASE_TRANSITIONS.get(current, frozenset()):
        raise TargetFailure("conflict", f"Invalid transition {current!r} -> {target!r}", operation="transition_case_status")

    record["status"] = target
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="status_changed",
        summary=f"Status {current} -> {target}" + (f": {reason.strip()}" if reason.strip() else ""),
        details={"from": current, "to": target},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_status", budgets=budgets)
