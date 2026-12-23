"""Pure-stdlib Patchbay session graph builder, repeated-work detector & replay/scrub export.

Original stdlib implementation (no new dependencies):
- Parses receipts and run records strictly as inert JSON/text (never executes data).
- Builds a directed session DAG with typed nodes (`step`, `agent`, `approval`) and
  typed edges (`delegation`, `command`, `approval-wait`).
- Fails closed on missing receipts, unverified/malformed receipt identifiers,
  symlink/path escapes on receipt references, duplicate nodes, dangling edges,
  invalid node/edge types, and cycles.
- Detects repeated work when distinct `step` nodes share the same canonical
  `(step_key, inputs_hash)` digest.
- Produces a deterministic, data-only replay/scrub JSON export for dashboard rendering
  with generic sanitized labels and flagged-but-never-executed suspicious patterns.
"""

from __future__ import annotations

from collections import deque
import math
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_json

PATCHBAY_GRAPH_SCHEMA = "gov_core.patchbay_graph/1"
PATCHBAY_REPLAY_SCHEMA = "gov_core.patchbay_replay/1"
PATCHBAY_REPORT_SCHEMA = "gov_core.patchbay_pipeline_report/1"

VALID_NODE_TYPES = frozenset({"step", "agent", "approval"})
VALID_EDGE_TYPES = frozenset({"delegation", "command", "approval-wait"})
VALID_APPROVAL_STATUSES = frozenset({"pending", "approved", "denied"})

MAX_NODES = 2_000
MAX_EDGES = 8_000
MAX_LABEL_BYTES = 256
MAX_ID_BYTES = 160
MAX_RECEIPTS = 1_000

_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_COMPB_RX = re.compile(r"^compb:[0-9a-f]{64}$")
_PREFIXED_DIGEST_RX = re.compile(r"^[a-z][a-z0-9_]{1,16}:[0-9a-f]{64}$")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}$")
_LOCAL_PATH_RX = re.compile(r"(?i)(?:[A-Za-z]:\\|/Users/|/home/[^/\s]+/)[^\s\"']*")

_SUSPICIOUS_EXEC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python_eval_exec", re.compile(r"\b(?:eval|exec|compile)\s*\(", re.IGNORECASE)),
    ("python_import", re.compile(r"\b__import__\s*\(", re.IGNORECASE)),
    ("subprocess_or_os_system", re.compile(r"\b(?:subprocess|os\.system|os\.popen|shutil\.rmtree)\b", re.IGNORECASE)),
    ("shell_command_subst", re.compile(r"\$\([^)]+\)|`[^`]+`")),
    ("html_script_tag", re.compile(r"<\s*script\b", re.IGNORECASE)),
    ("prompt_directive_override", re.compile(r"\bignore\s+(?:all\s+)?previous\s+instructions\b", re.IGNORECASE)),
)


def _strip_control_chars(text: str) -> str:
    return _CONTROL_CHAR_RX.sub("", text)


def _scan_inert_patterns(text: str) -> list[str]:
    hits: list[str] = []
    for name, pattern in _SUSPICIOUS_EXEC_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits


def _sanitize_label(raw: Any, *, fallback: str, flags: list[dict[str, str]], node_or_edge_id: str) -> str:
    """Return a bounded, inert, generic plain-text label with local paths redacted."""
    text = str(raw if raw is not None else "").strip()
    if not text:
        return fallback
    cleaned = _strip_control_chars(text)
    if _LOCAL_PATH_RX.search(cleaned):
        cleaned = _LOCAL_PATH_RX.sub("<path>", cleaned)
    hits = _scan_inert_patterns(cleaned)
    if hits:
        flags.append({"ref": node_or_edge_id, "patterns": ",".join(hits), "action": "kept_as_inert_data"})
    encoded = cleaned.encode("utf-8")
    if len(encoded) > MAX_LABEL_BYTES:
        cleaned = encoded[:MAX_LABEL_BYTES].decode("utf-8", errors="ignore").rstrip()
    return cleaned or fallback


def _require_id(raw: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(raw, str):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty string", operation=operation)
    val = _strip_control_chars(raw).strip()
    if not val or len(val.encode("utf-8")) > MAX_ID_BYTES:
        raise TargetFailure("malformed", f"Field {field_name!r} is empty or exceeds {MAX_ID_BYTES} bytes", operation=operation)
    if not _SAFE_ID_RX.match(val):
        raise TargetFailure("malformed", f"Field {field_name!r} contains disallowed characters: {val!r}", operation=operation)
    return val


def _require_strict_bool(value: Any, *, field_name: str, operation: str) -> bool:
    if not isinstance(value, bool):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict boolean (true/false), got {type(value).__name__}",
            operation=operation,
        )
    return value


def _require_optional_nonneg_float(value: Any, *, field_name: str, operation: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a finite number >= 0", operation=operation)
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        raise TargetFailure("malformed", f"Field {field_name!r} must be a finite number >= 0", operation=operation)
    return num


def _is_valid_digest_token(token: str) -> bool:
    return bool(_HEX64_RX.match(token) or _COMPB_RX.match(token) or _PREFIXED_DIGEST_RX.match(token))


def _resolve_receipt_path(base_dir: Path, raw_ref: str, *, operation: str) -> Path:
    """Resolve a receipt file path confined inside ``base_dir`` without following symlinks outside it."""
    if not raw_ref or "\x00" in raw_ref:
        raise TargetFailure("malformed", "Receipt path reference is empty or contains NUL", operation=operation)
    rel = Path(raw_ref)
    if rel.is_absolute():
        raise TargetFailure("access", f"Absolute receipt path refused: {raw_ref!r}", operation=operation)
    base_resolved = base_dir.resolve()
    candidate = base_dir / rel
    if candidate.is_symlink():
        raise TargetFailure("access", f"Symlinked receipt file refused: {raw_ref!r}", operation=operation)
    for parent in candidate.parents:
        if parent == base_resolved:
            break
        if parent.is_relative_to(base_resolved) and parent.is_symlink():
            raise TargetFailure("access", f"Symlinked receipt directory refused: {raw_ref!r}", operation=operation)
    try:
        resolved = candidate.resolve()
        resolved.relative_to(base_resolved)
    except (ValueError, OSError) as exc:
        raise TargetFailure("access", f"Receipt path escapes manifest directory: {raw_ref!r}", operation=operation) from exc
    if not resolved.is_file():
        raise TargetFailure("integrity", f"Missing required receipt file: {raw_ref!r}", operation=operation, format="receipt")
    return resolved


def _verify_and_normalize_receipt(
    receipt_obj: Any,
    *,
    expected_ref: str | None = None,
    operation: str = "build_patchbay_session_graph",
) -> dict[str, Any]:
    """Validate a receipt dict and compute/verify its canonical digest."""
    if not isinstance(receipt_obj, dict):
        raise TargetFailure("malformed", "Receipt record must be a JSON object", operation=operation, format="receipt")
    receipt_id = str(receipt_obj.get("receipt_id") or receipt_obj.get("bundle_id") or "").strip()
    if not receipt_id or not _is_valid_digest_token(receipt_id):
        raise TargetFailure(
            "integrity",
            f"Receipt {expected_ref or '<inline>'!r} missing valid digest receipt_id (expected '<prefix>:<64hex>' or 64-hex sha256)",
            operation=operation,
            format="receipt",
            integrity_check="receipt_id_format",
        )
    if expected_ref is not None and receipt_obj.get("receipt_id") is not None and str(receipt_obj["receipt_id"]).strip() != receipt_id:
        raise TargetFailure("integrity", f"Receipt ID mismatch for {expected_ref!r}", operation=operation, format="receipt")

    declared_sha = receipt_obj.get("sha256")
    payload_verified = False
    if declared_sha is not None:
        dsha = str(declared_sha).strip().lower()
        if not _HEX64_RX.match(dsha):
            raise TargetFailure("integrity", f"Receipt {receipt_id!r} has malformed sha256 digest", operation=operation, format="receipt")
        if "payload" in receipt_obj:
            actual_sha = sha256_hex(canonical_json(receipt_obj["payload"]))
            if actual_sha != dsha:
                raise TargetFailure(
                    "integrity",
                    f"Receipt {receipt_id!r} payload sha256 mismatch: declared {dsha[:12]} != actual {actual_sha[:12]}",
                    operation=operation,
                    format="receipt",
                    integrity_check="payload_sha256",
                )
            payload_verified = True

    steps = receipt_obj.get("steps")
    if steps is not None and not isinstance(steps, list):
        raise TargetFailure("malformed", f"Receipt {receipt_id!r} field 'steps' must be a list", operation=operation, format="receipt")

    # Verify compb:<sha256> receipt IDs strictly; unverified compb IDs never pass as verified.
    if _COMPB_RX.match(receipt_id):
        if str(receipt_obj.get("schema") or "") == "compose_core.receipt/1" and isinstance(steps, list):
            core_body = {k: v for k, v in receipt_obj.items() if k != "receipt_id"}
            expected_id = "compb:" + sha256_hex(canonical_json(core_body))
            if expected_id != receipt_id:
                raise TargetFailure(
                    "integrity",
                    f"Composition receipt checksum mismatch: declared {receipt_id[:18]} != expected {expected_id[:18]}",
                    operation=operation,
                    format="receipt",
                    integrity_check="receipt_id",
                )
            checksum_verified = True
        else:
            checksum_verified = False
    else:
        checksum_verified = payload_verified

    return {
        "receipt_id": receipt_id,
        "schema": str(receipt_obj.get("schema") or "generic_receipt/1"),
        "checksum_verified": checksum_verified,
        "digest": sha256_hex(canonical_json(receipt_obj)),
        "raw": receipt_obj,
    }


def _require_verified_receipt(norm: dict[str, Any], *, require_receipts: bool, operation: str) -> None:
    """Reject unverified compb/sha256 receipts when receipts are required (fail closed)."""
    if require_receipts and not norm["checksum_verified"]:
        raise TargetFailure(
            "integrity",
            f"Unverified receipt {norm['receipt_id']!r} rejected when require_receipts=True (fail closed: no verifiable compb/payload sha256)",
            operation=operation,
            format="receipt",
            integrity_check="receipt_checksum_verified",
        )


def _compute_inputs_hash(node: dict[str, Any]) -> str | None:
    """Compute a deterministic canonical inputs hash, or None when inputs are missing/unknown."""
    raw_hash = node.get("inputs_hash")
    if raw_hash is not None:
        raw = str(raw_hash).strip().lower()
        if not raw:
            return None
        if _HEX64_RX.match(raw):
            return raw
        if _PREFIXED_DIGEST_RX.match(raw):
            return raw.split(":", 1)[1]
        return sha256_hex(canonical_json({"inputs_hash_raw": _strip_control_chars(raw)}))
    if "inputs" in node and node["inputs"] is not None:
        return sha256_hex(canonical_json(node["inputs"]))
    return None


def _find_cycle_and_topo(node_ids: list[str], edges: list[dict[str, Any]]) -> list[str]:
    """Return deterministic topological order or raise TargetFailure('integrity') listing a cycle."""
    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    indeg: dict[str, int] = {nid: 0 for nid in node_ids}
    for edge in edges:
        src = edge["source"]
        dst = edge["target"]
        adj[src].append(dst)
        indeg[dst] += 1
    for nid in adj:
        adj[nid].sort()

    queue: deque[str] = deque(sorted(nid for nid, deg in indeg.items() if deg == 0))
    topo: list[str] = []
    while queue:
        cur = queue.popleft()
        topo.append(cur)
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)

    if len(topo) == len(node_ids):
        return topo

    # Extract a concrete cycle path via deterministic 3-color DFS for clear failure reporting.
    color: dict[str, int] = {nid: 0 for nid in node_ids}  # 0=white, 1=gray, 2=black
    stack: list[str] = []
    cycle_path: list[str] = []

    def _dfs(u: str) -> bool:
        color[u] = 1
        stack.append(u)
        for v in adj[u]:
            if color[v] == 1:
                idx = stack.index(v)
                cycle_path.extend(stack[idx:])
                cycle_path.append(v)
                return True
            if color[v] == 0 and _dfs(v):
                return True
        stack.pop()
        color[u] = 2
        return False

    for nid in sorted(node_ids):
        if color[nid] == 0 and _dfs(nid):
            break

    desc = " -> ".join(cycle_path) if cycle_path else "unknown cycle"
    raise TargetFailure(
        "integrity",
        f"Cycle detected in patchbay session graph (fail closed): {desc}",
        operation="build_patchbay_session_graph",
        format="session_graph",
        integrity_check="acyclic_dag",
    )


def _ingest_compose_receipt_fallback(
    spec: dict[str, Any],
    receipts_by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Derive generic step/agent nodes and command edges directly when only receipts are supplied."""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_agents: set[str] = set()
    seen_steps: set[str] = set()
    edge_seq = 0
    for r_idx, r_entry in enumerate(receipts_by_id.values(), 1):
        raw = r_entry["raw"]
        rid = r_entry["receipt_id"]
        steps = raw.get("steps")
        if not isinstance(steps, list):
            continue
        prev_step_id: str | None = None
        for idx, st in enumerate(steps, 1):
            if not isinstance(st, dict):
                continue
            raw_sid = str(st.get("step_id") or st.get("id") or f"step-{idx:03d}")
            sid = f"step:{raw_sid}"
            if sid in seen_steps:
                sid = f"step:r{r_idx}-{idx:03d}-{raw_sid}"
            seen_steps.add(sid)
            harness = str(st.get("harness") or st.get("agent") or "agent-default")
            aid = f"agent:{harness}"
            if aid not in seen_agents:
                seen_agents.add(aid)
                nodes.append({"id": aid, "type": "agent", "label": harness})
            step_node: dict[str, Any] = {
                "id": sid,
                "type": "step",
                "label": raw_sid,
                "step_key": str(st.get("step_key") or raw_sid),
                "inputs_hash": st.get("inputs_hash"),
                "duration_ms": st.get("duration_ms"),
                "receipt_id": rid,
            }
            if "inputs" in st and st["inputs"] is not None:
                step_node["inputs"] = st["inputs"]
            elif st.get("args"):
                step_node["inputs"] = {"args": st["args"]}
            nodes.append(step_node)
            edge_seq += 1
            edges.append({"id": f"e-del-{edge_seq:04d}", "source": aid, "target": sid, "type": "delegation", "label": "dispatches"})
            if prev_step_id is not None:
                edge_seq += 1
                edges.append({"id": f"e-cmd-{edge_seq:04d}", "source": prev_step_id, "target": sid, "type": "command", "label": "feeds"})
            prev_step_id = sid
    if not nodes and isinstance(spec.get("nodes"), list):
        return spec["nodes"], spec.get("edges") or []
    return nodes, edges


def build_patchbay_session_graph(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<patchbay_session>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Build a validated acyclic Patchbay session graph envelope and dashboard replay export."""
    op = "build_patchbay_session_graph"
    b = budgets or Budgets()
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Patchbay session spec must be a JSON object", operation=op)

    require_receipts = _require_strict_bool(spec.get("require_receipts", True), field_name="require_receipts", operation=op)
    flags: list[dict[str, str]] = []
    session_id = _require_id(str(spec.get("session_id") or "session-001"), field_name="session_id", operation=op)
    session_label = _sanitize_label(spec.get("label") or session_id, fallback=session_id, flags=flags, node_or_edge_id=session_id)

    # 1. Load and validate receipts (inline dicts and/or confined relative file references).
    receipts_by_id: dict[str, dict[str, Any]] = {}
    receipt_aliases: dict[str, str] = {}

    raw_receipt_files = spec.get("receipt_files") or []
    if not isinstance(raw_receipt_files, list):
        raise TargetFailure("malformed", "Field 'receipt_files' must be a list", operation=op)
    if len(raw_receipt_files) > MAX_RECEIPTS:
        raise TargetFailure("truncated", f"receipt_files exceeds limit {MAX_RECEIPTS}", operation=op)
    for rf in raw_receipt_files:
        if not isinstance(rf, str) or not rf.strip():
            raise TargetFailure("malformed", "Each entry in 'receipt_files' must be a non-empty relative path", operation=op)
        if base_dir is None:
            raise TargetFailure("integrity", f"Cannot resolve receipt file {rf!r} without base_dir", operation=op, format="receipt")
        resolved = _resolve_receipt_path(base_dir, rf.strip(), operation=op)
        rec_obj = bounded_read_json(resolved, b.max_bytes, operation=op)
        norm = _verify_and_normalize_receipt(rec_obj, expected_ref=rf.strip(), operation=op)
        _require_verified_receipt(norm, require_receipts=require_receipts, operation=op)
        receipts_by_id[norm["receipt_id"]] = norm
        receipt_aliases[rf.strip()] = norm["receipt_id"]

    raw_receipts = spec.get("receipts") or []
    if isinstance(raw_receipts, dict):
        if len(raw_receipts) > MAX_RECEIPTS:
            raise TargetFailure("truncated", f"receipts exceeds limit {MAX_RECEIPTS}", operation=op)
        for alias, rec_obj in raw_receipts.items():
            norm = _verify_and_normalize_receipt(rec_obj, expected_ref=str(alias), operation=op)
            _require_verified_receipt(norm, require_receipts=require_receipts, operation=op)
            receipts_by_id[norm["receipt_id"]] = norm
            receipt_aliases[str(alias)] = norm["receipt_id"]
    elif isinstance(raw_receipts, list):
        if len(raw_receipts) > MAX_RECEIPTS:
            raise TargetFailure("truncated", f"receipts exceeds limit {MAX_RECEIPTS}", operation=op)
        for rec_obj in raw_receipts:
            norm = _verify_and_normalize_receipt(rec_obj, operation=op)
            _require_verified_receipt(norm, require_receipts=require_receipts, operation=op)
            receipts_by_id[norm["receipt_id"]] = norm
    else:
        raise TargetFailure("malformed", "Field 'receipts' must be a list or object", operation=op)

    # Fail closed if receipts are required and none were supplied.
    if require_receipts and not receipts_by_id:
        raise TargetFailure(
            "integrity",
            "Missing required receipts: session graph requires at least one valid receipt (fail closed)",
            operation=op,
            format="receipt",
            integrity_check="receipt_present",
        )

    # 2. Extract nodes and edges (explicit graph spec, or derived from receipts).
    raw_nodes = spec.get("nodes")
    raw_edges = spec.get("edges")
    if raw_nodes is None and raw_edges is None:
        raw_nodes, raw_edges = _ingest_compose_receipt_fallback(spec, receipts_by_id)
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise TargetFailure("malformed", "Fields 'nodes' and 'edges' must be lists", operation=op)
    if len(raw_nodes) > MAX_NODES:
        raise TargetFailure("truncated", f"Node count {len(raw_nodes)} exceeds MAX_NODES={MAX_NODES}", operation=op)
    if len(raw_edges) > MAX_EDGES:
        raise TargetFailure("truncated", f"Edge count {len(raw_edges)} exceeds MAX_EDGES={MAX_EDGES}", operation=op)

    nodes: list[dict[str, Any]] = []
    node_map: dict[str, dict[str, Any]] = {}
    node_counts = {"step": 0, "agent": 0, "approval": 0}
    approvals_summary = {"pending": 0, "approved": 0, "denied": 0}

    for idx, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"Node at index {idx} must be an object", operation=op)
        nid = _require_id(item.get("id"), field_name=f"nodes[{idx}].id", operation=op)
        if nid in node_map:
            raise TargetFailure("conflict", f"Duplicate node ID {nid!r}", operation=op)
        ntype = str(item.get("type") or "").strip().lower()
        if ntype not in VALID_NODE_TYPES:
            raise TargetFailure(
                "malformed",
                f"Invalid node type {ntype!r} for node {nid!r}; expected one of {sorted(VALID_NODE_TYPES)}",
                operation=op,
            )
        label = _sanitize_label(item.get("label") or nid, fallback=nid, flags=flags, node_or_edge_id=nid)
        seq_raw = item.get("seq")
        seq = int(seq_raw) if isinstance(seq_raw, int) and not isinstance(seq_raw, bool) and seq_raw >= 0 else idx

        # Resolve and fail closed on any missing receipt reference on a node.
        raw_rec_ref = item.get("receipt_ref") or item.get("receipt_id")
        resolved_rec_id: str | None = None
        if raw_rec_ref is not None:
            ref_str = str(raw_rec_ref).strip()
            if not ref_str:
                raise TargetFailure("integrity", f"Node {nid!r} declares empty receipt reference", operation=op, format="receipt")
            if ref_str in receipts_by_id:
                resolved_rec_id = ref_str
            elif ref_str in receipt_aliases:
                resolved_rec_id = receipt_aliases[ref_str]
            elif base_dir is not None and ref_str.endswith(".json"):
                # Fail closed if a referenced receipt file is missing or escapes base_dir.
                resolved_p = _resolve_receipt_path(base_dir, ref_str, operation=op)
                rec_obj = bounded_read_json(resolved_p, b.max_bytes, operation=op)
                norm = _verify_and_normalize_receipt(rec_obj, expected_ref=ref_str, operation=op)
                _require_verified_receipt(norm, require_receipts=require_receipts, operation=op)
                receipts_by_id[norm["receipt_id"]] = norm
                receipt_aliases[ref_str] = norm["receipt_id"]
                resolved_rec_id = norm["receipt_id"]
            else:
                raise TargetFailure(
                    "integrity",
                    f"Node {nid!r} references missing receipt {ref_str!r} (fail closed)",
                    operation=op,
                    format="receipt",
                    integrity_check="node_receipt_present",
                )
        elif require_receipts and ntype == "step":
            raise TargetFailure(
                "integrity",
                f"Step node {nid!r} is missing a required receipt_id/receipt_ref (fail closed)",
                operation=op,
                format="receipt",
                integrity_check="step_receipt_required",
            )

        duration_ms = _require_optional_nonneg_float(item.get("duration_ms"), field_name=f"nodes[{idx}].duration_ms", operation=op)
        node_out: dict[str, Any] = {
            "id": nid,
            "type": ntype,
            "label": label,
            "seq": seq,
            "receipt_id": resolved_rec_id,
            "duration_ms": duration_ms,
        }
        if ntype == "step":
            step_key = _sanitize_label(item.get("step_key") or label, fallback=nid, flags=flags, node_or_edge_id=f"{nid}:step_key")
            inputs_hash = _compute_inputs_hash(item)
            if inputs_hash is None:
                node_out["step_key"] = step_key
                node_out["inputs_hash"] = None
                node_out["inputs_state"] = "unknown"
                node_out["work_key"] = None
            else:
                work_key = sha256_hex(canonical_json({"step": step_key, "inputs_hash": inputs_hash}))
                node_out["step_key"] = step_key
                node_out["inputs_hash"] = inputs_hash
                node_out["inputs_state"] = "known"
                node_out["work_key"] = work_key
        elif ntype == "approval":
            status = str(item.get("status") or "pending").strip().lower()
            if status not in VALID_APPROVAL_STATUSES:
                raise TargetFailure(
                    "malformed",
                    f"Invalid approval status {status!r} for node {nid!r}; expected one of {sorted(VALID_APPROVAL_STATUSES)}",
                    operation=op,
                )
            node_out["status"] = status
            approvals_summary[status] += 1
        elif ntype == "agent":
            role = _sanitize_label(item.get("role") or "worker", fallback="worker", flags=flags, node_or_edge_id=f"{nid}:role")
            node_out["role"] = role

        node_counts[ntype] += 1
        node_map[nid] = node_out
        nodes.append(node_out)

    edges: list[dict[str, Any]] = []
    seen_edge_ids: set[str] = set()
    edge_counts = {"delegation": 0, "command": 0, "approval-wait": 0}
    for idx, item in enumerate(raw_edges):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"Edge at index {idx} must be an object", operation=op)
        eid = _require_id(str(item.get("id") or f"edge-{idx + 1:04d}"), field_name=f"edges[{idx}].id", operation=op)
        if eid in seen_edge_ids:
            raise TargetFailure("conflict", f"Duplicate edge ID {eid!r}", operation=op)
        seen_edge_ids.add(eid)
        src = _require_id(item.get("source"), field_name=f"edges[{idx}].source", operation=op)
        dst = _require_id(item.get("target"), field_name=f"edges[{idx}].target", operation=op)
        if src not in node_map:
            raise TargetFailure("malformed", f"Edge {eid!r} source node {src!r} does not exist", operation=op)
        if dst not in node_map:
            raise TargetFailure("malformed", f"Edge {eid!r} target node {dst!r} does not exist", operation=op)
        etype = str(item.get("type") or "").strip().lower()
        if etype not in VALID_EDGE_TYPES:
            raise TargetFailure(
                "malformed",
                f"Invalid edge type {etype!r} for edge {eid!r}; expected one of {sorted(VALID_EDGE_TYPES)}",
                operation=op,
            )
        elabel = _sanitize_label(item.get("label") or etype, fallback=etype, flags=flags, node_or_edge_id=eid)
        edge_counts[etype] += 1
        edges.append({"id": eid, "source": src, "target": dst, "type": etype, "label": elabel})

    # 3. Enforce DAG acyclicity (fail closed on self-loops or multi-node cycles).
    topo_order = _find_cycle_and_topo(list(node_map.keys()), edges)

    # 4. Repeated-work detection (same step_key + known canonical inputs_hash only).
    work_groups_raw: dict[str, list[dict[str, Any]]] = {}
    unknown_inputs_node_ids: list[str] = []
    for nid in topo_order:
        n = node_map[nid]
        if n["type"] == "step":
            if n["work_key"] is None:
                unknown_inputs_node_ids.append(nid)
            else:
                work_groups_raw.setdefault(n["work_key"], []).append(n)

    repeated_groups: list[dict[str, Any]] = []
    total_duplicate_steps = 0
    total_wasted_ms = 0.0
    for wk in sorted(work_groups_raw):
        members = work_groups_raw[wk]
        if len(members) < 2:
            continue
        dup_count = len(members) - 1
        total_duplicate_steps += dup_count
        extra_durations = [m["duration_ms"] for m in members[1:] if m["duration_ms"] is not None]
        wasted_ms = round(sum(extra_durations), 3) if extra_durations else None
        if wasted_ms is not None:
            total_wasted_ms += wasted_ms
        repeated_groups.append({
            "work_key": wk,
            "step_label": members[0]["step_key"],
            "inputs_hash": members[0]["inputs_hash"],
            "occurrence_count": len(members),
            "duplicate_count": dup_count,
            "node_ids": [m["id"] for m in members],
            "wasted_duration_ms": wasted_ms,
            "recommendation": "reuse_cached_artifact_by_work_key",
        })

    repeated_work = {
        "detected": bool(repeated_groups),
        "group_count": len(repeated_groups),
        "duplicate_step_count": total_duplicate_steps,
        "wasted_duration_ms": round(total_wasted_ms, 3),
        "unknown_inputs_step_count": len(unknown_inputs_node_ids),
        "unknown_inputs_node_ids": unknown_inputs_node_ids,
        "groups": repeated_groups,
    }

    # 5. Deterministic replay/scrub frames for dashboard consumption (data-only).
    repeated_node_ids = {nid for grp in repeated_groups for nid in grp["node_ids"][1:]}
    outgoing: dict[str, list[dict[str, Any]]] = {nid: [] for nid in topo_order}
    for edge in sorted(edges, key=lambda e: (e["source"], e["target"], e["id"])):
        outgoing[edge["source"]].append(edge)

    active_nodes: list[str] = []
    active_edges: list[str] = []
    frames: list[dict[str, Any]] = []
    markers: dict[str, list[int]] = {
        "delegation": [],
        "command": [],
        "approval-wait": [],
        "repeated_work": [],
    }
    cum_repeated = 0
    pending_approvals: list[str] = []

    def _push_frame(cursor_node_id: str, event_kind: str, label: str, extra: dict[str, Any] | None = None) -> None:
        idx = len(frames)
        frame_core = {
            "frame_index": idx,
            "cursor_node_id": cursor_node_id,
            "event_kind": event_kind,
            "label": label,
            "active_nodes": list(active_nodes),
            "active_edges": list(active_edges),
            "cumulative_repeated_work": cum_repeated,
            "pending_approvals": list(pending_approvals),
            **(extra or {}),
        }
        frame_core["state_digest"] = sha256_hex(canonical_json(frame_core))
        frames.append(frame_core)

    for nid in topo_order:
        node = node_map[nid]
        active_nodes.append(nid)
        if node["type"] == "approval" and node["status"] == "pending":
            pending_approvals.append(nid)
        if nid in repeated_node_ids:
            cum_repeated += 1
            markers["repeated_work"].append(len(frames))
            _push_frame(
                nid,
                "repeated_work_hit",
                f"repeated step: {node['label']}",
                {"work_key": node["work_key"], "node_type": node["type"]},
            )
        else:
            ev_kind = "approval_wait" if node["type"] == "approval" else "node_enter"
            _push_frame(nid, ev_kind, node["label"], {"node_type": node["type"]})
        for edge in outgoing[nid]:
            active_edges.append(edge["id"])
            frame_idx = len(frames)
            markers[edge["type"]].append(frame_idx)
            _push_frame(
                edge["target"],
                "edge_traverse",
                f"{edge['type']}: {edge['label']}",
                {"edge_id": edge["id"], "edge_type": edge["type"], "source": edge["source"], "target": edge["target"]},
            )

    graph_payload = {
        "schema": PATCHBAY_GRAPH_SCHEMA,
        "acyclic": True,
        "nodes": nodes,
        "edges": edges,
        "node_counts": node_counts,
        "edge_counts": edge_counts,
        "topological_order": topo_order,
    }
    receipt_refs_summary = [
        {
            "receipt_id": r["receipt_id"],
            "schema": r["schema"],
            "checksum_verified": r["checksum_verified"],
            "digest": r["digest"],
        }
        for r in sorted(receipts_by_id.values(), key=lambda x: x["receipt_id"])
    ]
    unverified_receipt_count = sum(1 for r in receipt_refs_summary if not r["checksum_verified"])
    has_uncertainty = unverified_receipt_count > 0 or bool(unknown_inputs_node_ids)
    patchbay_coverage = (
        CoverageDeclaration(scope="patchbay", status="partial", omitted_count=unverified_receipt_count + len(unknown_inputs_node_ids))
        if has_uncertainty
        else CoverageDeclaration.complete("patchbay")
    )
    replay_export = {
        "schema": PATCHBAY_REPLAY_SCHEMA,
        "data_only": True,
        "executable": False,
        "session_id": session_id,
        "label": session_label,
        "graph": graph_payload,
        "repeated_work": repeated_work,
        "approvals_summary": approvals_summary,
        "receipts": receipt_refs_summary,
        "unverified_receipt_count": unverified_receipt_count,
        "absence_claimable": patchbay_coverage.absence_claimable,
        "frames": frames,
        "scrub_index": {
            "total_frames": len(frames),
            "frame_digests": [f["state_digest"] for f in frames],
            "markers": markers,
        },
        "flagged_inert_patterns": flags,
    }

    facet_data = {
        "session_id": session_id,
        "label": session_label,
        "data_only": True,
        "executable": False,
        "receipt_count": len(receipt_refs_summary),
        "unverified_receipt_count": unverified_receipt_count,
        "receipts": receipt_refs_summary,
        "graph": graph_payload,
        "repeated_work": repeated_work,
        "approvals_summary": approvals_summary,
        "replay_frame_count": len(frames),
        "absence_claimable": patchbay_coverage.absence_claimable,
        "flagged_inert_patterns": flags,
    }
    facets = {
        "patchbay_session_graph": make_facet(
            "patchbay_session_graph",
            facet_data,
            coverage=patchbay_coverage,
            item_count=len(nodes),
        ),
        "patchbay_replay_export": make_facet(
            "patchbay_replay_export",
            replay_export,
            coverage=patchbay_coverage,
            item_count=len(frames),
        ),
    }
    digest_input = canonical_json({"graph": graph_payload, "receipts": receipt_refs_summary, "repeated_work": repeated_work})
    return make_envelope(
        target_path=source_label,
        detected_kind="patchbay_session_graph",
        facets=facets,
        signatures=[
            make_signature(
                "patchbay_session_graph",
                "repeated_work_detected" if repeated_work["detected"] else "clean_dag",
                {
                    "nodes": len(nodes),
                    "edges": len(edges),
                    "repeated_groups": repeated_work["group_count"],
                    "frames": len(frames),
                },
            )
        ],
        limitations=[
            "Input receipts and run records are parsed strictly as inert JSON data and never executed.",
            "Receipt checksum_verified is true only when a canonical payload sha256 or matching compb core body is verified.",
        ],
        source_mode="offline_capture",
        sha256=sha256_hex(digest_input),
    )


def build_patchbay_replay_export(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<patchbay_session>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Return the standalone dashboard replay/scrub JSON export."""
    env = build_patchbay_session_graph(spec, base_dir=base_dir, source_label=source_label, budgets=budgets)
    return env["facets"]["patchbay_replay_export"]["data"]


def run_patchbay_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load a Patchbay manifest JSON, build the validated graph/replay, pack a sealed bundle, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = bounded_read_json(mp, b.max_bytes, operation="run_patchbay_manifest")
    env = build_patchbay_session_graph(spec, base_dir=mp.parent, source_label=str(mp), budgets=b)
    graph_data = env["facets"]["patchbay_session_graph"]["data"]
    replay_export = env["facets"]["patchbay_replay_export"]["data"]
    bundle = pack_gov_bundle([env], case_id=graph_data["session_id"], notes="Patchbay session graph & replay export")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": PATCHBAY_REPORT_SCHEMA,
        "case_id": graph_data["session_id"],
        "session_id": graph_data["session_id"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "receipt_count": graph_data["receipt_count"],
        "unverified_receipt_count": graph_data["unverified_receipt_count"],
        "absence_claimable": graph_data["absence_claimable"],
        "node_counts": graph_data["graph"]["node_counts"],
        "edge_counts": graph_data["graph"]["edge_counts"],
        "repeated_work": graph_data["repeated_work"],
        "approvals_summary": graph_data["approvals_summary"],
        "replay_frame_count": graph_data["replay_frame_count"],
        "flagged_inert_patterns": graph_data["flagged_inert_patterns"],
        "data_only": True,
        "executable": False,
        "replay_export": replay_export,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def export_patchbay_replay_file(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load a Patchbay manifest JSON and return its standalone dashboard replay/scrub export."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = bounded_read_json(mp, b.max_bytes, operation="export_patchbay_replay_file")
    return build_patchbay_replay_export(spec, base_dir=mp.parent, source_label=str(mp), budgets=b)


def patchbay_replay_digest(replay_export: dict[str, Any]) -> str:
    """Return deterministic SHA-256 digest of a replay/scrub export."""
    return sha256_hex(canonical_json(replay_export))


__all__ = [
    "PATCHBAY_GRAPH_SCHEMA",
    "PATCHBAY_REPLAY_SCHEMA",
    "PATCHBAY_REPORT_SCHEMA",
    "VALID_EDGE_TYPES",
    "VALID_NODE_TYPES",
    "build_patchbay_replay_export",
    "build_patchbay_session_graph",
    "export_patchbay_replay_file",
    "patchbay_replay_digest",
    "run_patchbay_manifest",
]
