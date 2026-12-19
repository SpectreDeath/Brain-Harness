"""Pure-stdlib read-only Antigravity conversations store (.db SQLite WAL + .pb) reflection miner."""

from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import unquote

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure, sanitize_path, utc_now_iso
from .mind_bundle import export_knowledge_graph_triples, pack_mind_bundle

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([a-zA-Z0-9+.-]+://[^:/@\s]+:)([^@\s]+)(@)"), r"\1[redacted]\3"),
    (re.compile(r"((?:api[_-]?key|token|secret|password|sig|sas)=)([^&\s'\"]+)", re.IGNORECASE), r"\1[redacted]"),
    (re.compile(r"(?:ghp_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{16,}|AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{12,}|AKIA[0-9A-Z]{16})"), "[redacted_token]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[redacted_private_key]"),
)

_CMD_EXIT_RX = re.compile(rb"Command exited with code (\d+)")
_SLASH_CMD_RX = re.compile(r"^(/[A-Za-z0-9_-]{2,40})")

STEP_TYPE_NAMES: dict[int, str] = {
    5: "write_replace_legacy",
    7: "grep_search_legacy",
    8: "view_file_legacy",
    9: "list_dir_legacy",
    14: "user_input",
    15: "planner_response",
    17: "checkpoint_view",
    21: "run_command_legacy",
    23: "task_boundary",
    31: "read_url_content",
    33: "search_web",
    85: "browser_subagent",
    90: "command_status_legacy",
    98: "notify_user",
    99: "code_item",
    101: "task_notification",
    132: "unified_tool_call",
    138: "ask_question",
}

STATUS_NAMES: dict[int, str] = {
    1: "unspecified",
    2: "running",
    3: "completed",
    4: "error_rejected",
    5: "historical_done",
    6: "cancelled",
    7: "error",
    9: "paused",
}

LEGACY_TOOLS = frozenset({
    "view_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "list_dir",
    "grep_search",
    "command_status",
})

MODERN_TOOLS = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "manage_task",
    "update_focus",
    "update_steps",
    "schedule",
})


def scrub_secrets(text: str) -> str:
    """Redact credentials, API keys, bearer tokens, and private keys from extracted strings."""
    out = text
    for rx, repl in _SECRET_PATTERNS:
        out = rx.sub(repl, out)
    return out


def _read_varint(buf: bytes, pos: int) -> tuple[int, int] | None:
    val = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 63:
            return None
    return None


def _parse_pb_fields(buf: bytes) -> dict[int, list[tuple[str, Any]]] | None:
    """Parse one level of protobuf wire-format fields without assuming a compiled .proto schema."""
    if not buf:
        return {}
    pos = 0
    fields: dict[int, list[tuple[str, Any]]] = {}
    end = len(buf)
    while pos < end:
        tag_res = _read_varint(buf, pos)
        if tag_res is None:
            return None
        tag, pos = tag_res
        if tag == 0:
            return None
        fnum = tag >> 3
        wtype = tag & 0x07
        if fnum == 0 or fnum > 536_870_911:
            return None
        if wtype == 0:
            vres = _read_varint(buf, pos)
            if vres is None:
                return None
            val, pos = vres
            fields.setdefault(fnum, []).append(("varint", val))
        elif wtype == 1:
            if pos + 8 > end:
                return None
            fields.setdefault(fnum, []).append(("i64", int.from_bytes(buf[pos : pos + 8], "little")))
            pos += 8
        elif wtype == 2:
            lres = _read_varint(buf, pos)
            if lres is None:
                return None
            ln, pos = lres
            if ln < 0 or pos + ln > end:
                return None
            fields.setdefault(fnum, []).append(("bytes", buf[pos : pos + ln]))
            pos += ln
        elif wtype == 5:
            if pos + 4 > end:
                return None
            fields.setdefault(fnum, []).append(("i32", int.from_bytes(buf[pos : pos + 4], "little")))
            pos += 4
        else:
            return None
    return fields


def _decode_utf8(raw: Any, *, max_len: int = 240) -> str:
    if isinstance(raw, bytes):
        txt = raw.decode("utf-8", errors="replace")
    elif isinstance(raw, str):
        txt = raw
    else:
        return ""
    return scrub_secrets(txt.strip())[:max_len]


def _shannon_entropy_bytes(sample: bytes) -> float:
    if not sample:
        return 0.0
    counts = [0] * 256
    for byte in sample:
        counts[byte] += 1
    n = len(sample)
    ent = 0.0
    for c in counts:
        if c > 0:
            p = c / n
            ent -= p * math.log2(p)
    return round(ent, 4)


def _epoch_to_iso(ts_seconds: float | int) -> str:
    try:
        dt = datetime.fromtimestamp(float(ts_seconds), tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, OverflowError, ValueError):
        return utc_now_iso()


def _workspace_label(uri: str) -> str:
    if not uri:
        return "unknown"
    decoded = unquote(uri).replace("\\", "/").rstrip("/")
    parts = [p for p in decoded.split("/") if p]
    return parts[-1] if parts else decoded


def _classify_error_motif(msg: str, *, is_nonzero_cmd: bool = False) -> str:
    low = msg.lower()
    if is_nonzero_cmd and not msg:
        return "command_exit_nonzero"
    if "context canceled by manage_task" in low:
        return "context_canceled_by_manage_task"
    if "target content not found" in low or "no edits were applied" in low or "target string not found" in low:
        return "edit_target_not_found"
    if "rg : the term 'rg' is not recognized" in low or "'rg' is not recognized" in low:
        return "powershell_missing_rg"
    if "invalid_args" in low or "invalid tool call" in low:
        return "invalid_tool_call_args"
    if "does not exist" in low or "cannot find path" in low or "no such file" in low or "not found" in low:
        return "file_or_dir_not_found"
    if "regex parse error" in low:
        return "regex_parse_error"
    if "charmap" in low or "unicodeencodeerror" in low or "unicodedecodeerror" in low:
        return "windows_encoding_error"
    if "timeout" in low or "timed out" in low:
        return "timeout_error"
    if "permission" in low or "access denied" in low or "sandbox" in low:
        return "permission_or_boundary_denied"
    if "syntaxerror" in low or "jsondecodeerror" in low or "parameterbindingexception" in low:
        return "syntax_or_shell_parse_error"
    if "pytest" in low or "assertionerror" in low or "failed" in low:
        return "test_or_verification_failure"
    if is_nonzero_cmd:
        return "command_exit_nonzero"
    return "other_runtime_error"


def _size_bucket(size_bytes: int) -> str:
    if size_bytes < 1_000_000:
        return "small_lt_1mb"
    if size_bytes < 10_000_000:
        return "medium_1_to_10mb"
    if size_bytes < 50_000_000:
        return "large_10_to_50mb"
    return "xlarge_gt_50mb"


def _step_bucket(step_count: int) -> str:
    if step_count == 0:
        return "zero_opaque"
    if step_count < 50:
        return "short_lt_50"
    if step_count < 300:
        return "medium_50_to_299"
    if step_count < 1000:
        return "long_300_to_999"
    return "epic_ge_1000"


def _extract_db_conversation(db_path: Path) -> dict[str, Any]:
    """Read-only inspection of one Antigravity SQLite conversation database."""
    wal_path = db_path.with_name(db_path.name + "-wal")
    has_active_wal = wal_path.exists() and wal_path.stat().st_size > 0
    uri = f"file:{db_path.as_posix()}?mode=ro" if has_active_wal else f"file:{db_path.as_posix()}?immutable=1"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    except sqlite3.Error:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?immutable=1", uri=True, timeout=2.0)

    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        traj_id = db_path.stem
        cascade_id = db_path.stem
        traj_type = 0
        if "trajectory_meta" in tables:
            row = conn.execute("SELECT trajectory_id, cascade_id, trajectory_type FROM trajectory_meta LIMIT 1").fetchone()
            if row:
                traj_id = str(row[0] or traj_id)
                cascade_id = str(row[1] or cascade_id)
                traj_type = int(row[2] or 0)

        workspace_uri = ""
        workspace_name = "unknown"
        git_repo = "unknown"
        created_ts: int | None = None
        if "trajectory_metadata_blob" in tables:
            for _, blob in conn.execute("SELECT id, data FROM trajectory_metadata_blob LIMIT 2"):
                if not isinstance(blob, (bytes, bytearray)):
                    continue
                parsed = _parse_pb_fields(bytes(blob))
                if not parsed:
                    continue
                if 1 in parsed:
                    for _, sub_raw in parsed[1]:
                        sub = _parse_pb_fields(sub_raw) if isinstance(sub_raw, bytes) else None
                        if not sub:
                            continue
                        if 1 in sub and not workspace_uri:
                            workspace_uri = _decode_utf8(sub[1][0][1], max_len=240)
                            workspace_name = _workspace_label(workspace_uri)
                        if 3 in sub and git_repo == "unknown":
                            g_raw = sub[3][0][1]
                            gsub = _parse_pb_fields(g_raw) if isinstance(g_raw, bytes) else None
                            if gsub and 1 in gsub:
                                git_repo = _decode_utf8(gsub[1][0][1], max_len=120) or "unknown"
                if 2 in parsed:
                    tsub_raw = parsed[2][0][1]
                    tsub = _parse_pb_fields(tsub_raw) if isinstance(tsub_raw, bytes) else None
                    if tsub and 1 in tsub and isinstance(tsub[1][0][1], int):
                        created_ts = int(tsub[1][0][1])

        step_count = 0
        error_count = 0
        cancelled_count = 0
        nonzero_cmd_count = 0
        step_type_counts: Counter[int] = Counter()
        status_counts: Counter[int] = Counter()
        tool_counts: Counter[str] = Counter()
        slash_cmds: Counter[str] = Counter()
        model_ids: Counter[int] = Counter()
        step_events: list[dict[str, Any]] = []
        error_events: list[dict[str, Any]] = []

        if "steps" in tables:
            cur = conn.execute(
                "SELECT idx, step_type, status, metadata, error_details, step_payload FROM steps ORDER BY idx"
            )
            for idx, st, status, meta, err, payload in cur:
                step_count += 1
                st_i = int(st or 0)
                stat_i = int(status or 0)
                step_type_counts[st_i] += 1
                status_counts[stat_i] += 1
                if stat_i == 6:
                    cancelled_count += 1

                tool_name = ""
                if isinstance(meta, (bytes, bytearray)):
                    mf = _parse_pb_fields(bytes(meta))
                    if mf:
                        if 4 in mf:
                            for _, mb in mf[4]:
                                tf = _parse_pb_fields(mb) if isinstance(mb, bytes) else None
                                if tf and 2 in tf:
                                    tname = _decode_utf8(tf[2][0][1], max_len=80)
                                    if tname:
                                        tool_name = tname
                                        tool_counts[tname] += 1
                        if 9 in mf:
                            for _, mb in mf[9]:
                                gf = _parse_pb_fields(mb) if isinstance(mb, bytes) else None
                                if gf and 1 in gf and isinstance(gf[1][0][1], int):
                                    model_ids[int(gf[1][0][1])] += 1

                nonzero_exit = False
                cmd_excerpt = ""
                if isinstance(payload, (bytes, bytearray)):
                    pbytes = bytes(payload)
                    m_exit = _CMD_EXIT_RX.search(pbytes)
                    if m_exit and m_exit.group(1) != b"0":
                        nonzero_exit = True
                        nonzero_cmd_count += 1
                        pos_hit = max(0, m_exit.start() - 20)
                        cmd_excerpt = _decode_utf8(pbytes[pos_hit : pos_hit + 200], max_len=160)
                    if st_i == 14:
                        pf = _parse_pb_fields(pbytes)
                        if pf and 19 in pf:
                            uf = _parse_pb_fields(pf[19][0][1]) if isinstance(pf[19][0][1], bytes) else None
                            if uf and 2 in uf:
                                utxt = _decode_utf8(uf[2][0][1], max_len=120)
                                sm = _SLASH_CMD_RX.match(utxt)
                                if sm:
                                    slash_cmds[sm.group(1)] += 1

                err_msg = ""
                if isinstance(err, (bytes, bytearray)) and err:
                    ef = _parse_pb_fields(bytes(err))
                    if ef and 2 in ef:
                        err_msg = _decode_utf8(ef[2][0][1], max_len=200)
                    elif ef and 3 in ef:
                        err_msg = _decode_utf8(ef[3][0][1], max_len=200)
                    else:
                        err_msg = _decode_utf8(bytes(err), max_len=120)
                elif isinstance(err, str) and err.strip():
                    err_msg = scrub_secrets(err.strip())[:200]

                is_err = bool(err_msg) or stat_i in (4, 7) or nonzero_exit
                if is_err:
                    error_count += 1
                    motif = _classify_error_motif(err_msg or cmd_excerpt, is_nonzero_cmd=nonzero_exit)
                    error_events.append({
                        "idx": int(idx),
                        "step_type": st_i,
                        "status": stat_i,
                        "tool": tool_name or STEP_TYPE_NAMES.get(st_i, f"step_{st_i}"),
                        "motif": motif,
                        "excerpt": (err_msg or cmd_excerpt).splitlines()[0][:160] if (err_msg or cmd_excerpt) else motif,
                        "recovered": False,
                        "recovery_tool": "",
                    })

                if tool_name or is_err:
                    step_events.append({
                        "idx": int(idx),
                        "action": tool_name or STEP_TYPE_NAMES.get(st_i, f"step_{st_i}"),
                        "status": "error" if is_err else ("cancelled" if stat_i == 6 else "ok"),
                    })

        # Track error -> recovery transitions within a 6-step lookahead window
        for ev in error_events:
            e_idx = ev["idx"]
            for se in step_events:
                if e_idx < se["idx"] <= e_idx + 6 and se["status"] == "ok":
                    ev["recovered"] = True
                    ev["recovery_tool"] = se["action"]
                    break

        gen_rows = conn.execute("SELECT COUNT(*) FROM gen_metadata").fetchone()[0] if "gen_metadata" in tables else 0
        exec_rows = conn.execute("SELECT COUNT(*) FROM executor_metadata").fetchone()[0] if "executor_metadata" in tables else 0
        parent_rows = conn.execute("SELECT COUNT(*) FROM parent_references").fetchone()[0] if "parent_references" in tables else 0

        mtime = db_path.stat().st_mtime
        created_iso = _epoch_to_iso(created_ts if created_ts else mtime)
        dominant_tool = tool_counts.most_common(1)[0][0] if tool_counts else "none"
        has_legacy_tools = any(t in LEGACY_TOOLS for t in tool_counts)
        has_modern_tools = any(t in MODERN_TOOLS for t in tool_counts)
        tool_era = (
            "hybrid_migration"
            if (has_legacy_tools and has_modern_tools)
            else ("modern_unified_132" if has_modern_tools else ("legacy_tools" if has_legacy_tools else "minimal"))
        )

        return {
            "conversation_id": db_path.stem,
            "trajectory_id": traj_id,
            "cascade_id": cascade_id,
            "trajectory_type": traj_type,
            "format": "sqlite_wal_db",
            "size_bytes": db_path.stat().st_size,
            "size_bucket": _size_bucket(db_path.stat().st_size),
            "created_utc": created_iso,
            "created_month": created_iso[:7],
            "mtime_utc": _epoch_to_iso(mtime),
            "workspace": workspace_name,
            "workspace_uri": workspace_uri or "unknown",
            "git_repo": git_repo,
            "step_count": step_count,
            "step_bucket": _step_bucket(step_count),
            "error_count": error_count,
            "cancelled_count": cancelled_count,
            "nonzero_cmd_count": nonzero_cmd_count,
            "has_errors": error_count > 0,
            "outcome_class": "clean_completed" if error_count == 0 else ("recovered_with_errors" if any(e["recovered"] for e in error_events) else "unrecovered_errors"),
            "dominant_tool": dominant_tool,
            "tool_era": tool_era,
            "entropy_class": "structured_sqlite_protobuf",
            "shannon_entropy_bits": 0.0,
            "step_type_counts": dict(step_type_counts),
            "status_counts": dict(status_counts),
            "tool_counts": dict(tool_counts),
            "slash_commands": dict(slash_cmds),
            "model_ids": dict(model_ids),
            "gen_metadata_rows": gen_rows,
            "executor_metadata_rows": exec_rows,
            "parent_reference_rows": parent_rows,
            "error_events": error_events,
            "step_events_sample": step_events[:24],
        }
    finally:
        conn.close()


def _inspect_pb_file(pb_path: Path) -> dict[str, Any]:
    """Read-only bounded classification of legacy .pb conversation blobs via 64KB Shannon entropy."""
    st = pb_path.stat()
    with pb_path.open("rb") as handle:
        head = handle.read(65536)
    entropy = _shannon_entropy_bytes(head)
    sha_prefix = hashlib.sha256(head).hexdigest()[:16]
    parsed = _parse_pb_fields(head) if entropy < 7.5 else None
    entropy_class = "high_entropy_encrypted_or_compressed_pb" if entropy >= 7.5 else ("valid_wire_protobuf" if parsed else "mixed_binary_pb")
    created_iso = _epoch_to_iso(st.st_mtime)
    return {
        "conversation_id": pb_path.stem,
        "trajectory_id": pb_path.stem,
        "cascade_id": pb_path.stem,
        "trajectory_type": 0,
        "format": "legacy_pb",
        "size_bytes": st.st_size,
        "size_bucket": _size_bucket(st.st_size),
        "created_utc": created_iso,
        "created_month": created_iso[:7],
        "mtime_utc": created_iso,
        "workspace": "legacy_pb_opaque",
        "workspace_uri": "opaque:legacy_pb",
        "git_repo": "opaque_pb",
        "step_count": 0,
        "step_bucket": "zero_opaque",
        "error_count": 0,
        "cancelled_count": 0,
        "nonzero_cmd_count": 0,
        "has_errors": False,
        "outcome_class": "opaque_legacy_archive",
        "dominant_tool": "opaque_pb",
        "tool_era": "legacy_pb_2026_05",
        "entropy_class": entropy_class,
        "shannon_entropy_bits": entropy,
        "sha256_prefix": sha_prefix,
        "step_type_counts": {},
        "status_counts": {},
        "tool_counts": {},
        "slash_commands": {},
        "model_ids": {},
        "gen_metadata_rows": 0,
        "executor_metadata_rows": 0,
        "parent_reference_rows": 0,
        "error_events": [],
        "step_events_sample": [],
    }


def _safe_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", raw.strip().lower()).strip("_") or "unknown"


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def _write_staged_artifacts(
    stage_dir: Path,
    *,
    convs: list[dict[str, Any]],
    ws_rows: list[dict[str, Any]],
    tool_rows: list[dict[str, Any]],
    err_rows: list[dict[str, Any]],
    kg_triples: list[dict[str, Any]],
    summary_stats: dict[str, Any],
    motif_counts: Counter[str],
    recovery_rate: float,
) -> dict[str, str]:
    """Write staged tabular CSVs, .dialog facts, MVO ontology, entropy & verification artifacts."""
    stage_dir.mkdir(parents=True, exist_ok=True)
    tables_dir = stage_dir / "tables"

    conv_csv_rows = [
        {
            "conversation_id": c["conversation_id"],
            "format": c["format"],
            "workspace_id": _safe_id(c["workspace"]),
            "git_repo": c["git_repo"],
            "created_month": c["created_month"],
            "tool_era": c["tool_era"],
            "step_count": c["step_count"],
            "step_bucket": c["step_bucket"],
            "error_count": c["error_count"],
            "nonzero_cmd_count": c["nonzero_cmd_count"],
            "has_errors": str(c["has_errors"]).lower(),
            "dominant_tool": c["dominant_tool"],
            "size_bucket": c["size_bucket"],
            "entropy_class": c["entropy_class"],
            "outcome_class": c["outcome_class"],
        }
        for c in convs
    ]
    _write_csv(
        tables_dir / "conversations.csv",
        [
            "conversation_id", "format", "workspace_id", "git_repo", "created_month",
            "tool_era", "step_count", "step_bucket", "error_count", "nonzero_cmd_count",
            "has_errors", "dominant_tool", "size_bucket", "entropy_class", "outcome_class",
        ],
        conv_csv_rows,
    )
    _write_csv(
        tables_dir / "workspaces.csv",
        ["workspace_id", "workspace", "git_repo", "conversation_count", "total_steps", "total_errors"],
        ws_rows,
    )
    _write_csv(
        tables_dir / "tools.csv",
        ["tool_id", "tool_name", "era", "call_count"],
        tool_rows,
    )
    _write_csv(
        tables_dir / "errors.csv",
        ["error_id", "conversation_id", "motif", "tool", "status", "recovered", "recovery_tool"],
        err_rows,
    )

    # .dialog knowledge facts (valid under both ont_core and ontology_spider CLI validate)
    dialog_lines = [
        "dialog urn:ontology:antigravity-conversations",
        "assert entity_root subclass_of thing",
        "assert conversation_store subclass_of entity_root",
        "assert format_era subclass_of entity_root",
        "assert workspace subclass_of entity_root",
        "assert git_repository subclass_of entity_root",
        "assert tool_name subclass_of entity_root",
        "assert error_motif subclass_of entity_root",
        "assert entropy_class subclass_of entity_root",
        "assert conversation_session subclass_of entity_root",
        "assert contains_era domain conversation_store",
        "assert contains_era range format_era",
        "assert has_entropy_classification domain format_era",
        "assert has_entropy_classification range entropy_class",
        "assert tracks_workspace domain conversation_store",
        "assert tracks_workspace range workspace",
        "assert backed_by_repo domain workspace",
        "assert backed_by_repo range git_repository",
        "assert invokes_tool domain format_era",
        "assert invokes_tool range tool_name",
        "assert superseded_by domain tool_name",
        "assert superseded_by range tool_name",
        "assert observed_error_motif domain conversation_store",
        "assert observed_error_motif range error_motif",
        "assert mitigated_by domain error_motif",
        "assert mitigated_by range tool_name",
        "assert in_workspace domain conversation_session",
        "assert in_workspace range workspace",
        "assert dominant_tool domain conversation_session",
        "assert dominant_tool range tool_name",
        "assert encountered_motif domain conversation_session",
        "assert encountered_motif range error_motif",
    ]

    def _dlg_atom(raw_node: str) -> str:
        return re.sub(r"[^A-Za-z0-9_]+", "_", raw_node.strip().lower()).strip("_") or "node"

    node_classes: dict[str, str] = {}
    prefix_to_cls = {
        "store:": "conversation_store",
        "era:": "format_era",
        "ws:": "workspace",
        "repo:": "git_repository",
        "tool:": "tool_name",
        "motif:": "error_motif",
        "conv:": "conversation_session",
    }
    allowed_preds = {
        "contains_era",
        "has_entropy_classification",
        "tracks_workspace",
        "backed_by_repo",
        "invokes_tool",
        "superseded_by",
        "observed_error_motif",
        "mitigated_by",
        "in_workspace",
        "dominant_tool",
        "encountered_motif",
    }
    fact_triples: list[tuple[str, str, str, str]] = []
    for t in kg_triples:
        pred = str(t.get("predicate") or "")
        if pred not in allowed_preds:
            continue
        s_raw, o_raw = str(t["subject"]), str(t["object"])
        s_atom = _dlg_atom(s_raw)
        o_atom = _dlg_atom(o_raw)
        for raw, atom in ((s_raw, s_atom), (o_raw, o_atom)):
            if atom not in node_classes:
                cls = next((c for pref, c in prefix_to_cls.items() if raw.startswith(pref)), "entropy_class")
                node_classes[atom] = cls
        prov = str(t.get("provenance") or "mind_core").replace('"', "'")
        fact_triples.append((s_atom, pred, o_atom, prov))

    for atom, cls in sorted(node_classes.items()):
        label_val = atom.replace("_", " ").replace('"', "'")
        dialog_lines.append(f'entity {atom} [label="{label_val}", node_type="{cls}"]')
        dialog_lines.append(f"assert {atom} instance_of {cls}")
    for s_atom, pred, o_atom, prov in fact_triples[:400]:
        dialog_lines.append(f'assert {s_atom} {pred} {o_atom} [source="{prov}"]')

    dialog_path = stage_dir / "conversation_facts.dialog"
    dialog_path.write_text("\n".join(dialog_lines) + "\n", encoding="utf-8")

    # Minimum Viable Ontology for harness-ontology-spider audit-ontology & check-answerable
    mvo_spec = {
        "schema": "ont_core.mvo_ontology/1",
        "name": "antigravity_conversations_reflection_mvo",
        "objects": ["Conversation", "Workspace", "ToolCall", "ErrorMotif", "RecoveryPattern"],
        "links": [
            {"from": "Conversation", "relation": "in_workspace", "to": "Workspace"},
            {"from": "Conversation", "relation": "invokes_tool", "to": "ToolCall"},
            {"from": "Conversation", "relation": "encountered_motif", "to": "ErrorMotif"},
            {"from": "ErrorMotif", "relation": "mitigated_by", "to": "RecoveryPattern"},
        ],
        "certified_metrics": [
            {
                "term": "conversation_count",
                "aliases": ["conversations", "session count", "total conversations"],
                "definition": "Total persisted conversation artifacts (.db SQLite WAL stores + .pb legacy archives).",
                "owner": "mind-artifact-miner",
                "source_of_truth": "conversations",
                "required_fields": ["conversations.conversation_id", "conversations.format"],
                "status": "certified",
            },
            {
                "term": "step_count",
                "aliases": ["total steps", "execution steps"],
                "definition": "Total trajectory steps extracted read-only from SQLite steps tables.",
                "owner": "mind-artifact-miner",
                "source_of_truth": "conversations",
                "required_fields": ["conversations.step_count"],
                "status": "certified",
            },
            {
                "term": "error_count",
                "aliases": ["error events", "failed steps", "errors"],
                "definition": "Count of steps carrying error_details, status=4/7, or non-zero command exit codes.",
                "owner": "self-evolution-reflector",
                "source_of_truth": "errors",
                "required_fields": ["errors.error_id", "errors.motif", "errors.recovered"],
                "status": "certified",
            },
            {
                "term": "recovery_rate",
                "aliases": ["error recovery rate", "mitigation rate"],
                "definition": "Fraction of error events followed within 6 trajectory steps by a completed tool step.",
                "owner": "repo-distiller-okf",
                "source_of_truth": "errors",
                "required_fields": ["errors.recovered", "errors.recovery_tool"],
                "status": "certified",
            },
        ],
    }
    mvo_path = stage_dir / "conversation_mvo.json"
    mvo_path.write_text(json.dumps(mvo_spec, indent=2) + "\n", encoding="utf-8")

    observed_schema = {
        "conversations": ["conversation_id", "format", "workspace_id", "git_repo", "created_month", "tool_era", "step_count", "step_bucket", "error_count", "nonzero_cmd_count", "has_errors", "dominant_tool", "size_bucket", "entropy_class", "outcome_class"],
        "workspaces": ["workspace_id", "workspace", "git_repo", "conversation_count", "total_steps", "total_errors"],
        "tools": ["tool_id", "tool_name", "era", "call_count"],
        "errors": ["error_id", "conversation_id", "motif", "tool", "status", "recovered", "recovery_tool"],
    }
    schema_path = stage_dir / "observed_schema.json"
    schema_path.write_text(json.dumps(observed_schema, indent=2) + "\n", encoding="utf-8")

    entropy_records = {
        "target_attribute": "has_errors",
        "records": [
            {
                "format": c["format"],
                "workspace": c["workspace"],
                "tool_era": c["tool_era"],
                "step_bucket": c["step_bucket"],
                "size_bucket": c["size_bucket"],
                "dominant_tool": c["dominant_tool"],
                "created_month": c["created_month"],
                "has_errors": str(c["has_errors"]).lower(),
            }
            for c in convs
        ],
    }
    entropy_path = stage_dir / "entropy_records.json"
    entropy_path.write_text(json.dumps(entropy_records, indent=2) + "\n", encoding="utf-8")

    top_motifs = motif_counts.most_common(5)
    options = [m for m, _ in top_motifs] or ["no_errors_observed"]
    logits = [math.log(cnt + 1.0) for _, cnt in top_motifs] or [1.0]

    verify_payload = {
        "question": "What are the observed conversation, step, error, and recovery counts across the store?",
        "evidence_state": "observed",
        "truncated": False,
        "rows": [
            {
                "db_count": summary_stats["db_count"],
                "pb_count": summary_stats["pb_count"],
                "total_steps": summary_stats["total_steps"],
                "total_error_events": summary_stats["total_error_events"],
                "recovery_rate_pct": round(recovery_rate * 100.0, 2),
            }
        ],
        "answer_text": (
            f"Observed {summary_stats['db_count']} SQLite DB conversations and {summary_stats['pb_count']} legacy .pb archives "
            f"with {summary_stats['total_steps']} steps, {summary_stats['total_error_events']} error events, "
            f"and {round(recovery_rate * 100.0, 2)}% error recovery rate."
        ),
    }
    verify_path = stage_dir / "verify_answer_payload.json"
    verify_path.write_text(json.dumps(verify_payload, indent=2) + "\n", encoding="utf-8")

    ont_manifest = {
        "case_id": "ONT-CONVERSATIONS-001",
        "notes": "Formal Ontology-Spider audit over staged Antigravity conversations corpus.",
        "fact_sources": ["conversation_facts.dialog"],
        "dialog_start": "store_antigravity_conversations",
        "dialog_target": f"motif_{_safe_id(options[0])}" if top_motifs else "store_antigravity_conversations",
        "max_depth": 6,
        "entropy_records": "entropy_records.json",
        "laya_decision": {
            "question_type": "top_error_motif_priority",
            "options": options,
            "logits": [round(x, 4) for x in logits],
            "temperature": 1.0,
        },
        "shacl_policies": [
            {"effect": "deny", "prefix": "opaque:"}
        ],
        "shacl_open_mode": True,
        "reference_time": utc_now_iso(),
        "as_of": utc_now_iso(),
    }
    ont_manifest_path = stage_dir / "ont_manifest.json"
    ont_manifest_path.write_text(json.dumps(ont_manifest, indent=2) + "\n", encoding="utf-8")

    kinetic_catalog = [
        {
            "action_id": "inspect_conversation_metrics",
            "target_object": "Conversation",
            "risk_tier": "read_only",
            "required_permissions": ["conversations:read"],
            "required_params": ["conversation_count", "error_count"],
        }
    ]
    cat_path = stage_dir / "kinetic_catalog.json"
    cat_path.write_text(json.dumps(kinetic_catalog, indent=2) + "\n", encoding="utf-8")

    return {
        "stage_dir": str(stage_dir),
        "conversations_csv": str(tables_dir / "conversations.csv"),
        "workspaces_csv": str(tables_dir / "workspaces.csv"),
        "tools_csv": str(tables_dir / "tools.csv"),
        "errors_csv": str(tables_dir / "errors.csv"),
        "dialog_file": str(dialog_path),
        "mvo_file": str(mvo_path),
        "observed_schema": str(schema_path),
        "entropy_records": str(entropy_path),
        "verify_answer_payload": str(verify_path),
        "ont_manifest": str(ont_manifest_path),
        "kinetic_catalog": str(cat_path),
    }


def mine_conversations_store(
    conversations_dir: str | Path,
    *,
    max_files: int = 2000,
    stage_dir: str | Path | None = None,
    case_id: str = "MIND-CONV-001",
) -> dict[str, Any]:
    """Read-only reflection miner across Antigravity SQLite (.db) & legacy (.pb) conversations."""
    root = Path(conversations_dir).resolve()
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Conversations directory not found: {sanitize_path(root)}", operation="mine_conversations_store", path=root)

    entries = sorted(p for p in root.iterdir() if p.is_file())
    omitted_files = max(0, len(entries) - max_files)
    entries = entries[:max_files]

    db_files = [p for p in entries if p.suffix.lower() == ".db"]
    pb_files = [p for p in entries if p.suffix.lower() == ".pb"]
    wal_shm_files = [p for p in entries if p.suffix.lower() in (".db-wal", ".db-shm")]
    other_files = [p for p in entries if p.suffix.lower() not in (".db", ".pb", ".db-wal", ".db-shm")]

    convs: list[dict[str, Any]] = []
    unreadable_dbs: list[dict[str, str]] = []
    total_bytes = sum(p.stat().st_size for p in entries)

    for db in db_files:
        try:
            convs.append(_extract_db_conversation(db))
        except Exception as exc:
            unreadable_dbs.append({"file": db.name, "error": scrub_secrets(str(exc))[:160]})

    for pb in pb_files:
        convs.append(_inspect_pb_file(pb))

    convs.sort(key=lambda c: (c["created_utc"], c["conversation_id"]))

    total_steps = sum(c["step_count"] for c in convs)
    total_nonzero_cmds = sum(c["nonzero_cmd_count"] for c in convs)
    total_cancelled = sum(c["cancelled_count"] for c in convs)
    total_gen_meta = sum(c["gen_metadata_rows"] for c in convs)
    total_exec_meta = sum(c["executor_metadata_rows"] for c in convs)

    ws_agg: dict[str, dict[str, Any]] = {}
    tool_totals: Counter[str] = Counter()
    era_counts: Counter[str] = Counter()
    month_counts: Counter[str] = Counter()
    slash_totals: Counter[str] = Counter()
    motif_counts: Counter[str] = Counter()
    recovery_pairs: Counter[tuple[str, str]] = Counter()
    all_error_rows: list[dict[str, Any]] = []
    recovered_errors = 0

    for c in convs:
        era_counts[c["tool_era"]] += 1
        month_counts[c["created_month"]] += 1
        for t, cnt in c["tool_counts"].items():
            tool_totals[t] += cnt
        for sc, cnt in c["slash_commands"].items():
            slash_totals[sc] += cnt

        ws_key = c["workspace"]
        wrec = ws_agg.setdefault(
            ws_key,
            {
                "workspace_id": _safe_id(ws_key),
                "workspace": ws_key,
                "git_repo": c["git_repo"],
                "conversation_count": 0,
                "total_steps": 0,
                "total_errors": 0,
            },
        )
        wrec["conversation_count"] += 1
        wrec["total_steps"] += c["step_count"]
        wrec["total_errors"] += c["error_count"]
        if wrec["git_repo"] == "unknown" and c["git_repo"] != "unknown":
            wrec["git_repo"] = c["git_repo"]

        for ev in c["error_events"]:
            motif_counts[ev["motif"]] += 1
            if ev["recovered"]:
                recovered_errors += 1
                recovery_pairs[(ev["motif"], ev["recovery_tool"])] += 1
            all_error_rows.append({
                "error_id": f"{c['conversation_id'][:8]}:{ev['idx']}",
                "conversation_id": c["conversation_id"],
                "motif": ev["motif"],
                "tool": ev["tool"],
                "status": ev["status"],
                "recovered": str(ev["recovered"]).lower(),
                "recovery_tool": ev["recovery_tool"],
                "excerpt": ev["excerpt"],
            })

    ws_rows = sorted(ws_agg.values(), key=lambda r: (-r["conversation_count"], r["workspace"]))
    tool_rows = [
        {
            "tool_id": _safe_id(name),
            "tool_name": name,
            "era": "legacy" if name in LEGACY_TOOLS else ("modern_132" if name in MODERN_TOOLS else "shared"),
            "call_count": cnt,
        }
        for name, cnt in tool_totals.most_common()
    ]
    recovery_rate = (recovered_errors / len(all_error_rows)) if all_error_rows else 1.0

    cov = CoverageDeclaration(
        scope="root",
        status="partial" if (omitted_files or unreadable_dbs) else "complete",
        truncated=bool(omitted_files),
        omitted_count=omitted_files,
    )
    inv_data = {
        "store_name": root.name,
        "total_files_scanned": len(entries),
        "db_count": len(db_files),
        "pb_count": len(pb_files),
        "wal_shm_count": len(wal_shm_files),
        "other_count": len(other_files),
        "unreadable_db_count": len(unreadable_dbs),
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / 1_048_576, 2),
        "total_steps": total_steps,
        "total_error_events": len(all_error_rows),
        "total_nonzero_cmd_exits": total_nonzero_cmds,
        "total_cancelled_steps": total_cancelled,
        "recovered_error_events": recovered_errors,
        "recovery_rate": round(recovery_rate, 4),
        "gen_metadata_rows": total_gen_meta,
        "executor_metadata_rows": total_exec_meta,
        "earliest_utc": convs[0]["created_utc"] if convs else utc_now_iso(),
        "latest_utc": convs[-1]["created_utc"] if convs else utc_now_iso(),
        "workspace_count": len(ws_rows),
        "top_workspaces": ws_rows[:12],
        "month_distribution": dict(sorted(month_counts.items())),
        "pb_entropy_summary": {
            "count": len(pb_files),
            "high_entropy_count": sum(1 for c in convs if c["format"] == "legacy_pb" and c["shannon_entropy_bits"] >= 7.5),
            "mean_entropy_bits": round(
                sum(c["shannon_entropy_bits"] for c in convs if c["format"] == "legacy_pb") / max(1, len(pb_files)), 4
            ),
        },
    }
    evo_data = {
        "tool_era_distribution": dict(era_counts),
        "top_tools": tool_rows[:25],
        "top_slash_commands": [{"command": k, "count": v} for k, v in slash_totals.most_common(20)],
    }
    err_data = {
        "unique_motifs": len(motif_counts),
        "top_motifs": [{"motif": m, "count": cnt} for m, cnt in motif_counts.most_common(20)],
        "top_recoveries": [
            {"motif": m, "recovery_tool": rt, "count": cnt}
            for (m, rt), cnt in recovery_pairs.most_common(15)
        ],
    }

    envelopes = [
        make_envelope(
            target_path=sanitize_path(root),
            detected_kind="conversations_inventory",
            facets={"conversations_inventory": make_facet("conversations_inventory", inv_data, coverage=cov, item_count=len(convs))},
            signatures=[make_signature("conversations_miner", "inventory", {"dbs": len(db_files), "pbs": len(pb_files), "steps": total_steps})],
            source_mode="static_analysis",
            sha256=sha256_hex(json.dumps(inv_data, sort_keys=True)),
        ),
        make_envelope(
            target_path=sanitize_path(root),
            detected_kind="conversations_tool_evolution",
            facets={"tool_evolution": make_facet("tool_evolution", evo_data, coverage=cov, item_count=len(tool_rows))},
            signatures=[make_signature("conversations_miner", "tool_evolution", {"tools": len(tool_rows)})],
            source_mode="static_analysis",
            sha256=sha256_hex(json.dumps(evo_data, sort_keys=True)),
        ),
        make_envelope(
            target_path=sanitize_path(root),
            detected_kind="conversations_error_taxonomy",
            facets={"error_taxonomy": make_facet("error_taxonomy", err_data, coverage=cov, item_count=len(all_error_rows))},
            signatures=[make_signature("conversations_miner", "error_taxonomy", {"errors": len(all_error_rows), "motifs": len(motif_counts)})],
            source_mode="static_analysis",
            sha256=sha256_hex(json.dumps(err_data, sort_keys=True)),
        ),
    ]
    bundle = pack_mind_bundle(envelopes, case_id=case_id, notes=f"Read-only reflection over {root.name}")
    base_kg = export_knowledge_graph_triples(bundle)

    # Build rich bi-temporal KG triples representing the real conversation ecosystem
    inv_ev = envelopes[0]["evidence_id"]
    evo_ev = envelopes[1]["evidence_id"]
    err_ev = envelopes[2]["evidence_id"]
    triples: list[dict[str, Any]] = list(base_kg["triples"])
    triples.append({
        "subject": "store:antigravity_conversations",
        "predicate": "contains_era",
        "object": "era:legacy_pb_2026_05",
        "provenance": inv_ev,
        "inferred": False,
        "valid_at": inv_data["earliest_utc"],
    })
    triples.append({
        "subject": "store:antigravity_conversations",
        "predicate": "contains_era",
        "object": "era:sqlite_wal_2026_07_to_12",
        "provenance": inv_ev,
        "inferred": False,
        "valid_at": inv_data["latest_utc"],
    })
    if pb_files:
        triples.append({
            "subject": "era:legacy_pb_2026_05",
            "predicate": "has_entropy_classification",
            "object": "high_entropy_encrypted_or_compressed_pb",
            "provenance": inv_ev,
            "inferred": False,
        })
    for wr in ws_rows[:25]:
        ws_node = f"ws:{wr['workspace_id']}"
        triples.append({
            "subject": "store:antigravity_conversations",
            "predicate": "tracks_workspace",
            "object": ws_node,
            "provenance": inv_ev,
            "inferred": False,
        })
        if wr["git_repo"] not in ("unknown", "opaque_pb"):
            triples.append({
                "subject": ws_node,
                "predicate": "backed_by_repo",
                "object": f"repo:{_safe_id(wr['git_repo'])}",
                "provenance": inv_ev,
                "inferred": False,
            })
    for tr in tool_rows[:25]:
        t_node = f"tool:{tr['tool_id']}"
        triples.append({
            "subject": "era:sqlite_wal_2026_07_to_12",
            "predicate": "invokes_tool",
            "object": t_node,
            "provenance": evo_ev,
            "inferred": False,
        })
    for leg, mod in (("view_file", "read_file"), ("replace_file_content", "edit_file"), ("write_to_file", "write_file"), ("command_status", "manage_task")):
        if leg in tool_totals and mod in tool_totals:
            triples.append({
                "subject": f"tool:{_safe_id(leg)}",
                "predicate": "superseded_by",
                "object": f"tool:{_safe_id(mod)}",
                "provenance": evo_ev,
                "inferred": True,
            })
    for m, _cnt in motif_counts.most_common(20):
        triples.append({
            "subject": "store:antigravity_conversations",
            "predicate": "observed_error_motif",
            "object": f"motif:{m}",
            "provenance": err_ev,
            "inferred": False,
        })
    for (m, rt), _cnt in recovery_pairs.most_common(15):
        triples.append({
            "subject": f"motif:{m}",
            "predicate": "mitigated_by",
            "object": f"tool:{_safe_id(rt)}",
            "provenance": err_ev,
            "inferred": True,
        })

    # Include representative per-conversation edges (bounded to keep KG crisp)
    for c in convs[-40:]:
        cid_node = f"conv:{c['conversation_id'][:12]}"
        triples.append({
            "subject": cid_node,
            "predicate": "in_workspace",
            "object": f"ws:{_safe_id(c['workspace'])}",
            "provenance": inv_ev,
            "inferred": False,
            "valid_at": c["created_utc"],
        })
        if c["dominant_tool"] not in ("none", "opaque_pb"):
            triples.append({
                "subject": cid_node,
                "predicate": "dominant_tool",
                "object": f"tool:{_safe_id(c['dominant_tool'])}",
                "provenance": evo_ev,
                "inferred": False,
                "valid_at": c["created_utc"],
            })
        for ev in c["error_events"][:3]:
            triples.append({
                "subject": cid_node,
                "predicate": "encountered_motif",
                "object": f"motif:{ev['motif']}",
                "provenance": err_ev,
                "inferred": False,
                "valid_at": c["created_utc"],
            })

    kg_payload = {
        "schema": "mind_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(triples),
        "triples": triples,
    }

    # Downstream typed & structured payloads for snapped harnesses
    conv_records = [
        {
            "conversation_id": c["conversation_id"],
            "format": c["format"],
            "workspace_id": _safe_id(c["workspace"]),
            "git_repo": c["git_repo"],
            "created_month": c["created_month"],
            "tool_era": c["tool_era"],
            "step_count": c["step_count"],
            "error_count": c["error_count"],
            "has_errors": c["has_errors"],
            "dominant_tool": c["dominant_tool"],
            "outcome_class": c["outcome_class"],
        }
        for c in convs
    ]

    timeline_events: list[dict[str, Any]] = []
    if pb_files:
        pb_convs = [c for c in convs if c["format"] == "legacy_pb"]
        timeline_events.append({
            "timestamp": pb_convs[0]["created_utc"],
            "kind": "observation",
            "artifact": "legacy_pb_store",
            "summary": f"Legacy opaque .pb era started ({len(pb_convs)} files, mean entropy {inv_data['pb_entropy_summary']['mean_entropy_bits']} bits/byte).",
        })
    db_convs = [c for c in convs if c["format"] == "sqlite_wal_db"]
    if db_convs:
        timeline_events.append({
            "timestamp": db_convs[0]["created_utc"],
            "kind": "decision",
            "artifact": "sqlite_wal_store",
            "summary": f"Transitioned to SQLite WAL trajectory DBs ({len(db_convs)} stores, {total_steps} steps total).",
        })
    hybrid_convs = [c for c in db_convs if c["tool_era"] == "hybrid_migration"]
    if hybrid_convs:
        timeline_events.append({
            "timestamp": hybrid_convs[0]["created_utc"],
            "kind": "pivot",
            "artifact": "tool_schema_v2",
            "summary": f"Unified tool-call step_type=132 adoption observed across {era_counts.get('modern_unified_132', 0)} modern and {len(hybrid_convs)} hybrid sessions.",
        })
    for top_c in sorted(db_convs, key=lambda x: -x["step_count"])[:3]:
        timeline_events.append({
            "timestamp": top_c["created_utc"],
            "kind": "plan_revision",
            "artifact": f"{top_c['workspace']}/{top_c['conversation_id'][:8]}",
            "summary": f"Deep trajectory ({top_c['step_count']} steps, {top_c['error_count']} errors) in {top_c['workspace']}.",
        })
    if not timeline_events:
        timeline_events.append({
            "timestamp": utc_now_iso(),
            "kind": "observation",
            "artifact": root.name,
            "summary": f"Scanned {len(entries)} conversation artifacts.",
        })

    trajectories_runs = [
        {
            "run_id": c["conversation_id"][:12],
            "errors": sorted({ev["motif"] for ev in c["error_events"]}),
        }
        for c in db_convs
        if c["error_events"]
    ]
    if not trajectories_runs:
        trajectories_runs = [{"run_id": "clean-store", "errors": []}]

    trajectory_actions: list[dict[str, str]] = []
    for c in db_convs:
        if c["error_events"] or len(trajectory_actions) < 60:
            for se in c["step_events_sample"]:
                if len(trajectory_actions) < 400:
                    trajectory_actions.append({"action": se["action"], "status": se["status"]})
    if not trajectory_actions:
        trajectory_actions = [{"action": "inspect_store", "status": "ok"}]

    top_motif_names = [m for m, _ in motif_counts.most_common(5)]
    ki_spec = {
        "ki_id": "ki_conversations_fleet_reflection",
        "title": "Antigravity Conversations Empirical Trajectory & Ontology Learnings",
        "domain": "memory_and_epistemics",
        "summary": (
            f"Read-only reflection across {len(db_files)} SQLite WAL DBs ({total_steps} steps, "
            f"{len(all_error_rows)} error events, {round(recovery_rate * 100.0, 1)}% recovery rate) "
            f"and {len(pb_files)} opaque legacy .pb archives. Top error motifs: {', '.join(top_motif_names) or 'none'}."
        ),
        "sources": [
            f"conversations:{root.name}",
            *[f"ws:{r['workspace_id']}({r['conversation_count']})" for r in ws_rows[:5]],
        ],
    }

    questio = {
        "question": "Should conversation error motifs and legacy .pb metadata be auto-committed into core memory without read-only isolation and SHACL/PROV-O verification?",
        "objections": [
            "Writing directly to active .db files causes SQLite WAL lock contention, and 7.99+ entropy .pb files cannot be parsed without brute-forcing or guessing.",
            "Raw tool errors without recovery-window grounding or human review could pollute future prompts with transient noise.",
        ],
        "sed_contra": "Read-only SQLite URIs (?mode=ro), bounded 64KB entropy classification, and staged PROV-O/SHACL-AF graphs isolate observed facts from inferred rubrics.",
        "respondeo": "Enforce strictly read-only ingestion, quarantine opaque .pb claims via SHACL-AF deny policies, and stage recurring error->recovery motifs through Questio and Self-Evolution review gates.",
        "replies": [
            "Reply 1: URI ?mode=ro plus secret redaction prevents WAL locks and token leakage across all scanned DBs.",
            "Reply 2: Endogenous reflection and Ontology-Spider PROV-O separate observed facts from inferred proposals pending review.",
        ],
    }

    # Build memory decay, MinHash entities, traps, and OKF corpus for harness-memory-graph
    latest_ts = max((c["created_utc"] for c in convs), default=utc_now_iso())
    latest_dt = datetime.fromisoformat(latest_ts.replace("Z", "+00:00"))
    memories: list[dict[str, Any]] = []
    for wr in ws_rows[:20]:
        ws_convs = [c for c in convs if c["workspace"] == wr["workspace"]]
        ws_latest = max((c["created_utc"] for c in ws_convs), default=latest_ts)
        ws_dt = datetime.fromisoformat(ws_latest.replace("Z", "+00:00"))
        age_days = max(0.0, (latest_dt - ws_dt).total_seconds() / 86400.0)
        memories.append({
            "memory_id": f"mem:ws:{wr['workspace_id']}",
            "elapsed_turns": round(age_days / 7.0, 2),
            "retrieval_count": min(20, wr["conversation_count"]),
            "base_stability": 4.0,
            "state": "INDEXED",
            "verified_isnad": wr["workspace"] != "legacy_pb_opaque",
            "contradicted": False,
        })
    for m, cnt in motif_counts.most_common(10):
        memories.append({
            "memory_id": f"mem:motif:{m}",
            "elapsed_turns": 1.0,
            "retrieval_count": min(15, cnt),
            "base_stability": 3.0,
            "state": "RAW",
            "verified_isnad": False,
            "contradicted": False,
        })

    entities: list[dict[str, str]] = []
    for wr in ws_rows[:20]:
        entities.append({"id": f"ws:{wr['workspace_id']}", "name": f"workspace {wr['workspace']} repo {wr['git_repo']}"})
    for m, cnt in motif_counts.most_common(15):
        entities.append({"id": f"motif:{m}", "name": f"error motif {m.replace('_', ' ')} ({cnt}x)"})
    for sc, _cnt in slash_totals.most_common(10):
        entities.append({"id": f"cmd:{_safe_id(sc)}", "name": f"slash command {sc.lstrip('/').replace('-', ' ')}"})

    okf_documents = [
        {
            "doc_id": f"okf:ws:{wr['workspace_id']}",
            "text": f"workspace {wr['workspace']} git_repo {wr['git_repo']} conversations {wr['conversation_count']} steps {wr['total_steps']} errors {wr['total_errors']}",
        }
        for wr in ws_rows[:20]
    ] + [
        {
            "doc_id": f"okf:motif:{m}",
            "text": f"error motif {m.replace('_', ' ')} count {cnt} recovery mitigation",
        }
        for m, cnt in motif_counts.most_common(15)
    ]

    traps_outcomes = [
        {
            "mechanism_tag": m,
            "status": "KILLED",
            "reason_died": f"Recurring conversation failure motif `{m}` observed {cnt} times across trajectories.",
            "occurrences": cnt,
        }
        for m, cnt in motif_counts.most_common(15)
    ]
    if pb_files:
        traps_outcomes.append({
            "mechanism_tag": "raw_parse_legacy_pb_without_key",
            "status": "KILLED",
            "reason_died": f"Legacy .pb files ({len(pb_files)}) exhibit mean entropy {inv_data['pb_entropy_summary']['mean_entropy_bits']} bits/byte; cannot parse as plaintext protobuf.",
            "occurrences": len(pb_files),
        })

    mem_manifest = {
        "case_id": f"{case_id}-MEM",
        "notes": "Ebbinghaus retention, MinHash dedup, and OKF BM25 over mined conversations",
        "retention_floor": 0.35,
        "memories": memories,
        "entities": entities,
        "okf_documents": okf_documents,
        "okf_query": "error recovery ontology workspace sqlite",
    }

    total_records = len(convs) + len(tool_rows)
    if total_records == 0:
        eval_report: dict[str, Any] = {
            "schema": "mind_core.eval_report/1",
            "measured": False,
            "reason": "no_conversation_records_found",
            "candidates": [],
        }
    else:
        error_ratio = round(len(all_error_rows) / total_records, 6)
        eval_report = {
            "schema": "mind_core.eval_report/1",
            "measured": True,
            "baseline_compared": False,
            "candidates": [
                {
                    "candidate_id": "sqlite_ro_conversation_miner",
                    "conversation_count": len(convs),
                    "tool_event_count": len(tool_rows),
                    "error_row_count": len(all_error_rows),
                    "observed_error_ratio": error_ratio,
                    "regression_detected": None,
                    "measured": True,
                },
            ],
        }

    trajectories_payload = {"runs": trajectories_runs}

    staged_paths: dict[str, str] = {}
    if stage_dir is not None:
        sdir = Path(stage_dir)
        staged_paths = _write_staged_artifacts(
            sdir,
            convs=convs,
            ws_rows=ws_rows,
            tool_rows=tool_rows,
            err_rows=all_error_rows,
            kg_triples=triples,
            summary_stats=inv_data,
            motif_counts=motif_counts,
            recovery_rate=recovery_rate,
        )
        traj_path = sdir / "trajectories.json"
        traj_path.write_text(json.dumps(trajectories_payload, indent=2) + "\n", encoding="utf-8")
        staged_paths["trajectories"] = str(traj_path)
        laya_path = sdir / "laya_decision.json"
        top_motifs = motif_counts.most_common(5)
        laya_path.write_text(
            json.dumps(
                {
                    "question_type": "top_error_motif_priority",
                    "options": [m for m, _ in top_motifs] or ["no_errors_observed"],
                    "logits": [round(math.log(cnt + 1.0), 4) for _, cnt in top_motifs] or [1.0],
                    "temperature": 1.0,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        staged_paths["laya_decision"] = str(laya_path)
        kg_triples_path = sdir / "mind_kg_triples.json"
        kg_triples_path.write_text(json.dumps(kg_payload, indent=2) + "\n", encoding="utf-8")
        staged_paths["kg_triples"] = str(kg_triples_path)

    return {
        "schema": "mind_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "inventory_summary": inv_data,
        "tool_evolution_summary": evo_data,
        "error_taxonomy_summary": err_data,
        "unreadable_dbs": unreadable_dbs,
        "kg_triples_count": kg_payload["triple_count"],
        "kg_triples": kg_payload,
        "bundle": bundle,
        "conversations_records": {
            "schema": "mind_core.records/1",
            "source": sanitize_path(root),
            "record_count": len(conv_records),
            "records": conv_records,
        },
        "workspaces_records": {
            "schema": "mind_core.records/1",
            "source": sanitize_path(root),
            "record_count": len(ws_rows),
            "records": ws_rows,
        },
        "errors_records": {
            "schema": "mind_core.records/1",
            "source": sanitize_path(root),
            "record_count": len(all_error_rows[:400]),
            "records": all_error_rows[:400],
        },
        "timeline_events": timeline_events,
        "questio": questio,
        "trajectories": {"runs": trajectories_runs},
        "trajectory_actions": trajectory_actions,
        "ki_spec": ki_spec,
        "mem_manifest": mem_manifest,
        "traps_input": {"existing_traps": [], "new_outcomes": traps_outcomes},
        "eval_report": eval_report,
        "staged_paths": staged_paths,
    }
