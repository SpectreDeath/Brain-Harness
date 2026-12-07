"""Layer 3: Persistent tamper-evident OSINT case lifecycle workspace ledger (stdlib only)."""

from __future__ import annotations

import html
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
VALID_ENTITY_TYPES = ("domain", "ip", "email", "handle", "org", "person", "hash", "url", "other")
VALID_TASK_STATUSES = ("pending", "in_progress", "done", "blocked")
VALID_TASK_PRIORITIES = ("low", "medium", "high", "critical")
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
        "entity_count": len(record.get("entities") or []),
        "task_count": len(record.get("tasks") or []),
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
        "entities": [],
        "tasks": [],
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


def add_case_entity(
    cases_dir: str | Path,
    case_id: str,
    *,
    entity_type: str,
    value: str,
    role: str = "subject",
    confidence: float = 1.0,
    notes: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Attach a normalized, deduplicated investigation subject/selector to a managed case."""
    etype = str(entity_type or "").strip().lower()
    if etype not in VALID_ENTITY_TYPES:
        raise TargetFailure("selection", f"Invalid entity_type {entity_type!r}; expected one of {VALID_ENTITY_TYPES}", operation="add_case_entity")
    raw_val = str(value or "").strip()
    if not raw_val:
        raise TargetFailure("selection", "Entity value must be non-empty", operation="add_case_entity")
    conf = float(confidence)
    if not 0.0 <= conf <= 1.0:
        raise TargetFailure("selection", f"confidence must be in [0.0, 1.0], got {confidence}", operation="add_case_entity")

    redacted_val, _ = redact_sensitive_text(raw_val)
    norm_val = redacted_val.lower() if etype in {"domain", "email", "ip", "hash"} else redacted_val
    redacted_notes, _ = redact_sensitive_text(str(notes or "").strip())

    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    entities = record.setdefault("entities", [])
    if any(str(e.get("entity_type") or "") == etype and str(e.get("value") or "").lower() == norm_val.lower() for e in entities):
        raise TargetFailure("conflict", f"Entity {etype}:{norm_val} already tracked in case {case_id!r}", operation="add_case_entity")

    item = {
        "entity_id": f"E-{len(entities) + 1:03d}",
        "entity_type": etype,
        "value": norm_val,
        "role": str(role or "subject").strip() or "subject",
        "confidence": round(conf, 4),
        "notes": redacted_notes,
        "added_at_utc": utc_now_iso(),
    }
    entities.append(item)
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="entity_added",
        summary=f"Tracked {etype} entity {norm_val} ({item['role']})",
        details={"entity_id": item["entity_id"], "entity_type": etype, "role": item["role"]},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_add_entity", budgets=budgets)


def add_case_task(
    cases_dir: str | Path,
    case_id: str,
    *,
    title: str,
    assignee: str = "analyst",
    priority: str = "medium",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Add an investigative task/lead to a managed case checklist."""
    clean_title = str(title or "").strip()
    if not clean_title:
        raise TargetFailure("selection", "Task title must be non-empty", operation="add_case_task")
    prio = str(priority or "medium").strip().lower()
    if prio not in VALID_TASK_PRIORITIES:
        raise TargetFailure("selection", f"Invalid priority {priority!r}; expected one of {VALID_TASK_PRIORITIES}", operation="add_case_task")

    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    tasks = record.setdefault("tasks", [])
    redacted_title, _ = redact_sensitive_text(clean_title)
    now = utc_now_iso()
    item = {
        "task_id": f"T-{len(tasks) + 1:03d}",
        "title": redacted_title,
        "status": "pending",
        "priority": prio,
        "assignee": str(assignee or "analyst").strip() or "analyst",
        "outcome": "",
        "created_at_utc": now,
        "updated_at_utc": now,
    }
    tasks.append(item)
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="task_added",
        summary=f"Created task {item['task_id']} [{prio}]: {redacted_title}",
        details={"task_id": item["task_id"], "priority": prio},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_task_add", budgets=budgets)


def update_case_task(
    cases_dir: str | Path,
    case_id: str,
    task_id: str,
    *,
    status: str,
    outcome: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Update task status and optional redacted outcome inside a managed case."""
    target_status = str(status or "").strip().lower()
    if target_status not in VALID_TASK_STATUSES:
        raise TargetFailure("selection", f"Invalid task status {status!r}; expected one of {VALID_TASK_STATUSES}", operation="update_case_task")
    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    tasks = record.setdefault("tasks", [])
    match = next((t for t in tasks if str(t.get("task_id") or "").upper() == str(task_id or "").strip().upper()), None)
    if match is None:
        raise TargetFailure("selection", f"Task {task_id!r} not found in case {case_id!r}", operation="update_case_task")

    prev = str(match.get("status") or "pending")
    match["status"] = target_status
    if str(outcome or "").strip():
        clean_out, _ = redact_sensitive_text(str(outcome).strip())
        match["outcome"] = clean_out
    match["updated_at_utc"] = utc_now_iso()
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="task_updated",
        summary=f"Task {match['task_id']} {prev} -> {target_status}",
        details={"task_id": match["task_id"], "from": prev, "to": target_status},
    )
    return _wrap_case_envelope(record, case_file, tool="osint_case_task_update", budgets=budgets)


def search_cases(
    cases_dir: str | Path,
    query: str,
    *,
    status: str | None = None,
    tag: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Search across managed cases' metadata, entities, tasks, evidence, cloud links, and analyst notes."""
    b = budgets or Budgets()
    q = str(query or "").strip().lower()
    if not q:
        raise TargetFailure("selection", "Search query must be non-empty", operation="search_cases")
    root = Path(cases_dir).resolve()
    hits: list[dict[str, Any]] = []
    if root.is_dir():
        for cdir in sorted(p for p in root.iterdir() if p.is_dir() and (p / "case.json").is_file()):
            cid = cdir.name
            try:
                record, _ = load_verified_case(root, cid, budgets=b)
            except TargetFailure:
                continue
            if status and record.get("status") != status:
                continue
            if tag and tag not in (record.get("tags") or []):
                continue
            matched_in: list[str] = []
            if any(q in str(record.get(k) or "").lower() for k in ("case_id", "title", "lead", "summary")) or any(q in str(t).lower() for t in (record.get("tags") or [])):
                matched_in.append("metadata")
            if any(q in f"{e.get('entity_type')} {e.get('value')} {e.get('role')} {e.get('notes')}".lower() for e in (record.get("entities") or [])):
                matched_in.append("entities")
            if any(q in f"{t.get('task_id')} {t.get('title')} {t.get('outcome')}".lower() for t in (record.get("tasks") or [])):
                matched_in.append("tasks")
            if any(q in str(n.get("text") or "").lower() for n in (record.get("notes") or [])):
                matched_in.append("notes")
            if any(q in f"{ev.get('label')} {ev.get('path')} {ev.get('evidence_ref')} {ev.get('kind')}".lower() for ev in (record.get("evidence") or [])):
                matched_in.append("evidence")
            if any(q in f"{cl.get('provider')} {cl.get('canonical_uri') or cl.get('remote_uri') or ''} {cl.get('label')}".lower() for cl in (record.get("cloud_links") or [])):
                matched_in.append("cloud_links")
            if matched_in:
                hits.append({
                    "case_id": record["case_id"],
                    "title": record["title"],
                    "status": record["status"],
                    "lead": record.get("lead", ""),
                    "matched_sections": matched_in,
                    "entity_count": len(record.get("entities") or []),
                    "task_count": len(record.get("tasks") or []),
                    "evidence_count": len(record.get("evidence") or []),
                    "updated_at_utc": record["updated_at_utc"],
                })
    data = {"schema": "osint_core.case_search/1", "query": query, "hit_count": len(hits), "matches": hits}
    return build_envelope(
        artifact=make_artifact(str(root), sha256_hex(canonical_json(data).encode("utf-8")), 0, "osint_case_search", f"Case search {query!r}: {len(hits)} hits"),
        facets={"case_search": make_facet("case_search", data, coverage=CoverageDeclaration.complete("records"), item_count=len(hits))},
        signatures=[make_signature("case_custody", "case_search", {"hits": len(hits)})],
        tool="osint_case_search",
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )


def audit_all_cases(cases_dir: str | Path, *, rebuild_index: bool = False, budgets: Budgets | None = None) -> dict[str, Any]:
    """Verify hash-chained custody integrity across every managed case directory and optionally rebuild index.json."""
    b = budgets or Budgets()
    root = Path(cases_dir).resolve()
    results: list[dict[str, Any]] = []
    valid_records: list[dict[str, Any]] = []
    if root.is_dir():
        for cdir in sorted(p for p in root.iterdir() if p.is_dir() and (p / "case.json").is_file()):
            cid = cdir.name
            try:
                rec, _ = load_verified_case(root, cid, budgets=b)
                valid_records.append(rec)
                results.append({"case_id": cid, "valid": True, "status": rec["status"], "event_count": len(rec.get("events") or []), "head_sha256": rec["head_sha256"], "error": None})
            except TargetFailure as exc:
                results.append({"case_id": cid, "valid": False, "status": "unknown", "event_count": 0, "head_sha256": "", "error": exc.reason})

    if rebuild_index and root.is_dir():
        index_rows = [
            {
                "case_id": str(rec["case_id"]),
                "title": rec["title"],
                "status": rec["status"],
                "lead": rec.get("lead", ""),
                "tags": rec.get("tags", []),
                "evidence_count": len(rec.get("evidence") or []),
                "cloud_link_count": len(rec.get("cloud_links") or []),
                "note_count": len(rec.get("notes") or []),
                "entity_count": len(rec.get("entities") or []),
                "task_count": len(rec.get("tasks") or []),
                "updated_at_utc": rec["updated_at_utc"],
                "head_sha256": rec["head_sha256"],
            }
            for rec in sorted(valid_records, key=lambda r: str(r["case_id"]))
        ]
        idx_payload = {"schema": CASE_INDEX_SCHEMA, "case_count": len(index_rows), "cases": index_rows}
        (root / "index.json").write_text(json.dumps(idx_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    passed = sum(1 for r in results if r["valid"])
    failed = len(results) - passed
    data = {
        "schema": "osint_core.case_audit/1",
        "cases_dir": sanitize_path(str(root)),
        "total_cases": len(results),
        "valid_count": passed,
        "invalid_count": failed,
        "index_rebuilt": bool(rebuild_index),
        "all_valid": failed == 0,
        "results": results,
    }
    return build_envelope(
        artifact=make_artifact(str(root), sha256_hex(canonical_json(data).encode("utf-8")), 0, "osint_case_audit", f"Audited {len(results)} cases ({failed} integrity failures)"),
        facets={"case_audit": make_facet("case_audit", data, coverage=CoverageDeclaration.complete("records"), item_count=len(results))},
        signatures=[make_signature("case_custody", "case_audit", {"valid": passed, "invalid": failed})],
        tool="osint_case_audit",
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )


def _sync_records_icm(records_dir: Path, record: dict[str, Any], card_md: str) -> list[str]:
    """Write an ICM case record card under `records/` and rebuild `records/_index.md`."""
    records_dir.mkdir(parents=True, exist_ok=True)
    cid = str(record["case_id"])
    slug = re.sub(r"[^a-z0-9-]+", "-", cid.lower()).strip("-") or "case"
    rec_path = records_dir / f"case-{slug}.md"
    rec_path.write_text(card_md, encoding="utf-8")

    idx_lines = [
        "# Active Records Index (`records/`)",
        "",
        "| Case File | Title |",
        "|---|---|",
    ]
    for fp in sorted(p for p in records_dir.glob("*.md") if p.name != "_index.md"):
        first_h = next((ln[2:].strip() for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.startswith("# ")), fp.stem)
        idx_lines.append(f"| [{fp.name}]({fp.name}) | {first_h} |")
    idx_path = records_dir / "_index.md"
    idx_path.write_text("\n".join(idx_lines) + "\n", encoding="utf-8")
    return [str(rec_path), str(idx_path)]


def export_case_dossier(
    cases_dir: str | Path,
    case_id: str,
    *,
    out_dir: str | Path | None = None,
    records_dir: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Render and optionally write Markdown + HTML case dossiers and sync ICM records/ index."""
    b = budgets or Budgets()
    record, case_file = load_verified_case(cases_dir, case_id, budgets=b)
    cid = record["case_id"]
    entities = record.get("entities") or []
    tasks = record.get("tasks") or []
    evidence = record.get("evidence") or []
    clouds = record.get("cloud_links") or []
    notes = record.get("notes") or []
    events = record.get("events") or []

    md_lines = [
        "---",
        f'id: "{cid}"',
        f'title: "{record["title"]}"',
        f'status: "{record["status"]}"',
        f'lead: "{record.get("lead", "")}"',
        f'head_sha256: "{record["head_sha256"]}"',
        f'updated_at_utc: "{record["updated_at_utc"]}"',
        "---",
        "",
        f"# Investigation Case Dossier: `{cid}` — {record['title']}",
        "",
        f"- **Status:** `{record['status']}` | **Lead:** `{record.get('lead') or 'unassigned'}` | **Tags:** `{', '.join(record.get('tags') or []) or 'none'}`",
        f"- **Head Custody SHA-256:** `{record['head_sha256']}`",
        f"- **Summary:** {record.get('summary') or 'None provided.'}",
        "",
        "## Tracked Subjects & Entities",
        "",
        "| ID | Type | Value | Role | Confidence | Notes |" if entities else "_No entities recorded yet._",
    ]
    if entities:
        md_lines.append("|---|---|---|---|---:|---|")
        for ent in entities:
            md_lines.append(f"| `{ent['entity_id']}` | `{ent['entity_type']}` | `{ent['value']}` | `{ent['role']}` | {ent['confidence']:.2f} | {ent.get('notes') or ''} |")

    md_lines.extend(["", "## Investigative Tasks", "", "| ID | Priority | Status | Assignee | Title | Outcome |" if tasks else "_No tasks recorded yet._"])
    if tasks:
        md_lines.append("|---|---|---|---|---|---|")
        for t in tasks:
            md_lines.append(f"| `{t['task_id']}` | `{t['priority']}` | `{t['status']}` | `{t['assignee']}` | {t['title']} | {t.get('outcome') or '-'} |")

    md_lines.extend(["", "## Evidence Ledger", "", "| Ref | Kind | Label | SHA-256 | Path |" if evidence else "_No evidence attached yet._"])
    if evidence:
        md_lines.append("|---|---|---|---|---|")
        for ev in evidence:
            md_lines.append(f"| `{ev['evidence_ref']}` | `{ev['kind']}` | {ev.get('label') or '-'} | `{str(ev.get('artifact_sha256') or '-')[:24]}` | `{ev.get('path') or '-'}` |")

    md_lines.extend(["", "## Cloud Vault Links", ""])
    if clouds:
        for cl in clouds:
            md_lines.append(f"- **{cl.get('provider')}** (`{cl.get('role')}`): `{cl.get('canonical_uri') or cl.get('remote_uri') or ''}`")
    else:
        md_lines.append("_No cloud storage links bound._")

    md_lines.extend(["", "## Analyst Notes", ""])
    if notes:
        for n in notes:
            hyp = f" (`{n['hypothesis_id']}`)" if n.get("hypothesis_id") else ""
            md_lines.append(f"- **{n['note_id']}** by `{n['author']}`{hyp} [{n['created_at_utc']}]: {n['text']}")
    else:
        md_lines.append("_No notes recorded._")

    md_lines.extend(["", "## Hash-Chained Custody Timeline", "", "| Seq | Timestamp (UTC) | Kind | Summary | Event SHA-256 |", "|---:|---|---|---|---|"])
    for ev in events:
        md_lines.append(f"| {ev['seq']} | {ev['timestamp_utc']} | `{ev['kind']}` | {ev['summary']} | `{str(ev['event_sha256'])[:16]}` |")
    dossier_md = "\n".join(md_lines) + "\n"

    html_doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        f"<title>OSINT Case {html.escape(cid)}</title>"
        "<style>body{font-family:Segoe UI,system-ui,sans-serif;background:#0d1117;color:#e6edf3;max-width:980px;margin:28px auto;padding:0 18px;}pre{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:16px;white-space:pre-wrap;}</style>"
        f"</head><body><h1>OSINT Case Dossier: {html.escape(cid)}</h1><pre>{html.escape(dossier_md)}</pre></body></html>\n"
    )

    written_files: list[str] = []
    if out_dir is not None:
        dest = Path(out_dir).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        md_p = dest / f"{cid}_dossier.md"
        html_p = dest / f"{cid}_dossier.html"
        md_p.write_text(dossier_md, encoding="utf-8")
        html_p.write_text(html_doc, encoding="utf-8")
        written_files.extend([str(md_p), str(html_p)])

    if records_dir is not None:
        written_files.extend(_sync_records_icm(Path(records_dir).resolve(), record, dossier_md))

    data = {
        "schema": "osint_core.case_dossier/1",
        "case_id": cid,
        "status": record["status"],
        "head_sha256": record["head_sha256"],
        "dossier_sha256": sha256_hex(dossier_md.encode("utf-8")),
        "written_files": [sanitize_path(p) for p in written_files],
        "dossier_markdown": dossier_md,
    }
    return build_envelope(
        artifact=make_artifact(str(case_file), data["dossier_sha256"], len(dossier_md.encode("utf-8")), "osint_case_dossier", f"Dossier for {cid}"),
        facets={"case_dossier": make_facet("case_dossier", data, coverage=CoverageDeclaration.complete("records"), item_count=len(events))},
        signatures=[make_signature("case_custody", cid, {"head_sha256": record["head_sha256"], "dossier_sha256": data["dossier_sha256"]})],
        tool="osint_case_export",
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )
