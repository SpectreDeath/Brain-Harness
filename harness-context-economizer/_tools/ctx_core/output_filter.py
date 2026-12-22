"""Semantic, lossless-on-failure command-output filter & byte-measured context receipt.

Design principles (pure Python stdlib, zero new dependencies):
- Semantic, NEVER positional head+tail elision (test failures in the middle are kept verbatim).
- Three invariants:
  1. Never blocks: exceptions, non-UTF8/binary bytes, empty input, or huge single lines emit raw bytes unchanged.
  2. Never worse: if filtered output (including footer) is not strictly smaller than raw, emit raw bytes unchanged.
  3. Nothing hidden: every elision reports exact elided/kept counts by category plus full-output file path or bypass command.
- Claim discipline: percentage of command output bytes reduced is NOT percentage of total session/billing cost.
- Machine artifact JSON (e.g., ``dag_runner`` step stdout) must NEVER pass through this filter.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
import re
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex

CONTEXT_FILTER_RECEIPT_SCHEMA = "ctx_core.output_filter_receipt/1"
CLAIM_DISCIPLINE_NOTE = "percent_of_command_output_is_not_percent_of_cost"

# Compiled linear-time regexes (avoid catastrophic backtracking on huge single lines).
_PYTEST_SECTION_RE = re.compile(r"^={2,}\s*(FAILURES|ERRORS|warnings summary|short test summary info)\s*={2,}\s*$", re.IGNORECASE)
_PYTEST_ANY_BANNER_RE = re.compile(r"^={2,}\s*.+\s*={2,}\s*$")
_PYTEST_SUMMARY_RE = re.compile(
    r"^=*\s*(?:\d+\s+(?:passed|failed|error|errors|skipped|xfailed|xpassed|warning|warnings|deselected|rerun)"
    r"|no tests ran|collected\s+\d+\s+item)",
    re.IGNORECASE,
)
_PYTEST_FAIL_LINE_RE = re.compile(
    r"(?:^FAILED\b|^ERROR\b|^ERROR collecting\b|\bFAILED\b|\bERROR\b|^E\s{2,}|AssertionError|ImportError|ModuleNotFoundError|SyntaxError|Traceback \(most recent call last\)|^>\s{2,}|^_{3,}\s+.+\s+_{3,}$)"
)
_PYTEST_PASS_LINE_RE = re.compile(r"(?:\bPASSED\b(?:\s+\[\s*\d+%\])?$|^[\.sxfEX]+(?:\s+\[\s*\d+%\])?$)")
_PYTEST_SKIP_RE = re.compile(r"\bSKIPPED\b")
_PYTEST_XFAIL_RE = re.compile(r"\bXFAIL(?:ED)?\b")
_PYTEST_XPASS_RE = re.compile(r"\bXPASS(?:ED)?\b")

_RUFF_CLASSIC_RE = re.compile(r"^(.+?):(\d+):(\d+):\s+([A-Z]+\d+)\s+(.*)$")
_RUFF_MODERN_CODE_RE = re.compile(r"^([A-Z]+\d+)\s+(.*)$")
_RUFF_MODERN_LOC_RE = re.compile(r"^\s*-->\s+(.+?):(\d+):(\d+)\s*$")
_RUFF_SUMMARY_RE = re.compile(r"^(?:Found \d+ error|All checks passed|No fixes available|\[\*\] \d+ fixable|Potentially \d+)")

_GIT_STATUS_PORCELAIN_RE = re.compile(r"^([ MADRCU?!]{1,2})\s+(.+)$")
_GIT_LOG_COMMIT_RE = re.compile(r"^commit\s+([0-9a-f]{7,40})\b")
_GIT_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")
_GIT_DIFF_STAT_LINE_RE = re.compile(r"^\s*(.+?)\s+\|\s+\d+\s+[+\-]*\s*$")
_GIT_DIFF_SUMMARY_RE = re.compile(r"^\s*\d+\s+files?\s+changed\b")

_GREP_LINE_RE = re.compile(r"^((?:[A-Za-z]:[\\/])?[^:\r\n]+?):(\d+):")


def classify_command_kind(command: Sequence[str] | str) -> str:
    """Classify a CLI command string or argv sequence to its semantic filter."""
    tokens = command.split() if isinstance(command, str) else [str(t) for t in command]
    if not tokens:
        return "passthrough"
    low = [t.lower().replace("\\", "/") for t in tokens]
    # Unwrap `python -m <tool>` or `py -m <tool>`
    exe = low[0].rsplit("/", 1)[-1].removesuffix(".exe")
    idx = 0
    if exe in {"python", "python3", "py"} and len(low) >= 3 and low[1] == "-m":
        idx = 2
        exe = low[2]
    if exe in {"pytest", "py.test"}:
        return "pytest"
    if exe == "ruff":
        return "ruff"
    if exe == "git" and len(low) > idx + 1:
        sub = low[idx + 1]
        if sub == "status":
            return "git_status"
        if sub == "diff":
            return "git_diff"
        if sub == "log":
            return "git_log"
    if exe in {"grep", "rg", "ripgrep", "findstr"}:
        return "grep"
    return "passthrough"


def _filter_pytest(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Keep all failures/errors/collection-errors/warnings/summaries verbatim; collapse passing lines to counts."""
    lines = text.splitlines()
    kept: list[str] = []
    kept_counts: dict[str, int] = defaultdict(int)
    elided_counts: dict[str, int] = defaultdict(int)
    skip_count = 0
    xfail_count = 0
    xpass_count = 0
    in_verbatim_section = False

    for ln in lines:
        m_sec = _PYTEST_SECTION_RE.match(ln)
        if m_sec:
            in_verbatim_section = True
            kept.append(ln)
            kept_counts["verbatim_section_lines"] += 1
            continue
        if in_verbatim_section:
            if _PYTEST_SUMMARY_RE.match(ln):
                in_verbatim_section = False
                kept.append(ln)
                kept_counts["summary_lines"] += 1
            elif _PYTEST_ANY_BANNER_RE.match(ln) and not _PYTEST_SECTION_RE.match(ln):
                in_verbatim_section = False
                kept.append(ln)
                kept_counts["summary_lines"] += 1
            else:
                kept.append(ln)
                kept_counts["verbatim_section_lines"] += 1
            continue

        if _PYTEST_SUMMARY_RE.match(ln):
            kept.append(ln)
            kept_counts["summary_lines"] += 1
            continue
        # Failure / error / collection-error lines are NEVER elided, even in the middle of 500 passing lines.
        if _PYTEST_FAIL_LINE_RE.search(ln):
            kept.append(ln)
            kept_counts["failure_lines"] += 1
            continue
        if _PYTEST_SKIP_RE.search(ln):
            skip_count += 1
            elided_counts["skipped_lines"] += 1
            continue
        if _PYTEST_XFAIL_RE.search(ln):
            xfail_count += 1
            elided_counts["xfailed_lines"] += 1
            continue
        if _PYTEST_XPASS_RE.search(ln):
            xpass_count += 1
            elided_counts["xpassed_lines"] += 1
            continue
        if _PYTEST_PASS_LINE_RE.search(ln):
            if ln.strip() and set(ln.strip().split()[0]) <= set(".sxfEX"):
                elided_counts["progress_lines"] += 1
            else:
                elided_counts["passed_lines"] += 1
            continue
        elided_counts["header_or_other_lines"] += 1

    counts_note_parts: list[str] = []
    if skip_count:
        counts_note_parts.append(f"skipped_lines={skip_count}")
    if xfail_count:
        counts_note_parts.append(f"xfailed_lines={xfail_count}")
    if xpass_count:
        counts_note_parts.append(f"xpassed_lines={xpass_count}")
    if counts_note_parts:
        kept.append("[pytest counts: " + ", ".join(counts_note_parts) + "]")
        kept_counts["counted_nonpass_outcomes"] = skip_count + xfail_count + xpass_count

    return "\n".join(kept), dict(kept_counts), dict(elided_counts)


def _filter_ruff(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Group ruff diagnostics by (rule_code, file) with counts; preserve summary lines verbatim."""
    lines = text.splitlines()
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    summaries: list[str] = []
    elided_counts: dict[str, int] = defaultdict(int)
    kept_counts: dict[str, int] = defaultdict(int)

    pending_code: tuple[str, str] | None = None
    for ln in lines:
        if _RUFF_SUMMARY_RE.match(ln.strip()):
            summaries.append(ln)
            kept_counts["summary_lines"] += 1
            pending_code = None
            continue
        mc = _RUFF_CLASSIC_RE.match(ln)
        if mc:
            fpath, _line_no, _col_no, code, msg = mc.groups()
            key = (code, fpath)
            entry = grouped.setdefault(key, {"count": 0, "sample": msg.strip()})
            entry["count"] += 1
            if entry["count"] > 1:
                elided_counts["duplicate_diagnostic_lines"] += 1
            else:
                kept_counts["grouped_diagnostics"] += 1
            pending_code = None
            continue
        mm = _RUFF_MODERN_CODE_RE.match(ln)
        if mm:
            pending_code = (mm.group(1), mm.group(2).strip())
            continue
        ml = _RUFF_MODERN_LOC_RE.match(ln)
        if ml and pending_code is not None:
            fpath = ml.group(1)
            code, msg = pending_code
            key = (code, fpath)
            entry = grouped.setdefault(key, {"count": 0, "sample": msg})
            entry["count"] += 1
            if entry["count"] > 1:
                elided_counts["duplicate_diagnostic_lines"] += 1
            else:
                kept_counts["grouped_diagnostics"] += 1
            elided_counts["source_context_lines"] += 1
            pending_code = None
            continue
        if ln.strip():
            elided_counts["source_context_lines"] += 1

    out_lines: list[str] = []
    for (code, fpath), entry in sorted(grouped.items(), key=lambda kv: (-kv[1]["count"], kv[0][0], kv[0][1])):
        out_lines.append(f"{code} {fpath} (x{entry['count']}): {entry['sample']}")
    out_lines.extend(summaries)
    return "\n".join(out_lines), dict(kept_counts), dict(elided_counts)


def _filter_git_status(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Compact git status (porcelain or verbose) into grouped status counts + paths."""
    lines = text.splitlines()
    groups: dict[str, list[str]] = defaultdict(list)
    elided_counts: dict[str, int] = defaultdict(int)
    kept_counts: dict[str, int] = defaultdict(int)
    in_verbose_section = "other"

    for ln in lines:
        s = ln.strip()
        if not s:
            elided_counts["blank_lines"] += 1
            continue
        if s.startswith("(") or s.startswith("no changes added") or s.startswith("nothing added"):
            elided_counts["hint_lines"] += 1
            continue
        if s.startswith("On branch ") or s.startswith("Your branch "):
            elided_counts["header_lines"] += 1
            continue
        if s.startswith("Changes to be committed"):
            in_verbose_section = "staged"
            elided_counts["header_lines"] += 1
            continue
        if s.startswith("Changes not staged"):
            in_verbose_section = "modified"
            elided_counts["header_lines"] += 1
            continue
        if s.startswith("Untracked files"):
            in_verbose_section = "untracked"
            elided_counts["header_lines"] += 1
            continue
        if ":" in s and in_verbose_section in {"staged", "modified"}:
            status_lbl, path_lbl = s.split(":", 1)
            groups[f"{in_verbose_section}:{status_lbl.strip()}"].append(path_lbl.strip())
            kept_counts["file_entries"] += 1
            continue
        mp = _GIT_STATUS_PORCELAIN_RE.match(ln)
        if mp and in_verbose_section == "other":
            groups[mp.group(1).strip() or "mod"].append(mp.group(2).strip())
            kept_counts["file_entries"] += 1
            continue
        if in_verbose_section == "untracked":
            groups["untracked"].append(s)
            kept_counts["file_entries"] += 1
            continue
        elided_counts["other_lines"] += 1

    out_lines = [f"[{label}: {len(paths)}] {', '.join(paths)}" for label, paths in sorted(groups.items())]
    return "\n".join(out_lines), dict(kept_counts), dict(elided_counts)


def _filter_git_diff(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Compact git diff / git diff --stat (diff body lines are elided and available only via bypass/raw file)."""
    lines = text.splitlines()
    file_stats: dict[str, list[int]] = {}
    stat_lines: list[str] = []
    summaries: list[str] = []
    elided_counts: dict[str, int] = defaultdict(int)
    kept_counts: dict[str, int] = defaultdict(int)
    cur_file: str | None = None

    for ln in lines:
        mh = _GIT_DIFF_HEADER_RE.match(ln)
        if mh:
            cur_file = mh.group(2)
            file_stats.setdefault(cur_file, [0, 0])
            kept_counts["files"] += 1
            elided_counts["diff_header_lines"] += 1
            continue
        if _GIT_DIFF_SUMMARY_RE.match(ln):
            summaries.append(ln.strip())
            kept_counts["summary_lines"] += 1
            continue
        if cur_file is not None:
            if ln.startswith("+") and not ln.startswith("+++"):
                file_stats[cur_file][0] += 1
                elided_counts["diff_body_lines"] += 1
            elif ln.startswith("-") and not ln.startswith("---"):
                file_stats[cur_file][1] += 1
                elided_counts["diff_body_lines"] += 1
            else:
                elided_counts["diff_body_lines"] += 1
            continue
        if _GIT_DIFF_STAT_LINE_RE.match(ln):
            stat_lines.append(ln)
            kept_counts["stat_lines"] += 1
            continue
        if ln.strip():
            elided_counts["other_lines"] += 1

    out_lines: list[str] = []
    if file_stats:
        for fp, (ins, dels) in file_stats.items():
            out_lines.append(f"{fp}: +{ins}/-{dels}")
        if not summaries:
            tot_ins = sum(v[0] for v in file_stats.values())
            tot_dels = sum(v[1] for v in file_stats.values())
            out_lines.append(f"{len(file_stats)} file(s) changed, +{tot_ins}/-{tot_dels}")
    out_lines.extend(stat_lines)
    out_lines.extend(summaries)
    return "\n".join(out_lines), dict(kept_counts), dict(elided_counts)


def _filter_git_log(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Compact git log into ``<short-sha> <subject>`` per commit."""
    lines = text.splitlines()
    commits: list[str] = []
    cur_sha: str | None = None
    got_subject = False
    elided_counts: dict[str, int] = defaultdict(int)
    kept_counts: dict[str, int] = defaultdict(int)

    for ln in lines:
        mc = _GIT_LOG_COMMIT_RE.match(ln)
        if mc:
            cur_sha = mc.group(1)[:8]
            got_subject = False
            continue
        if cur_sha is not None:
            if not got_subject:
                if ln.startswith(("Author:", "Date:", "Merge:")):
                    elided_counts["commit_metadata_lines"] += 1
                    continue
                if not ln.strip():
                    elided_counts["blank_lines"] += 1
                    continue
                commits.append(f"{cur_sha} {ln.strip()}")
                kept_counts["commits"] += 1
                got_subject = True
            else:
                elided_counts["commit_body_lines"] += 1
        elif ln.strip():
            # Already oneline format
            commits.append(ln.strip())
            kept_counts["commits"] += 1

    return "\n".join(commits), dict(kept_counts), dict(elided_counts)


def _filter_grep(text: str) -> tuple[str, dict[str, int], dict[str, int]]:
    """Group grep/rg matches by file with exact counts."""
    lines = text.splitlines()
    counts: dict[str, int] = defaultdict(int)
    elided_counts: dict[str, int] = defaultdict(int)
    kept_counts: dict[str, int] = defaultdict(int)

    for ln in lines:
        if not ln.strip():
            elided_counts["blank_lines"] += 1
            continue
        mg = _GREP_LINE_RE.match(ln)
        if mg:
            counts[mg.group(1)] += 1
            elided_counts["match_lines"] += 1
        else:
            elided_counts["other_lines"] += 1

    out_lines = [f"{fp}: {cnt} match(es)" for fp, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    kept_counts["files"] = len(counts)
    return "\n".join(out_lines), dict(kept_counts), dict(elided_counts)


_FILTER_DISPATCH: dict[str, Callable[[str], tuple[str, dict[str, int], dict[str, int]]]] = {
    "pytest": _filter_pytest,
    "ruff": _filter_ruff,
    "git_status": _filter_git_status,
    "git_diff": _filter_git_diff,
    "git_log": _filter_git_log,
    "grep": _filter_grep,
}


def _format_elision_footer(
    elided_counts: dict[str, int],
    kept_counts: dict[str, int],
    *,
    raw_log_path: str | None,
    rerun_cmd: str | None,
) -> str:
    elided_str = ", ".join(f"{k}={v}" for k, v in sorted(elided_counts.items()) if v > 0) or "none"
    kept_str = ", ".join(f"{k}={v}" for k, v in sorted(kept_counts.items()) if v > 0) or "none"
    where_parts: list[str] = []
    if raw_log_path:
        where_parts.append(f"full output: {raw_log_path}")
    if rerun_cmd:
        where_parts.append(f"bypass: {rerun_cmd}")
    where_str = " | ".join(where_parts) if where_parts else "use --bypass for unfiltered output"
    return f"[filtered — elided: {elided_str} | kept: {kept_str} | {where_str}]"


def _build_filter_receipt(
    *,
    command_str: str,
    command_kind: str,
    raw_bytes: bytes,
    emitted_bytes: bytes,
    kept_counts: dict[str, int],
    elided_counts: dict[str, int],
    bypass: bool,
    fallback_reason: str | None,
    raw_log_path: str | None,
    rerun_cmd: str | None,
    exit_code: int | None,
    stderr_bytes: int = 0,
) -> dict[str, Any]:
    raw_len = len(raw_bytes)
    emitted_len = len(emitted_bytes)
    stderr_len = max(0, int(stderr_bytes))
    saved_bytes = max(0, raw_len - emitted_len)
    savings_pct = round((saved_bytes / raw_len) * 100.0, 2) if raw_len > 0 else 0.0
    raw_sha = sha256_hex(raw_bytes)
    emitted_sha = sha256_hex(emitted_bytes)
    receipt_body = {
        "schema": CONTEXT_FILTER_RECEIPT_SCHEMA,
        "command": command_str,
        "command_kind": command_kind,
        "exit_code": exit_code,
        "bypass": bool(bypass),
        "fallback_reason": fallback_reason,
        "raw_bytes": raw_len,
        "emitted_bytes": emitted_len,
        "stderr_bytes": stderr_len,
        "stderr_est_tokens": stderr_len // 4,
        "total_emitted_bytes": emitted_len + stderr_len,
        "saved_bytes": saved_bytes,
        "savings_percent": savings_pct,
        "savings_scope": "stdout_only_stderr_forwarded_unfiltered",
        "est_tokens_in": raw_len // 4,
        "est_tokens_out": emitted_len // 4,
        "est_tokens_label": "estimate_bytes_div_4",
        "bytes_basis": "measured_actual_bytes",
        "claim_discipline": CLAIM_DISCIPLINE_NOTE,
        "kept_counts": kept_counts,
        "elided_counts": elided_counts,
        "raw_log_path": raw_log_path,
        "rerun_cmd": rerun_cmd,
        "raw_sha256": raw_sha,
        "emitted_sha256": emitted_sha,
    }
    receipt_body["receipt_id"] = f"ctxflt:{sha256_hex(canonical_json(receipt_body))}"
    facets = {
        "context_output_filter": make_facet(
            "context_output_filter",
            receipt_body,
            coverage=CoverageDeclaration.complete("output_filter"),
            item_count=sum(kept_counts.values()) if kept_counts else 0,
        )
    }
    return make_envelope(
        target_path=f"<cmd:{command_kind}>",
        detected_kind="context_output_filter",
        facets=facets,
        signatures=[make_signature("output_filter", command_kind, {"saved_bytes": saved_bytes, "bypass": bool(bypass)})],
        limitations=[CLAIM_DISCIPLINE_NOTE],
        source_mode="derived",
        sha256=raw_sha,
    )


def apply_output_filter_bytes(
    raw_bytes: bytes,
    command: Sequence[str] | str,
    *,
    bypass: bool = False,
    raw_log_path: str | None = None,
    rerun_cmd: str | None = None,
    exit_code: int | None = None,
    stderr_bytes: int = 0,
    fallback_override: str | None = None,
    filter_fn: Callable[[str], tuple[str, dict[str, int], dict[str, int]]] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Filter command stdout bytes semantically and emit ``(emitted_bytes, receipt_envelope)``.

    Enforces all three invariants:
    - Never blocks (returns ``raw_bytes`` byte-identical on exceptions, binary/non-UTF8, or empty input).
    - Never worse (returns ``raw_bytes`` byte-identical if filtered output is not strictly shorter).
    - Nothing hidden (every elision lists counts by category + full-output location or bypass command).
    """
    command_str = command if isinstance(command, str) else " ".join(str(t) for t in command)
    command_kind = classify_command_kind(command)

    def _passthrough(reason: str) -> tuple[bytes, dict[str, Any]]:
        rec = _build_filter_receipt(
            command_str=command_str,
            command_kind=command_kind,
            raw_bytes=raw_bytes,
            emitted_bytes=raw_bytes,
            kept_counts={},
            elided_counts={},
            bypass=bypass,
            fallback_reason=reason,
            raw_log_path=None,
            rerun_cmd=rerun_cmd,
            exit_code=exit_code,
            stderr_bytes=stderr_bytes,
        )
        return raw_bytes, rec

    if bypass:
        return _passthrough("bypass")
    if fallback_override is not None:
        return _passthrough(fallback_override)
    if not raw_bytes:
        return _passthrough("empty_input")
    if b"\x00" in raw_bytes:
        return _passthrough("non_utf8_binary")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return _passthrough("non_utf8_binary")

    fn = filter_fn if filter_fn is not None else _FILTER_DISPATCH.get(command_kind)
    if fn is None:
        return _passthrough("unknown_command")

    try:
        body, kept_counts, elided_counts = fn(text)
    except Exception:
        return _passthrough("filter_exception")

    footer = _format_elision_footer(
        elided_counts,
        kept_counts,
        raw_log_path=raw_log_path,
        rerun_cmd=rerun_cmd,
    )
    filtered_text = f"{body}\n{footer}\n" if body else f"{footer}\n"
    filtered_bytes = filtered_text.encode("utf-8")

    if len(filtered_bytes) >= len(raw_bytes):
        return _passthrough("not_smaller_than_raw")

    rec = _build_filter_receipt(
        command_str=command_str,
        command_kind=command_kind,
        raw_bytes=raw_bytes,
        emitted_bytes=filtered_bytes,
        kept_counts=kept_counts,
        elided_counts=elided_counts,
        bypass=False,
        fallback_reason=None,
        raw_log_path=raw_log_path,
        rerun_cmd=rerun_cmd,
        exit_code=exit_code,
        stderr_bytes=stderr_bytes,
    )
    return filtered_bytes, rec
