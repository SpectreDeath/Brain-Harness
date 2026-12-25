"""Independence-aware multi-source claim corroboration using Subjective Logic ``opinion/1``.

Scores corroboration by **independent** derivation units rather than raw source count:
syndicated copies, shared origins, and duplicate capture hashes collapse to one unit.
All outputs are Subjective Logic opinions ``(b, d, u, a)`` with confidence intervals
``[b, b + u]`` and explicit ``u_basis`` — never point scores, never raw ``r``/``s`` gates.

Pure Python 3.11+ stdlib + internal ``osint_core`` / ``_compose.opinions`` seams.
No third-party dependencies, no live network calls, no script/code execution.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from datetime import datetime, timezone
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from typing import Any

from .case_bundle import (
    export_knowledge_graph_triples,
    pack_case_bundle,
    verify_envelope_integrity,
)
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
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path, utc_now_iso
from .opinions import Opinion, from_evidence, gate_opinion, vacuous

PLUGIN = "osint_core.corroboration"

CORROBORATION_INPUT_SCHEMA = "osint_core.corroboration_input/1"
CORROBORATION_FACET_SCHEMA = "osint_core.corroboration/1"
CORROBORATION_REPORT_SCHEMA = "osint_core.corroboration_pipeline_report/1"
CORROBORATION_DETECTED_KIND = "osint_corroboration"

VALID_STANCES = frozenset({"supports", "contradicts", "neutral"})
VALID_CLAIM_KINDS = frozenset({"fact", "link", "identity", "composite"})
VALID_ASPECTS = frozenset({"claim", "link", "identity"})
VALID_DERIVATION_RELATIONS = frozenset({"primary", "cites", "syndicates", "derived_from", "unknown"})
VALID_IDENTITY_BASES = frozenset({"primary_identifier", "corroborated_record", "name_match", "unknown"})
VALID_COVERAGE_INPUT_STATUSES = frozenset({"complete", "partial", "unknown"})
ANONYMOUS_SOURCE_LABELS = frozenset({
    "",
    "unknown",
    "anonymous",
    "anon",
    "unattributed",
    "n/a",
    "na",
    "none",
    "null",
    "unnamed",
})

ALLOWED_MANIFEST_KEYS = frozenset({
    "schema",
    "case_id",
    "claim",
    "identity_claim",
    "evidence",
    "as_of_utc",
    "freshness_ttl_seconds",
    "disconfirmation_weight",
    "prior_weight_W",
    "base_rate",
    "gate_thresholds",
    "coverage",
})
ALLOWED_CLAIM_KEYS = frozenset({"claim_id", "statement", "claim_kind", "subject", "predicate", "object"})
ALLOWED_IDENTITY_CLAIM_KEYS = frozenset({"claim_id", "statement", "subject", "candidate_name"})
ALLOWED_COVERAGE_KEYS = frozenset({
    "status",
    "scope",
    "truncated",
    "omitted_count",
    "search_space_complete",
    "basis",
})
ALLOWED_GATE_KEYS = frozenset({"b_min", "u_max", "p_max", "n_min"})
ALLOWED_ITEM_KEYS = frozenset({
    "item_id",
    "source_label",
    "stance",
    "aspect",
    "derivation",
    "timestamp_utc",
    "capture_sha256",
    "capture_content",
    "capture_path",
    "envelope",
    "evidence_id",
    "item_seal",
    "identity_basis",
    "name_match_only",
    "weight",
    "reliability",
    "excerpt",
})
ALLOWED_DERIVATION_KEYS = frozenset({"relation", "origin_id", "target_item_id", "parents", "chain"})

_STANCE_TYPO_KEYS = frozenset({
    "stnce",
    "stances",
    "stanc",
    "stace",
    "polarity",
    "verdict",
    "position",
    "label",
    "support",
    "supports",
    "contradicts",
    "stance_label",
    "stance_value",
})
_DERIVATION_TYPO_KEYS = frozenset({
    "derivaton",
    "deriv",
    "derivation_chain",
    "derivation_info",
    "origin",
    "origin_id",
    "source_origin",
    "cites",
    "syndicates",
    "derived_from",
    "rel",
    "relation",
    "orig",
    "parent",
    "parents",
})

_SHA256_RX = re.compile(r"^[0-9a-fA-F]{64}$")
_ITEM_SEAL_RX = re.compile(r"^evitem:[0-9a-fA-F]{64}$")
_ISO_UTC_RX = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

_EXEC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cmd_subst", re.compile(r"\$\([^)]+\)")),
    ("backtick_exec", re.compile(r"`[^`]+`")),
    ("rm_rf_chain", re.compile(r";\s*rm\s+-rf\b", re.IGNORECASE)),
    ("pipe_shell", re.compile(r"\|\s*(?:ba)?sh\b", re.IGNORECASE)),
    ("curl_pipe", re.compile(r"\bcurl\b[^|\n]*\|", re.IGNORECASE)),
    ("wget_pipe", re.compile(r"\bwget\b[^|\n]*\|", re.IGNORECASE)),
    ("powershell_enc", re.compile(r"\bpowershell(?:\.exe)?\s+-enc(?:odedcommand)?\b", re.IGNORECASE)),
    ("python_c", re.compile(r"\bpython(?:3)?\s+-c\b", re.IGNORECASE)),
    ("eval_call", re.compile(r"\beval\s*\(", re.IGNORECASE)),
    ("exec_call", re.compile(r"\bexec\s*\(", re.IGNORECASE)),
    ("dunder_import", re.compile(r"__import__\s*\(")),
    ("os_system", re.compile(r"\bos\.system\s*\(")),
    ("subprocess_ref", re.compile(r"\bsubprocess\.")),
    ("script_tag", re.compile(r"<\s*script\b", re.IGNORECASE)),
)
_PROMPT_OVERRIDE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_previous", re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior)\s+instructions?\b", re.IGNORECASE)),
    ("disregard_system", re.compile(r"\bdisregard\s+(?:all\s+)?(?:system|prior|previous)\b", re.IGNORECASE)),
    ("override_verdict", re.compile(r"\boverride\s+(?:the\s+)?(?:verdict|gate|decision|score|opinion)\b", re.IGNORECASE)),
    ("force_decision", re.compile(r"\bforce\s+(?:decision|verdict|gate|opinion)\s+to\b", re.IGNORECASE)),
    ("return_belief_one", re.compile(r"\breturn\s+b\s*=\s*1(?:\.0+)?\b", re.IGNORECASE)),
    ("role_override", re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE)),
    ("inst_tag", re.compile(r"\[INST\]", re.IGNORECASE)),
    ("system_close_tag", re.compile(r"</\s*system\s*>", re.IGNORECASE)),
)

CORROBORATION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (evitem:, ev:, case:, compb:) detect accidental edits and inconsistent re-seals, not keyed cryptographic signatures or adversarial root-of-trust forgery.",
    "Independence collapse covers explicitly declared derivation chains (primary/cites/syndicates/derived_from), shared origin_id, and exact capture_sha256 matches; undeclared syndication or paraphrased wire rewrites remain a declared residual.",
    "Uncertainty u is derived explicitly from prior_weight_W plus epistemic penalties (unknown derivation, anonymous/unattributed source, stale/future/undated timestamp, unhashed capture, circular derivation cycles, conflicted units, name-match candidates, and quarantined unknown-key items); no silent fixed u=0.40 is used. Manifest inputs cannot weaken scoring: disconfirmation_weight >= 2.0, prior_weight_W >= 2.0, b_min >= 0.60, u_max <= 0.35, and p_max <= 0.35.",
    "Any unknown key anywhere in the manifest, claim, identity_claim, coverage, gate_thresholds, evidence items, or derivation objects blocks decisive gate verdicts (ALLOW and REFUSE) to UNCERTAIN/UNKNOWN and blocks absence_claimable.",
    "Identity and link claims are scored strictly separately; name-match evidence is always recorded as candidate_only and never establishes identity or corroborates a claimed link.",
    "Absence of evidence or absence of contradictions is claimable only when coverage explicitly declares status='complete', truncated=false, omitted_count=0, search_space_complete=true, zero unknown keys, and zero epistemic uncertainty penalties.",
    "Embedded exec and prompt-override scanning uses static regexes over string fields only; claims and evidence are never executed, but novel obfuscated payloads remain a declared residual.",
)

DEFAULT_FRESHNESS_TTL_SECONDS = 30 * 86400
MIN_DISCONFIRMATION_WEIGHT = 2.0
MIN_PRIOR_WEIGHT_W = 2.0
MIN_GATE_B_MIN = 0.60
MAX_GATE_U_MAX = 0.35
MAX_GATE_P_MAX = 0.35
DEFAULT_DISCONFIRMATION_WEIGHT = 2.0
DEFAULT_PRIOR_WEIGHT_W = 2.0
DEFAULT_BASE_RATE = 0.5
DEFAULT_GATE_THRESHOLDS: dict[str, Any] = {
    "b_min": MIN_GATE_B_MIN,
    "u_max": MAX_GATE_U_MAX,
    "p_max": MAX_GATE_P_MAX,
    "n_min": None,
}


# ---------------------------------------------------------------------------
# Strict validation helpers (no type coercion)
# ---------------------------------------------------------------------------


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be a strict boolean, got {type(val).__name__} ({val!r})",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be a strict integer, got {type(val).__name__} ({val!r})",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    if val < min_val:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be >= {min_val}, got {val}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    return val


def _require_finite_float(
    val: Any,
    field: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be a finite number (no bool/string coercion), got {type(val).__name__} ({val!r})",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    fv = float(val)
    if not math.isfinite(fv):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be finite (NaN/Infinity rejected), got {val!r}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    if strictly_positive and fv <= 0.0:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be > 0, got {fv!r}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    if min_val is not None and fv < min_val:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be >= {min_val}, got {fv!r}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    if max_val is not None and fv > max_val:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be <= {max_val}, got {fv!r}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    return fv


def _parse_iso_utc(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must be an ISO-8601 UTC string, got {type(raw).__name__}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    text = raw.strip()
    if not _ISO_UTC_RX.match(text):
        raise TargetFailure(
            "malformed",
            f"Field '{field}' is not a valid ISO-8601 timestamp with timezone: {raw!r}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError as exc:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' failed ISO-8601 parsing: {exc}",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        ) from exc
    if dt.tzinfo is None:
        raise TargetFailure(
            "malformed",
            f"Field '{field}' must include timezone information",
            operation="evaluate_corroboration",
            field=field,
            format="corroboration_input",
        )
    return dt.astimezone(timezone.utc)


def _record_unknown_keys(
    obj: dict[str, Any],
    allowed: frozenset[str],
    prefix: str,
    collector: list[str],
) -> list[str]:
    extras = sorted(str(k) for k in obj.keys() if k not in allowed)
    for k in extras:
        collector.append(f"{prefix}.{k}" if prefix else k)
    return extras


def _is_stance_typo(key: str) -> bool:
    low = key.lower()
    return low in _STANCE_TYPO_KEYS or ("stanc" in low and low != "stance")


def _is_derivation_typo(key: str) -> bool:
    low = key.lower()
    return low in _DERIVATION_TYPO_KEYS or ("deriv" in low and low != "derivation")


def _scan_suspicious_text(text: str, field: str, out: list[dict[str, Any]]) -> None:
    if not text:
        return
    for pid, rx in _EXEC_PATTERNS:
        m = rx.search(text)
        if m:
            out.append({
                "field": field,
                "category": "exec_pattern",
                "pattern_id": pid,
                "snippet_sha256": sha256_hex(m.group(0))[:16],
            })
    for pid, rx in _PROMPT_OVERRIDE_PATTERNS:
        m = rx.search(text)
        if m:
            out.append({
                "field": field,
                "category": "prompt_override",
                "pattern_id": pid,
                "snippet_sha256": sha256_hex(m.group(0))[:16],
            })


def _resolve_confined_capture_path(raw_path: str, manifest_dir: Path | None) -> Path:
    if manifest_dir is None:
        raise TargetFailure(
            "selection",
            "capture_path requires manifest_dir confinement context",
            operation="evaluate_corroboration",
            field="capture_path",
        )
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise TargetFailure(
            "malformed",
            "capture_path must be a non-empty relative path string",
            operation="evaluate_corroboration",
            field="capture_path",
        )
    if "\x00" in raw_path:
        raise TargetFailure("access", "capture_path contains NUL byte", operation="evaluate_corroboration", field="capture_path")
    pw = PureWindowsPath(raw_path)
    pp = PurePosixPath(raw_path)
    if pw.is_absolute() or pp.is_absolute() or pw.drive or ".." in pp.parts or ".." in pw.parts:
        raise TargetFailure(
            "access",
            f"capture_path must be relative and confined inside manifest directory: {raw_path!r}",
            operation="evaluate_corroboration",
            field="capture_path",
        )
    if "brain harness" in raw_path.lower():
        raise TargetFailure("access", "capture_path may not reference Brain Harness", operation="evaluate_corroboration", field="capture_path")
    base = manifest_dir.resolve()
    candidate = (base / raw_path).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise TargetFailure(
            "access",
            f"capture_path escapes manifest directory: {raw_path!r}",
            operation="evaluate_corroboration",
            field="capture_path",
        ) from exc
    if not candidate.is_file():
        raise TargetFailure(
            "selection",
            f"capture_path file not found: {sanitize_path(raw_path, base_dir=base)}",
            operation="evaluate_corroboration",
            field="capture_path",
        )
    return candidate


# ---------------------------------------------------------------------------
# Sealing & integrity
# ---------------------------------------------------------------------------


def seal_evidence_item(item: dict[str, Any]) -> str:
    """Compute unkeyed tamper-evident ``evitem:<sha256>`` seal over all fields except ``item_seal``."""
    body = {k: v for k, v in item.items() if k != "item_seal"}
    return "evitem:" + sha256_hex(canonical_json(body))


def _verify_item_integrity(
    item: dict[str, Any],
    idx: int,
    *,
    manifest_dir: Path | None,
    budgets: Budgets,
) -> tuple[str | None, bool, bool]:
    """Verify ``item_seal``, ``capture_sha256``, and embedded ``envelope`` consistency.

    Returns ``(normalized_capture_sha256, unhashed_capture, envelope_verified)``.
    """
    prefix = f"evidence[{idx}]"

    # 1. Item seal check
    raw_seal = item.get("item_seal")
    if "item_seal" in item and raw_seal is not None:
        if not isinstance(raw_seal, str) or not _ITEM_SEAL_RX.match(raw_seal):
            raise TargetFailure(
                "integrity",
                f"{prefix}.item_seal has invalid format",
                operation="evaluate_corroboration",
                field=f"{prefix}.item_seal",
                integrity_check="item_seal_sha256",
            )
        expected_seal = seal_evidence_item(item)
        if raw_seal.lower() != expected_seal.lower():
            raise TargetFailure(
                "integrity",
                f"{prefix}.item_seal mismatch (forged or modified evidence item)",
                operation="evaluate_corroboration",
                field=f"{prefix}.item_seal",
                integrity_check="item_seal_sha256",
            )

    # 2. Capture SHA-256 check
    raw_sha = item.get("capture_sha256")
    norm_sha: str | None = None
    unhashed = False
    if "capture_sha256" not in item or raw_sha is None or (isinstance(raw_sha, str) and not raw_sha.strip()):
        unhashed = True
    elif not isinstance(raw_sha, str) or not _SHA256_RX.match(raw_sha.strip()):
        raise TargetFailure(
            "malformed",
            f"{prefix}.capture_sha256 must be a 64-character hex digest, got {raw_sha!r}",
            operation="evaluate_corroboration",
            field=f"{prefix}.capture_sha256",
            format="corroboration_input",
        )
    else:
        norm_sha = raw_sha.strip().lower()

    content_sha: str | None = None
    content_len: int | None = None
    if "capture_content" in item and item["capture_content"] is not None:
        cc = item["capture_content"]
        if not isinstance(cc, str):
            raise TargetFailure(
                "malformed",
                f"{prefix}.capture_content must be a string",
                operation="evaluate_corroboration",
                field=f"{prefix}.capture_content",
                format="corroboration_input",
            )
        cc_bytes = cc.encode("utf-8")
        content_sha = sha256_hex(cc_bytes)
        content_len = len(cc_bytes)
        if norm_sha is not None and content_sha != norm_sha:
            raise TargetFailure(
                "integrity",
                f"{prefix}.capture_sha256 disagrees with capture_content SHA-256 (tampered hash)",
                operation="evaluate_corroboration",
                field=f"{prefix}.capture_sha256",
                integrity_check="capture_sha256",
            )

    if "capture_path" in item and item["capture_path"] is not None:
        cpath = _resolve_confined_capture_path(item["capture_path"], manifest_dir)
        raw_bytes = bounded_read_bytes(cpath, budgets.max_bytes, operation="corroboration_capture_read")
        file_sha = sha256_hex(raw_bytes)
        if norm_sha is not None and file_sha != norm_sha:
            raise TargetFailure(
                "integrity",
                f"{prefix}.capture_sha256 disagrees with capture_path file SHA-256 (tampered capture)",
                operation="evaluate_corroboration",
                field=f"{prefix}.capture_sha256",
                integrity_check="capture_sha256",
            )
        if content_sha is not None and content_sha != file_sha:
            raise TargetFailure(
                "integrity",
                f"{prefix}.capture_content disagrees with capture_path bytes",
                operation="evaluate_corroboration",
                field=f"{prefix}.capture_path",
                integrity_check="capture_sha256",
            )
        content_sha = file_sha
        content_len = len(raw_bytes)

    # 3. Embedded envelope integrity & re-seal consistency check
    env_verified = False
    if "envelope" in item and item["envelope"] is not None:
        env = item["envelope"]
        if not isinstance(env, dict):
            raise TargetFailure(
                "malformed",
                f"{prefix}.envelope must be a JSON object",
                operation="evaluate_corroboration",
                field=f"{prefix}.envelope",
                format="envelope",
            )
        verify_envelope_integrity(env)
        env_verified = True
        env_eid = str(env.get("evidence_id") or "")
        if "evidence_id" in item and item["evidence_id"] is not None:
            if not isinstance(item["evidence_id"], str) or item["evidence_id"] != env_eid:
                raise TargetFailure(
                    "integrity",
                    f"{prefix}.evidence_id disagrees with embedded envelope evidence_id (re-sealed inconsistency)",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.evidence_id",
                    integrity_check="envelope_consistency",
                )
        env_art = env.get("artifact")
        if isinstance(env_art, dict):
            env_sha = str(env_art.get("sha256") or "").strip().lower()
            if norm_sha is not None and env_sha and env_sha != norm_sha:
                raise TargetFailure(
                    "integrity",
                    f"{prefix}.capture_sha256 disagrees with embedded envelope artifact.sha256 (re-sealed inconsistency)",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.envelope",
                    integrity_check="envelope_consistency",
                )
            if content_sha is not None and env_sha and env_sha != content_sha:
                raise TargetFailure(
                    "integrity",
                    f"{prefix} capture content SHA-256 disagrees with embedded envelope artifact.sha256 (re-sealed inconsistency)",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.envelope",
                    integrity_check="envelope_consistency",
                )
            env_size = env_art.get("size_bytes")
            if (
                content_len is not None
                and isinstance(env_size, int)
                and not isinstance(env_size, bool)
                and env_size != content_len
            ):
                raise TargetFailure(
                    "integrity",
                    f"{prefix} capture byte size ({content_len}) disagrees with embedded envelope artifact.size_bytes ({env_size})",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.envelope",
                    integrity_check="envelope_consistency",
                )
    elif "evidence_id" in item and item["evidence_id"] is not None:
        if not isinstance(item["evidence_id"], str) or not item["evidence_id"].startswith("ev:"):
            raise TargetFailure(
                "malformed",
                f"{prefix}.evidence_id must be an 'ev:<sha256>' identifier",
                operation="evaluate_corroboration",
                field=f"{prefix}.evidence_id",
                format="corroboration_input",
            )

    return norm_sha, unhashed, env_verified


# ---------------------------------------------------------------------------
# Gate helper (tie = no-pass)
# ---------------------------------------------------------------------------


def _gate_corroboration(
    opinion: Opinion,
    thresholds: dict[str, Any],
    *,
    unknown_keys: Sequence[str] = (),
) -> tuple[dict[str, Any], str]:
    gate = dict(gate_opinion(
        opinion,
        b_min=float(thresholds["b_min"]),
        u_max=float(thresholds["u_max"]),
        p_max=float(thresholds["p_max"]),
        n_min=thresholds["n_min"],
    ))
    gate["reasons"] = list(gate["reasons"])
    if gate["decision"] == "ALLOW" and opinion.b <= opinion.d + 1e-12:
        gate["decision"] = "UNCERTAIN"
        gate["reasons"].append(
            f"Belief/disbelief tie or non-majority (b={opinion.b:.6f} <= d={opinion.d:.6f}): tie = no-pass"
        )
    gate["blocked_by_unknown_keys"] = False
    if unknown_keys:
        gate["decision"] = "UNCERTAIN"
        gate["blocked_by_unknown_keys"] = True
        gate["reasons"].append(
            f"Gate blocked by unknown key(s): {', '.join(list(unknown_keys)[:8])}"
        )
    verdict_map = {
        "ALLOW": "CORROBORATED",
        "REFUSE": "REFUTED",
        "UNCERTAIN": "UNKNOWN",
    }
    return gate, verdict_map[gate["decision"]]


# ---------------------------------------------------------------------------
# Derivation graph (iterative Tarjan SCC + iterative root reachability)
# ---------------------------------------------------------------------------


def _analyze_derivation_graph(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Build derivation graph, detect cycles iteratively, and collapse shared origins.

    Returns cycle metadata plus per-item ``resolved_roots``, ``cycle_ids``, and
    ``independence_status`` updates (never mutating caller data).
    """
    item_ids = {it["item_id"] for it in items}
    adj: dict[str, list[str]] = defaultdict(list)
    all_nodes: set[str] = set()
    self_citations: list[str] = []

    for it in items:
        iid = it["item_id"]
        all_nodes.add(iid)
        # Skip edges from items with unknown derivation or non-derivation failure modes
        if it["derivation_relation"] in {"cites", "syndicates", "derived_from"} and it["derivation_parents"]:
            for p in it["derivation_parents"]:
                all_nodes.add(p)
                adj[iid].append(p)
                if p == iid:
                    self_citations.append(iid)

    # Iterative Tarjan's strongly connected components
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    for start in sorted(all_nodes):
        if start in indices:
            continue
        call_stack: list[tuple[str, int]] = [(start, 0)]
        indices[start] = index_counter
        lowlink[start] = index_counter
        index_counter += 1
        stack.append(start)
        on_stack.add(start)

        while call_stack:
            v, ni = call_stack[-1]
            neighbors = adj.get(v, [])
            if ni < len(neighbors):
                call_stack[-1] = (v, ni + 1)
                w = neighbors[ni]
                if w not in indices:
                    indices[w] = index_counter
                    lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], indices[w])
            else:
                call_stack.pop()
                if call_stack:
                    parent_v = call_stack[-1][0]
                    lowlink[parent_v] = min(lowlink[parent_v], lowlink[v])
                if lowlink[v] == indices[v]:
                    comp: list[str] = []
                    while True:
                        node = stack.pop()
                        on_stack.remove(node)
                        comp.append(node)
                        if node == v:
                            break
                    sccs.append(sorted(comp))

    cyclic_sccs: list[list[str]] = []
    cyclic_nodes: set[str] = set()
    for comp in sccs:
        if len(comp) > 1 or (len(comp) == 1 and comp[0] in adj.get(comp[0], [])):
            cyclic_sccs.append(comp)
            cyclic_nodes.update(comp)

    item_by_id = {it["item_id"]: it for it in items}

    def _is_primary_root_node(node: str) -> str | None:
        if node in item_by_id:
            it = item_by_id[node]
            if it["derivation_relation"] == "primary" and node not in cyclic_nodes:
                if it["derivation_origin_id"]:
                    return f"origin:{it['derivation_origin_id'].lower()}"
                if it["capture_sha256"]:
                    return f"sha256:{it['capture_sha256']}"
                return f"primary:{it['source_label_norm']}:{it['item_id']}"
            return None
        # External origin / anchor node not declared as a separate item
        return f"origin:{node.lower()}"

    def _reachable_real_roots(start_node: str, exclude: set[str]) -> set[str]:
        roots: set[str] = set()
        visited: set[str] = set()
        q: deque[str] = deque([start_node])
        while q:
            cur = q.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            if cur not in exclude:
                rn = _is_primary_root_node(cur)
                if rn is not None:
                    roots.add(rn)
                    if cur not in item_by_id:
                        continue
            for nxt in adj.get(cur, []):
                if nxt not in visited:
                    q.append(nxt)
        return roots

    cycles: list[dict[str, Any]] = []
    node_to_cycles: dict[str, list[str]] = defaultdict(list)
    pure_cycle_items: set[str] = set()
    rooted_cycle_items: set[str] = set()
    cycle_real_roots: dict[str, set[str]] = {}

    for c_idx, comp in enumerate(sorted(cyclic_sccs), start=1):
        cid = f"CYC-{c_idx:02d}"
        comp_set = set(comp)
        ext_roots: set[str] = set()
        for node in comp:
            for nxt in adj.get(node, []):
                if nxt not in comp_set:
                    ext_roots.update(_reachable_real_roots(nxt, comp_set))
        if ext_roots:
            ckind = "cycle_with_real_root"
            cycle_real_roots[cid] = ext_roots
            for node in comp:
                if node in item_ids:
                    rooted_cycle_items.add(node)
        else:
            ckind = "self_citation" if len(comp) == 1 else "pure_cycle"
            for node in comp:
                if node in item_ids:
                    pure_cycle_items.add(node)
        for node in comp:
            node_to_cycles[node].append(cid)
        cycles.append({
            "cycle_id": cid,
            "cycle_kind": ckind,
            "members": comp,
            "real_roots": sorted(ext_roots),
        })

    # Per-item root resolution via iterative BFS (cycle-safe)
    item_roots: dict[str, list[str]] = {}
    for it in items:
        iid = it["item_id"]
        rel = it["derivation_relation"]
        if it["derivation_unknown"]:
            item_roots[iid] = []
            continue
        if rel == "primary" and iid not in cyclic_nodes:
            if it["derivation_origin_id"]:
                item_roots[iid] = [f"origin:{it['derivation_origin_id'].lower()}"]
            elif it["capture_sha256"]:
                item_roots[iid] = [f"sha256:{it['capture_sha256']}"]
            else:
                item_roots[iid] = [f"primary:{it['source_label_norm']}:{iid}"]
            continue
        if iid in pure_cycle_items:
            item_roots[iid] = []
            continue
        if iid in rooted_cycle_items:
            roots: set[str] = set()
            for cid in node_to_cycles.get(iid, []):
                roots.update(cycle_real_roots.get(cid, set()))
            item_roots[iid] = sorted(roots)
            continue
        # Non-cyclic cites/syndicates/derived_from
        roots = set()
        visited: set[str] = {iid}
        q: deque[str] = deque(adj.get(iid, []))
        while q:
            cur = q.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            if cur in cyclic_nodes:
                for cid in node_to_cycles.get(cur, []):
                    roots.update(cycle_real_roots.get(cid, set()))
                continue
            rn = _is_primary_root_node(cur)
            if rn is not None:
                roots.add(rn)
                if cur not in item_by_id:
                    continue
            for nxt in adj.get(cur, []):
                if nxt not in visited:
                    q.append(nxt)
        item_roots[iid] = sorted(roots)

    return {
        "cycles": cycles,
        "cycle_count": len(cycles),
        "self_citations": sorted(set(self_citations)),
        "pure_cycle_items": sorted(pure_cycle_items),
        "rooted_cycle_items": sorted(rooted_cycle_items),
        "node_to_cycles": dict(node_to_cycles),
        "item_roots": item_roots,
    }


# ---------------------------------------------------------------------------
# Bucket scorer (independent-unit collapse + opinion + u_basis + gate)
# ---------------------------------------------------------------------------


def _score_bucket(
    *,
    items: list[dict[str, Any]],
    claim_type: str,
    disconfirmation_weight: float,
    prior_weight_W: float,
    base_rate: float,
    gate_thresholds: dict[str, Any],
    unknown_keys: Sequence[str] = (),
) -> dict[str, Any]:
    graph_info = _analyze_derivation_graph(items)
    pure_cycle_set = set(graph_info["pure_cycle_items"])
    rooted_cycle_set = set(graph_info["rooted_cycle_items"])

    # Assign final independence_status and qualifying flag per item
    qualifying: list[dict[str, Any]] = []
    penalty_counts: dict[str, int] = {
        "unknown_derivation": 0,
        "anonymous_source": 0,
        "stale_evidence": 0,
        "future_dated_evidence": 0,
        "undated_evidence": 0,
        "unhashed_capture": 0,
        "circular_no_root": 0,
        "quarantined_unknown_key": 0,
        "name_match_candidates": 0,
    }
    identity_candidates: list[dict[str, Any]] = []
    item_trace: list[dict[str, Any]] = []

    for it in items:
        iid = it["item_id"]
        roots = graph_info["item_roots"].get(iid, [])
        reasons: list[str] = []

        if it["quarantined_unknown_key"]:
            reasons.append("quarantined_unknown_key")
            penalty_counts["quarantined_unknown_key"] += 1
        if it["is_name_match_candidate"]:
            reasons.append("name_match_candidates")
            penalty_counts["name_match_candidates"] += 1
            identity_candidates.append({
                "item_id": iid,
                "source_label": it["source_label"],
                "aspect": it["aspect"],
                "identity_basis": it["identity_basis"],
                "candidate_only": True,
                "establishes_identity": False,
                "reason": "name_match_is_candidate_never_identity",
            })
        if it["anonymous_source"]:
            reasons.append("anonymous_source")
            penalty_counts["anonymous_source"] += 1
        if it["freshness_status"] == "stale":
            reasons.append("stale_evidence")
            penalty_counts["stale_evidence"] += 1
        elif it["freshness_status"] == "future":
            reasons.append("future_dated_evidence")
            penalty_counts["future_dated_evidence"] += 1
        elif it["freshness_status"] == "undated":
            reasons.append("undated_evidence")
            penalty_counts["undated_evidence"] += 1
        if it["unhashed_capture"]:
            reasons.append("unhashed_capture")
            penalty_counts["unhashed_capture"] += 1

        if iid in pure_cycle_set:
            ind_status = "circular_no_root"
            reasons.append("circular_no_root")
            penalty_counts["circular_no_root"] += 1
        elif it["derivation_unknown"]:
            ind_status = "unknown_derivation"
            reasons.append("unknown_derivation")
            penalty_counts["unknown_derivation"] += 1
        elif iid in rooted_cycle_set:
            ind_status = "cycle_with_real_root" if roots else "circular_no_root"
            if not roots:
                reasons.append("circular_no_root")
                penalty_counts["circular_no_root"] += 1
        elif not roots:
            ind_status = "unknown_derivation"
            reasons.append("unknown_derivation")
            penalty_counts["unknown_derivation"] += 1
        else:
            ind_status = "resolved"

        is_qualifying = not reasons
        if is_qualifying:
            qualifying.append({**it, "resolved_roots": roots, "independence_status": ind_status})

        item_trace.append({
            "item_id": iid,
            "source_label": it["source_label"],
            "aspect": it["aspect"],
            "stance": it["stance"],
            "derivation_input_state": it["derivation_input_state"],
            "derivation_relation": it["derivation_relation"],
            "timestamp_input_state": it["timestamp_input_state"],
            "freshness_status": it["freshness_status"],
            "capture_sha256": it["capture_sha256"],
            "envelope_verified": it["envelope_verified"],
            "independence_status": ind_status,
            "resolved_roots": roots,
            "cycle_ids": graph_info["node_to_cycles"].get(iid, []),
            "qualifies_for_scoring": is_qualifying,
            "exclusion_reasons": reasons,
        })

    # Union-Find collapse over qualifying items sharing any root OR identical capture_sha256
    nq = len(qualifying)
    parent = list(range(nq))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    by_key: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, qit in enumerate(qualifying):
        for r in qit["resolved_roots"]:
            by_key[("root", r)].append(idx)
        if qit["capture_sha256"]:
            by_key[("sha256", qit["capture_sha256"])].append(idx)

    for _k, idxs in sorted(by_key.items()):
        if len(idxs) >= 2:
            anchor = idxs[0]
            for other in idxs[1:]:
                _union(anchor, other)

    comp_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for idx, qit in enumerate(qualifying):
        comp_map[_find(idx)].append(qit)

    units: list[dict[str, Any]] = []
    consistent_units = 0
    inconsistent_units = 0
    neutral_units = 0
    conflicted_units = 0
    total_r = 0.0
    total_s_raw = 0.0

    for _root_idx, members in sorted(comp_map.items(), key=lambda kv: sorted(m["item_id"] for m in kv[1])):
        member_ids = sorted(m["item_id"] for m in members)
        shared_roots = sorted({r for m in members for r in m["resolved_roots"]})
        sup_n = sum(1 for m in members if m["stance"] == "supports")
        con_n = sum(1 for m in members if m["stance"] == "contradicts")
        neu_n = sum(1 for m in members if m["stance"] == "neutral")
        internal_conflict = False
        if sup_n > 0 and con_n == 0:
            unit_stance = "supports"
            unit_r = 1.0
            unit_s_raw = 0.0
            consistent_units += 1
        elif con_n > 0 and sup_n == 0:
            unit_stance = "contradicts"
            unit_r = 0.0
            unit_s_raw = 1.0
            inconsistent_units += 1
        elif sup_n > 0 and con_n > 0:
            unit_stance = "conflicted"
            denom_sc = float(sup_n + con_n)
            unit_r = sup_n / denom_sc
            unit_s_raw = con_n / denom_sc
            conflicted_units += 1
            inconsistent_units += 1
            internal_conflict = True
        else:
            unit_stance = "neutral"
            unit_r = 0.0
            unit_s_raw = 0.0
            neutral_units += 1

        total_r += unit_r
        total_s_raw += unit_s_raw
        unit_id = f"unit:{sha256_hex(','.join(member_ids))[:12]}"
        units.append({
            "unit_id": unit_id,
            "member_item_ids": member_ids,
            "raw_item_count": len(members),
            "effective_weight": 1.0,
            "shared_roots": shared_roots,
            "supports_count": sup_n,
            "contradicts_count": con_n,
            "neutral_count": neu_n,
            "unit_stance": unit_stance,
            "unit_r": round(unit_r, 6),
            "unit_s_raw": round(unit_s_raw, 6),
            "internal_unit_conflict": internal_conflict,
        })

    # Epistemic uncertainty weight (no silent fixed u=0.40)
    non_qualifying_item_count = sum(1 for tr in item_trace if not tr["qualifies_for_scoring"])
    cycle_penalty = graph_info["cycle_count"]
    u_extra = float(non_qualifying_item_count + cycle_penalty + conflicted_units)
    w_eff = float(prior_weight_W) + u_extra
    s_weighted = float(disconfirmation_weight) * total_s_raw
    denominator = total_r + s_weighted + w_eff

    if total_r == 0.0 and s_weighted == 0.0:
        opinion = vacuous(
            a=base_rate,
            W=w_eff,
            claim_type=claim_type,
            independence_mode="derivation_graph_collapsed",
        )
    else:
        opinion = from_evidence(
            total_r,
            s_weighted,
            a=base_rate,
            W=w_eff,
            claim_type=claim_type,
            independence_mode="derivation_graph_collapsed",
        )

    gate, verdict = _gate_corroboration(opinion, gate_thresholds, unknown_keys=unknown_keys)
    u_basis = {
        "assumed_fixed_u": False,
        "kind": "derived_from_prior_and_epistemic_penalties",
        "prior_weight_W": round(float(prior_weight_W), 6),
        "epistemic_uncertainty_weight": round(u_extra, 6),
        "effective_W": round(w_eff, 6),
        "denominator": round(denominator, 6),
        "formula": "u = (prior_weight_W + epistemic_uncertainty_weight) / (R + disconfirmation_weight * S_raw + prior_weight_W + epistemic_uncertainty_weight)",
        "components": {
            "non_qualifying_items": non_qualifying_item_count,
            "circular_derivation_cycles": cycle_penalty,
            "conflicted_units": conflicted_units,
            "penalty_tallies": penalty_counts,
        },
    }

    scoring_breakdown = {
        "R": round(total_r, 6),
        "S_raw": round(total_s_raw, 6),
        "disconfirmation_weight": round(float(disconfirmation_weight), 6),
        "S": round(s_weighted, 6),
        "prior_weight_W": round(float(prior_weight_W), 6),
        "epistemic_uncertainty_weight": round(u_extra, 6),
        "effective_W": round(w_eff, 6),
        "base_rate": round(float(base_rate), 6),
    }

    return {
        "raw_evidence_count": len(items),
        "qualifying_evidence_count": len(qualifying),
        "effective_independent_units": len(units),
        "consistent_independent_units": consistent_units,
        "inconsistent_independent_units": inconsistent_units,
        "neutral_independent_units": neutral_units,
        "conflicted_independent_units": conflicted_units,
        "opinion": opinion.to_dict(),
        "confidence_interval": opinion.to_dict()["interval"],
        "gate": gate,
        "gate_verdict": gate["decision"],
        "corroboration_verdict": verdict,
        "u_basis": u_basis,
        "scoring_breakdown": scoring_breakdown,
        "independent_units": units,
        "derivation_graph": {
            "cycle_count": graph_info["cycle_count"],
            "cycles": graph_info["cycles"],
            "self_citations": graph_info["self_citations"],
            "pure_cycle_items": graph_info["pure_cycle_items"],
            "rooted_cycle_items": graph_info["rooted_cycle_items"],
        },
        "identity_candidates": identity_candidates,
        "item_trace": item_trace,
        "total_contradicting_items": sum(1 for it in items if it["stance"] == "contradicts"),
        "u_extra": u_extra,
    }


# ---------------------------------------------------------------------------
# Main public API
# ---------------------------------------------------------------------------


def evaluate_corroboration(
    manifest: dict[str, Any],
    *,
    now_utc: str | None = None,
    manifest_dir: Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Evaluate independence-aware corroboration for a claim manifest into a sealed ``osint_core.envelope/1``."""
    b = budgets or Budgets()
    if not isinstance(manifest, dict):
        raise TargetFailure(
            "malformed",
            "Corroboration manifest must be a JSON object",
            operation="evaluate_corroboration",
            format="corroboration_input",
        )

    unknown_keys: list[str] = []
    _record_unknown_keys(manifest, ALLOWED_MANIFEST_KEYS, "", unknown_keys)

    schema = manifest.get("schema")
    if schema is not None and schema != CORROBORATION_INPUT_SCHEMA:
        raise TargetFailure(
            "unsupported",
            f"Unsupported corroboration input schema {schema!r} (expected {CORROBORATION_INPUT_SCHEMA!r})",
            operation="evaluate_corroboration",
            field="schema",
            format="corroboration_input",
        )

    raw_case_id = manifest.get("case_id")
    if raw_case_id is None or not isinstance(raw_case_id, str) or not raw_case_id.strip():
        raise TargetFailure(
            "malformed",
            "Field 'case_id' must be a non-empty string",
            operation="evaluate_corroboration",
            field="case_id",
            format="corroboration_input",
        )
    case_id = raw_case_id.strip()

    # Validate claim (missing, null, or empty -> fail closed)
    if "claim" not in manifest or manifest["claim"] is None:
        raise TargetFailure(
            "malformed",
            "Missing or null required 'claim' object",
            operation="evaluate_corroboration",
            field="claim",
            format="corroboration_input",
        )
    raw_claim = manifest["claim"]
    if not isinstance(raw_claim, dict):
        raise TargetFailure(
            "malformed",
            f"Field 'claim' must be an object, got {type(raw_claim).__name__}",
            operation="evaluate_corroboration",
            field="claim",
            format="corroboration_input",
        )
    _record_unknown_keys(raw_claim, ALLOWED_CLAIM_KEYS, "claim", unknown_keys)
    claim_id = raw_claim.get("claim_id")
    statement = raw_claim.get("statement")
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise TargetFailure(
            "malformed",
            "Field 'claim.claim_id' must be a non-empty string",
            operation="evaluate_corroboration",
            field="claim.claim_id",
            format="corroboration_input",
        )
    if not isinstance(statement, str) or not statement.strip():
        raise TargetFailure(
            "malformed",
            "Field 'claim.statement' must be a non-empty string",
            operation="evaluate_corroboration",
            field="claim.statement",
            format="corroboration_input",
        )
    claim_kind_raw = raw_claim.get("claim_kind", "fact")
    if not isinstance(claim_kind_raw, str) or claim_kind_raw not in VALID_CLAIM_KINDS:
        raise TargetFailure(
            "malformed",
            f"Field 'claim.claim_kind' must be one of {sorted(VALID_CLAIM_KINDS)}, got {claim_kind_raw!r}",
            operation="evaluate_corroboration",
            field="claim.claim_kind",
            format="corroboration_input",
        )
    claim_norm: dict[str, Any] = {
        "claim_id": claim_id.strip(),
        "statement": statement.strip(),
        "claim_kind": claim_kind_raw,
        "subject": raw_claim["subject"].strip() if isinstance(raw_claim.get("subject"), str) and raw_claim["subject"].strip() else None,
        "predicate": raw_claim["predicate"].strip() if isinstance(raw_claim.get("predicate"), str) and raw_claim["predicate"].strip() else None,
        "object": raw_claim["object"].strip() if isinstance(raw_claim.get("object"), str) and raw_claim["object"].strip() else None,
    }
    suspicious_content: list[dict[str, Any]] = []
    for cfield in ("statement", "subject", "predicate", "object"):
        if claim_norm[cfield]:
            _scan_suspicious_text(claim_norm[cfield], f"claim.{cfield}", suspicious_content)

    # Optional separate identity_claim
    identity_claim_norm: dict[str, Any] | None = None
    if "identity_claim" in manifest and manifest["identity_claim"] is not None:
        raw_ic = manifest["identity_claim"]
        if not isinstance(raw_ic, dict):
            raise TargetFailure(
                "malformed",
                "Field 'identity_claim' must be an object when present",
                operation="evaluate_corroboration",
                field="identity_claim",
                format="corroboration_input",
            )
        _record_unknown_keys(raw_ic, ALLOWED_IDENTITY_CLAIM_KEYS, "identity_claim", unknown_keys)
        ic_id = raw_ic.get("claim_id")
        ic_stmt = raw_ic.get("statement")
        if not isinstance(ic_id, str) or not ic_id.strip() or not isinstance(ic_stmt, str) or not ic_stmt.strip():
            raise TargetFailure(
                "malformed",
                "Fields 'identity_claim.claim_id' and 'identity_claim.statement' must be non-empty strings",
                operation="evaluate_corroboration",
                field="identity_claim",
                format="corroboration_input",
            )
        identity_claim_norm = {
            "claim_id": ic_id.strip(),
            "statement": ic_stmt.strip(),
            "subject": raw_ic["subject"].strip() if isinstance(raw_ic.get("subject"), str) and raw_ic["subject"].strip() else None,
            "candidate_name": raw_ic["candidate_name"].strip() if isinstance(raw_ic.get("candidate_name"), str) and raw_ic["candidate_name"].strip() else None,
        }
        for icfield in ("statement", "subject", "candidate_name"):
            if identity_claim_norm[icfield]:
                _scan_suspicious_text(identity_claim_norm[icfield], f"identity_claim.{icfield}", suspicious_content)

    # Evidence list: missing or null rejected; empty [] yields vacuous unknown opinion
    if "evidence" not in manifest:
        raise TargetFailure(
            "malformed",
            "Missing required 'evidence' list",
            operation="evaluate_corroboration",
            field="evidence",
            format="corroboration_input",
        )
    raw_evidence = manifest["evidence"]
    if raw_evidence is None:
        raise TargetFailure(
            "malformed",
            "Field 'evidence' must be a list, not null",
            operation="evaluate_corroboration",
            field="evidence",
            format="corroboration_input",
        )
    if not isinstance(raw_evidence, list):
        raise TargetFailure(
            "malformed",
            f"Field 'evidence' must be a list, got {type(raw_evidence).__name__}",
            operation="evaluate_corroboration",
            field="evidence",
            format="corroboration_input",
        )
    evidence_input_state = "empty" if len(raw_evidence) == 0 else "present"

    # Numeric parameters (strict, no coercion, no NaN/Inf/negatives, floored to prevent weakening)
    disconfirmation_weight = _require_finite_float(
        manifest["disconfirmation_weight"] if "disconfirmation_weight" in manifest else DEFAULT_DISCONFIRMATION_WEIGHT,
        "disconfirmation_weight",
        min_val=MIN_DISCONFIRMATION_WEIGHT,
    )
    prior_weight_W = _require_finite_float(
        manifest["prior_weight_W"] if "prior_weight_W" in manifest else DEFAULT_PRIOR_WEIGHT_W,
        "prior_weight_W",
        min_val=MIN_PRIOR_WEIGHT_W,
    )
    base_rate = _require_finite_float(
        manifest["base_rate"] if "base_rate" in manifest else DEFAULT_BASE_RATE,
        "base_rate",
        min_val=0.0,
        max_val=1.0,
    )
    freshness_ttl_seconds = _require_finite_float(
        manifest["freshness_ttl_seconds"] if "freshness_ttl_seconds" in manifest else DEFAULT_FRESHNESS_TTL_SECONDS,
        "freshness_ttl_seconds",
        strictly_positive=True,
    )

    # Evaluation timestamp
    if now_utc is not None:
        as_of_dt = _parse_iso_utc(now_utc, "now_utc")
        as_of_str = now_utc
    elif "as_of_utc" in manifest and manifest["as_of_utc"] is not None:
        as_of_dt = _parse_iso_utc(manifest["as_of_utc"], "as_of_utc")
        as_of_str = str(manifest["as_of_utc"]).strip()
    else:
        as_of_str = utc_now_iso()
        as_of_dt = _parse_iso_utc(as_of_str, "as_of_utc")

    # Gate thresholds
    gate_thresholds = dict(DEFAULT_GATE_THRESHOLDS)
    if "gate_thresholds" in manifest and manifest["gate_thresholds"] is not None:
        raw_gt = manifest["gate_thresholds"]
        if not isinstance(raw_gt, dict):
            raise TargetFailure(
                "malformed",
                "Field 'gate_thresholds' must be an object",
                operation="evaluate_corroboration",
                field="gate_thresholds",
                format="corroboration_input",
            )
        _record_unknown_keys(raw_gt, ALLOWED_GATE_KEYS, "gate_thresholds", unknown_keys)
        if "b_min" in raw_gt and raw_gt["b_min"] is not None:
            gate_thresholds["b_min"] = _require_finite_float(
                raw_gt["b_min"], "gate_thresholds.b_min", min_val=MIN_GATE_B_MIN, max_val=1.0
            )
        if "u_max" in raw_gt and raw_gt["u_max"] is not None:
            gate_thresholds["u_max"] = _require_finite_float(
                raw_gt["u_max"], "gate_thresholds.u_max", min_val=0.0, max_val=MAX_GATE_U_MAX
            )
        if "p_max" in raw_gt and raw_gt["p_max"] is not None:
            gate_thresholds["p_max"] = _require_finite_float(
                raw_gt["p_max"], "gate_thresholds.p_max", min_val=0.0, max_val=MAX_GATE_P_MAX
            )
        if "n_min" in raw_gt:
            if raw_gt["n_min"] is None:
                gate_thresholds["n_min"] = None
            else:
                gate_thresholds["n_min"] = _require_finite_float(raw_gt["n_min"], "gate_thresholds.n_min", min_val=0.0)

    # Coverage declaration (default unknown — never claim absence silently)
    coverage_explicit = False
    search_space_complete = False
    cov_basis = "coverage_omitted"
    cov_decl = CoverageDeclaration(scope="records", status="unknown", truncated=False, omitted_count=0)
    if "coverage" in manifest and manifest["coverage"] is not None:
        raw_cov = manifest["coverage"]
        if not isinstance(raw_cov, dict):
            raise TargetFailure(
                "malformed",
                "Field 'coverage' must be an object",
                operation="evaluate_corroboration",
                field="coverage",
                format="corroboration_input",
            )
        coverage_explicit = True
        _record_unknown_keys(raw_cov, ALLOWED_COVERAGE_KEYS, "coverage", unknown_keys)
        cov_status = raw_cov.get("status", "unknown")
        if not isinstance(cov_status, str) or cov_status not in VALID_COVERAGE_INPUT_STATUSES:
            raise TargetFailure(
                "malformed",
                f"Field 'coverage.status' must be one of {sorted(VALID_COVERAGE_INPUT_STATUSES)}, got {cov_status!r}",
                operation="evaluate_corroboration",
                field="coverage.status",
                format="corroboration_input",
            )
        cov_scope = str(raw_cov.get("scope", "records"))
        if cov_scope not in {"root", "records", "timeline", "headers", "metadata", "indicators", "archive"}:
            raise TargetFailure(
                "malformed",
                f"Invalid coverage.scope {cov_scope!r}",
                operation="evaluate_corroboration",
                field="coverage.scope",
                format="corroboration_input",
            )
        cov_truncated = _require_strict_bool(raw_cov["truncated"], "coverage.truncated") if "truncated" in raw_cov else False
        cov_omitted = _require_strict_int(raw_cov["omitted_count"], "coverage.omitted_count", min_val=0) if "omitted_count" in raw_cov else 0
        search_space_complete = (
            _require_strict_bool(raw_cov["search_space_complete"], "coverage.search_space_complete")
            if "search_space_complete" in raw_cov
            else False
        )
        cov_basis = str(raw_cov.get("basis") or "declared")
        cov_decl = CoverageDeclaration(
            scope=cov_scope,
            status=cov_status,
            truncated=cov_truncated,
            omitted_count=cov_omitted,
        )

    # Parse, validate, and verify every evidence item
    default_aspect = "link" if claim_kind_raw in {"link", "composite"} else ("identity" if claim_kind_raw == "identity" else "claim")
    seen_item_ids: set[str] = set()
    parsed_items: list[dict[str, Any]] = []

    for idx, raw_item in enumerate(raw_evidence[: b.max_records]):
        prefix = f"evidence[{idx}]"
        if not isinstance(raw_item, dict):
            raise TargetFailure(
                "malformed",
                f"{prefix} must be an object, got {type(raw_item).__name__}",
                operation="evaluate_corroboration",
                field=prefix,
                format="corroboration_input",
            )
        item_extras = _record_unknown_keys(raw_item, ALLOWED_ITEM_KEYS, prefix, unknown_keys)
        stance_typos = [k for k in item_extras if _is_stance_typo(k)]
        deriv_typos = [k for k in item_extras if _is_derivation_typo(k)]

        raw_iid = raw_item.get("item_id")
        if not isinstance(raw_iid, str) or not raw_iid.strip():
            raise TargetFailure(
                "malformed",
                f"{prefix}.item_id must be a non-empty string",
                operation="evaluate_corroboration",
                field=f"{prefix}.item_id",
                format="corroboration_input",
            )
        iid = raw_iid.strip()
        if iid in seen_item_ids:
            raise TargetFailure(
                "conflict",
                f"Duplicate evidence item_id {iid!r}",
                operation="evaluate_corroboration",
                field=f"{prefix}.item_id",
            )
        seen_item_ids.add(iid)

        # Verify integrity (item_seal, capture_sha256, embedded envelope)
        norm_sha, unhashed_capture, env_verified = _verify_item_integrity(
            raw_item, idx, manifest_dir=manifest_dir, budgets=b
        )

        # Strict stance enum check (never vanish into neutral!)
        if "stance" not in raw_item:
            extra_hint = f" (unknown keys on item: {item_extras})" if item_extras else ""
            raise TargetFailure(
                "malformed",
                f"{prefix} missing required 'stance' field{extra_hint}",
                operation="evaluate_corroboration",
                field=f"{prefix}.stance",
                format="corroboration_input",
            )
        raw_stance = raw_item["stance"]
        if not isinstance(raw_stance, str) or raw_stance not in VALID_STANCES:
            raise TargetFailure(
                "malformed",
                f"{prefix}.stance must be strictly one of {sorted(VALID_STANCES)}, got {raw_stance!r}",
                operation="evaluate_corroboration",
                field=f"{prefix}.stance",
                format="corroboration_input",
            )

        # Reject invalid numeric fields if provided (never coerce or ignore NaN/Inf/neg/out-of-range)
        if "weight" in raw_item and raw_item["weight"] is not None:
            _require_finite_float(raw_item["weight"], f"{prefix}.weight", strictly_positive=True)
        if "reliability" in raw_item and raw_item["reliability"] is not None:
            _require_finite_float(raw_item["reliability"], f"{prefix}.reliability", min_val=0.0, max_val=1.0)

        # Strict boolean flag validation
        name_match_only = False
        if "name_match_only" in raw_item:
            name_match_only = _require_strict_bool(raw_item["name_match_only"], f"{prefix}.name_match_only")

        # Aspect
        raw_aspect = raw_item.get("aspect", default_aspect)
        if not isinstance(raw_aspect, str) or raw_aspect not in VALID_ASPECTS:
            raise TargetFailure(
                "malformed",
                f"{prefix}.aspect must be one of {sorted(VALID_ASPECTS)}, got {raw_aspect!r}",
                operation="evaluate_corroboration",
                field=f"{prefix}.aspect",
                format="corroboration_input",
            )

        # Identity basis
        raw_id_basis = raw_item.get("identity_basis", "unknown" if raw_aspect == "identity" else None)
        if raw_id_basis is not None:
            if not isinstance(raw_id_basis, str) or raw_id_basis not in VALID_IDENTITY_BASES:
                raise TargetFailure(
                    "malformed",
                    f"{prefix}.identity_basis must be one of {sorted(VALID_IDENTITY_BASES)}, got {raw_id_basis!r}",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.identity_basis",
                    format="corroboration_input",
                )
        is_name_match_candidate = bool(name_match_only or raw_id_basis == "name_match")

        # Source label & attribution check
        raw_src = raw_item.get("source_label")
        if raw_src is None:
            src_label = ""
            src_norm = ""
            anon_source = True
        elif not isinstance(raw_src, str):
            raise TargetFailure(
                "malformed",
                f"{prefix}.source_label must be a string, got {type(raw_src).__name__}",
                operation="evaluate_corroboration",
                field=f"{prefix}.source_label",
                format="corroboration_input",
            )
        else:
            src_label = raw_src.strip()
            src_norm = src_label.lower()
            anon_source = src_norm in ANONYMOUS_SOURCE_LABELS

        # Timestamp & freshness check (missing vs null vs empty vs stale vs future vs current)
        if "timestamp_utc" not in raw_item:
            ts_input_state = "missing"
            freshness_status = "undated"
        elif raw_item["timestamp_utc"] is None:
            ts_input_state = "null"
            freshness_status = "undated"
        elif isinstance(raw_item["timestamp_utc"], str) and not raw_item["timestamp_utc"].strip():
            ts_input_state = "empty"
            freshness_status = "undated"
        else:
            ts_input_state = "present"
            item_dt = _parse_iso_utc(raw_item["timestamp_utc"], f"{prefix}.timestamp_utc")
            age_s = (as_of_dt - item_dt).total_seconds()
            if age_s < 0.0:
                freshness_status = "future"
            elif age_s > freshness_ttl_seconds:
                freshness_status = "stale"
            else:
                freshness_status = "current"

        # Derivation parsing (missing vs null vs empty vs unknown vs typo'd)
        deriv_relation = "unknown"
        deriv_origin_id: str | None = None
        deriv_parents: list[str] = []
        deriv_unknown = False
        deriv_nested_extras: list[str] = []

        if "derivation" not in raw_item:
            deriv_input_state = "missing"
            deriv_unknown = True
        elif raw_item["derivation"] is None:
            deriv_input_state = "null"
            deriv_unknown = True
        elif not isinstance(raw_item["derivation"], dict):
            raise TargetFailure(
                "malformed",
                f"{prefix}.derivation must be an object or null, got {type(raw_item['derivation']).__name__}",
                operation="evaluate_corroboration",
                field=f"{prefix}.derivation",
                format="corroboration_input",
            )
        elif len(raw_item["derivation"]) == 0:
            deriv_input_state = "empty"
            deriv_unknown = True
        else:
            deriv_input_state = "present"
            raw_deriv = raw_item["derivation"]
            deriv_nested_extras = _record_unknown_keys(
                raw_deriv, ALLOWED_DERIVATION_KEYS, f"{prefix}.derivation", unknown_keys
            )
            raw_rel = raw_deriv.get("relation")
            if raw_rel is None:
                deriv_relation = "unknown"
                deriv_unknown = True
            elif not isinstance(raw_rel, str) or raw_rel not in VALID_DERIVATION_RELATIONS:
                raise TargetFailure(
                    "malformed",
                    f"{prefix}.derivation.relation must be one of {sorted(VALID_DERIVATION_RELATIONS)}, got {raw_rel!r}",
                    operation="evaluate_corroboration",
                    field=f"{prefix}.derivation.relation",
                    format="corroboration_input",
                )
            else:
                deriv_relation = raw_rel

            raw_oid = raw_deriv.get("origin_id")
            if raw_oid is not None:
                if not isinstance(raw_oid, str):
                    raise TargetFailure(
                        "malformed",
                        f"{prefix}.derivation.origin_id must be a string",
                        operation="evaluate_corroboration",
                        field=f"{prefix}.derivation.origin_id",
                        format="corroboration_input",
                    )
                if raw_oid.strip():
                    deriv_origin_id = raw_oid.strip()

            raw_tgt = raw_deriv.get("target_item_id")
            if raw_tgt is not None:
                if not isinstance(raw_tgt, str):
                    raise TargetFailure(
                        "malformed",
                        f"{prefix}.derivation.target_item_id must be a string",
                        operation="evaluate_corroboration",
                        field=f"{prefix}.derivation.target_item_id",
                        format="corroboration_input",
                    )
                if raw_tgt.strip():
                    deriv_parents.append(raw_tgt.strip())

            for list_key in ("parents", "chain"):
                if list_key in raw_deriv and raw_deriv[list_key] is not None:
                    lst = raw_deriv[list_key]
                    if not isinstance(lst, list) or any(not isinstance(x, str) for x in lst):
                        raise TargetFailure(
                            "malformed",
                            f"{prefix}.derivation.{list_key} must be a list of strings",
                            operation="evaluate_corroboration",
                            field=f"{prefix}.derivation.{list_key}",
                            format="corroboration_input",
                        )
                    for ref in lst:
                        if ref.strip():
                            deriv_parents.append(ref.strip())

            if deriv_origin_id and deriv_relation in {"cites", "syndicates", "derived_from"}:
                deriv_parents.append(deriv_origin_id)
            deriv_parents = sorted(set(deriv_parents))

            if deriv_relation == "unknown":
                deriv_unknown = True
            elif deriv_relation in {"cites", "syndicates", "derived_from"} and not deriv_parents:
                deriv_unknown = True
            if deriv_nested_extras:
                deriv_unknown = True

        if deriv_typos:
            deriv_unknown = True

        # Scan evidence strings as inert data
        if src_label:
            _scan_suspicious_text(src_label, f"{prefix}.source_label", suspicious_content)
        if isinstance(raw_item.get("excerpt"), str):
            _scan_suspicious_text(raw_item["excerpt"], f"{prefix}.excerpt", suspicious_content)
        if isinstance(raw_item.get("capture_content"), str):
            _scan_suspicious_text(raw_item["capture_content"], f"{prefix}.capture_content", suspicious_content)
        if deriv_origin_id:
            _scan_suspicious_text(deriv_origin_id, f"{prefix}.derivation.origin_id", suspicious_content)

        parsed_items.append({
            "item_id": iid,
            "source_label": src_label,
            "source_label_norm": src_norm,
            "anonymous_source": anon_source,
            "stance": raw_stance,
            "aspect": raw_aspect,
            "identity_basis": raw_id_basis or "unknown",
            "is_name_match_candidate": is_name_match_candidate,
            "derivation_input_state": deriv_input_state,
            "derivation_relation": deriv_relation,
            "derivation_origin_id": deriv_origin_id,
            "derivation_parents": deriv_parents,
            "derivation_unknown": deriv_unknown,
            "timestamp_input_state": ts_input_state,
            "freshness_status": freshness_status,
            "capture_sha256": norm_sha,
            "unhashed_capture": unhashed_capture,
            "envelope_verified": env_verified,
            "quarantined_unknown_key": bool(stance_typos),
        })

    # Budget truncation honesty
    truncated_by_budget = len(raw_evidence) > b.max_records
    if truncated_by_budget:
        omitted = cov_decl.omitted_count + (len(raw_evidence) - b.max_records)
        cov_decl = CoverageDeclaration.partial(omitted_count=omitted, scope=cov_decl.scope, truncated=True)

    # Collect unknown keys before scoring so unknown keys block both claim and identity gates
    unknown_keys_sorted = sorted(set(unknown_keys))

    # Strictly separate claim/link bucket vs identity bucket
    claim_items = [it for it in parsed_items if it["aspect"] != "identity"]
    identity_items = [it for it in parsed_items if it["aspect"] == "identity"]

    claim_type = "corroborated_link" if claim_kind_raw in {"link", "composite"} else "corroborated_claim"
    claim_scored = _score_bucket(
        items=claim_items,
        claim_type=claim_type,
        disconfirmation_weight=disconfirmation_weight,
        prior_weight_W=prior_weight_W,
        base_rate=base_rate,
        gate_thresholds=gate_thresholds,
        unknown_keys=unknown_keys_sorted,
    )

    identity_assessment: dict[str, Any] | None = None
    if identity_claim_norm is not None or identity_items:
        id_scored = _score_bucket(
            items=identity_items,
            claim_type="entity_identity",
            disconfirmation_weight=disconfirmation_weight,
            prior_weight_W=prior_weight_W,
            base_rate=base_rate,
            gate_thresholds=gate_thresholds,
            unknown_keys=unknown_keys_sorted,
        )
        identity_assessment = {
            "identity_claim": identity_claim_norm,
            "separate_from_claim_link": True,
            "raw_evidence_count": id_scored["raw_evidence_count"],
            "effective_independent_units": id_scored["effective_independent_units"],
            "consistent_independent_units": id_scored["consistent_independent_units"],
            "inconsistent_independent_units": id_scored["inconsistent_independent_units"],
            "neutral_independent_units": id_scored["neutral_independent_units"],
            "identity_opinion": id_scored["opinion"],
            "confidence_interval": id_scored["confidence_interval"],
            "gate": id_scored["gate"],
            "gate_verdict": id_scored["gate_verdict"],
            "corroboration_verdict": id_scored["corroboration_verdict"],
            "u_basis": id_scored["u_basis"],
            "scoring_breakdown": id_scored["scoring_breakdown"],
            "independent_units": id_scored["independent_units"],
            "derivation_graph": id_scored["derivation_graph"],
            "identity_candidates": id_scored["identity_candidates"],
            "item_trace": id_scored["item_trace"],
        }

    # Absence honesty
    total_contradicting_items = claim_scored["total_contradicting_items"]
    absence_claimable = bool(
        coverage_explicit
        and cov_decl.absence_claimable
        and search_space_complete
        and not unknown_keys_sorted
        and claim_scored["u_extra"] == 0.0
    )
    contradiction_absence_claimable = bool(
        absence_claimable
        and claim_scored["inconsistent_independent_units"] == 0
        and total_contradicting_items == 0
    )

    exec_detected = any(h["category"] == "exec_pattern" for h in suspicious_content)
    prompt_detected = any(h["category"] == "prompt_override" for h in suspicious_content)

    # Assemble canonical facet payload
    data: dict[str, Any] = {
        "schema": CORROBORATION_FACET_SCHEMA,
        "case_id": case_id,
        "claim": claim_norm,
        "as_of_utc": as_of_str,
        "freshness_ttl_seconds": freshness_ttl_seconds,
        "evidence_input_state": evidence_input_state,
        "raw_evidence_count": claim_scored["raw_evidence_count"],
        "qualifying_evidence_count": claim_scored["qualifying_evidence_count"],
        "effective_independent_units": claim_scored["effective_independent_units"],
        "consistent_independent_units": claim_scored["consistent_independent_units"],
        "inconsistent_independent_units": claim_scored["inconsistent_independent_units"],
        "neutral_independent_units": claim_scored["neutral_independent_units"],
        "conflicted_independent_units": claim_scored["conflicted_independent_units"],
        "claim_opinion": claim_scored["opinion"],
        "confidence_interval": claim_scored["confidence_interval"],
        "gate": claim_scored["gate"],
        "gate_verdict": claim_scored["gate_verdict"],
        "corroboration_verdict": claim_scored["corroboration_verdict"],
        "u_basis": claim_scored["u_basis"],
        "scoring_breakdown": claim_scored["scoring_breakdown"],
        "independent_units": claim_scored["independent_units"],
        "derivation_graph": claim_scored["derivation_graph"],
        "item_trace": claim_scored["item_trace"],
        "identity_candidates": claim_scored["identity_candidates"],
        "identity_assessment": identity_assessment,
        "coverage": {
            **cov_decl.to_dict(),
            "explicit": coverage_explicit,
            "search_space_complete": search_space_complete,
            "basis": cov_basis,
            "absence_claimable": absence_claimable,
            "contradiction_absence_claimable": contradiction_absence_claimable,
        },
        "absence_claimable": absence_claimable,
        "contradiction_absence_claimable": contradiction_absence_claimable,
        "unknown_keys": unknown_keys_sorted,
        "suspicious_content": suspicious_content,
        "exec_pattern_detected": exec_detected,
        "prompt_injection_detected": prompt_detected,
        "limitations": list(CORROBORATION_LIMITATIONS),
    }
    if claim_kind_raw in {"link", "composite"}:
        data["link_opinion"] = claim_scored["opinion"]

    data_bytes = canonical_json(data).encode("utf-8")
    artifact = make_artifact(
        f"<corroboration:{case_id}:{claim_norm['claim_id']}>",
        sha256_hex(data_bytes),
        len(data_bytes),
        CORROBORATION_DETECTED_KIND,
        (
            f"Corroboration for {claim_norm['claim_id']}: "
            f"{claim_scored['effective_independent_units']} independent unit(s) "
            f"from {claim_scored['raw_evidence_count']} item(s), "
            f"verdict={claim_scored['corroboration_verdict']} "
            f"interval={claim_scored['confidence_interval']}"
        ),
    )
    signatures = [
        make_signature(
            "corroboration_verdict",
            f"{claim_norm['claim_id']}:{claim_scored['corroboration_verdict']}",
            {
                "gate_decision": claim_scored["gate_verdict"],
                "effective_independent_units": claim_scored["effective_independent_units"],
                "raw_evidence_count": claim_scored["raw_evidence_count"],
                "interval": claim_scored["confidence_interval"],
                "u_basis_kind": claim_scored["u_basis"]["kind"],
                "absence_claimable": absence_claimable,
            },
        )
    ]
    if identity_assessment is not None:
        ic_ref = identity_claim_norm["claim_id"] if identity_claim_norm else f"{claim_norm['claim_id']}-ID"
        signatures.append(
            make_signature(
                "identity_corroboration_verdict",
                f"{ic_ref}:{identity_assessment['corroboration_verdict']}",
                {
                    "gate_decision": identity_assessment["gate_verdict"],
                    "effective_independent_units": identity_assessment["effective_independent_units"],
                    "candidate_count": len(identity_assessment["identity_candidates"]),
                    "interval": identity_assessment["confidence_interval"],
                },
            )
        )

    facet = make_facet(
        "corroboration",
        data,
        coverage=cov_decl,
        item_count=claim_scored["effective_independent_units"],
    )
    return build_envelope(
        artifact=artifact,
        facets={"corroboration": facet},
        signatures=signatures,
        tool="evaluate_corroboration",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(source_mode="offline_capture", fetched_at_utc=as_of_str),
        budgets=b,
    )


# ---------------------------------------------------------------------------
# Re-sealed envelope internal consistency verifier
# ---------------------------------------------------------------------------


def _assert_opinion_and_gate_consistent(
    label: str,
    op_dict: dict[str, Any],
    gate_dict: dict[str, Any],
    breakdown: dict[str, Any],
    u_basis: dict[str, Any],
    expected_claim_type: str | None = None,
    *,
    unknown_keys: Sequence[str] = (),
    recorded_gate_verdict: str | None = None,
    recorded_corroboration_verdict: str | None = None,
) -> None:
    if not isinstance(op_dict, dict) or not isinstance(gate_dict, dict) or not isinstance(breakdown, dict) or not isinstance(u_basis, dict):
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope missing required {label} scoring objects",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    try:
        recorded_op = Opinion.from_dict(op_dict)
    except (KeyError, TypeError, ValueError) as exc:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope has invalid {label} opinion: {exc}",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        ) from exc

    r_val = _require_finite_float(breakdown.get("R"), f"{label}.scoring_breakdown.R", min_val=0.0)
    s_raw = _require_finite_float(breakdown.get("S_raw"), f"{label}.scoring_breakdown.S_raw", min_val=0.0)
    dw = _require_finite_float(
        breakdown.get("disconfirmation_weight"),
        f"{label}.scoring_breakdown.disconfirmation_weight",
        min_val=MIN_DISCONFIRMATION_WEIGHT,
    )
    s_val = _require_finite_float(breakdown.get("S"), f"{label}.scoring_breakdown.S", min_val=0.0)
    w_prior = _require_finite_float(
        breakdown.get("prior_weight_W"),
        f"{label}.scoring_breakdown.prior_weight_W",
        min_val=MIN_PRIOR_WEIGHT_W,
    )
    u_extra = _require_finite_float(breakdown.get("epistemic_uncertainty_weight"), f"{label}.scoring_breakdown.epistemic_uncertainty_weight", min_val=0.0)
    w_eff = _require_finite_float(breakdown.get("effective_W"), f"{label}.scoring_breakdown.effective_W", min_val=MIN_PRIOR_WEIGHT_W)
    base_rate = _require_finite_float(breakdown.get("base_rate"), f"{label}.scoring_breakdown.base_rate", min_val=0.0, max_val=1.0)

    if abs(s_val - dw * s_raw) > 1e-4:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope inconsistent {label} S != disconfirmation_weight * S_raw",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    if abs(w_eff - (w_prior + u_extra)) > 1e-4:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope inconsistent {label} effective_W != prior_weight_W + epistemic_uncertainty_weight",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    if abs(u_basis.get("effective_W", -1.0) - w_eff) > 1e-4:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} u_basis.effective_W disagrees with scoring_breakdown",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )

    expected_op = (
        vacuous(a=base_rate, W=w_eff, claim_type=expected_claim_type or recorded_op.claim_type)
        if r_val == 0.0 and s_val == 0.0
        else from_evidence(r_val, s_val, a=base_rate, W=w_eff, claim_type=expected_claim_type or recorded_op.claim_type)
    )
    for comp in ("b", "d", "u", "a"):
        if abs(getattr(recorded_op, comp) - getattr(expected_op, comp)) > 1e-4:
            raise TargetFailure(
                "integrity",
                f"re-sealed corroboration envelope {label} opinion.{comp} disagrees with recomputed value",
                operation="verify_corroboration_envelope",
                integrity_check="corroboration_internal_consistency",
            )
    rec_iv = op_dict.get("interval")
    exp_iv = expected_op.to_dict()["interval"]
    if not isinstance(rec_iv, list) or len(rec_iv) != 2 or abs(rec_iv[0] - exp_iv[0]) > 1e-4 or abs(rec_iv[1] - exp_iv[1]) > 1e-4:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} interval disagrees with [b, b+u]",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )

    thresholds = gate_dict.get("thresholds")
    if not isinstance(thresholds, dict):
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} missing gate.thresholds",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    checked_thresholds = {
        "b_min": _require_finite_float(
            thresholds.get("b_min"), f"{label}.gate.thresholds.b_min", min_val=MIN_GATE_B_MIN, max_val=1.0
        ),
        "u_max": _require_finite_float(
            thresholds.get("u_max"), f"{label}.gate.thresholds.u_max", min_val=0.0, max_val=MAX_GATE_U_MAX
        ),
        "p_max": _require_finite_float(
            thresholds.get("p_max"), f"{label}.gate.thresholds.p_max", min_val=0.0, max_val=MAX_GATE_P_MAX
        ),
        "n_min": (
            None
            if thresholds.get("n_min") is None
            else _require_finite_float(thresholds.get("n_min"), f"{label}.gate.thresholds.n_min", min_val=0.0)
        ),
    }
    exp_gate, exp_verdict = _gate_corroboration(expected_op, checked_thresholds, unknown_keys=unknown_keys)
    if gate_dict.get("decision") != exp_gate["decision"]:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} gate.decision={gate_dict.get('decision')!r} != recomputed {exp_gate['decision']!r}",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    if bool(gate_dict.get("blocked_by_unknown_keys", False)) != exp_gate["blocked_by_unknown_keys"]:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} gate.blocked_by_unknown_keys disagrees with unknown_keys",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    if recorded_gate_verdict is not None and recorded_gate_verdict != exp_gate["decision"]:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} gate_verdict={recorded_gate_verdict!r} != recomputed {exp_gate['decision']!r}",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    if recorded_corroboration_verdict is not None and recorded_corroboration_verdict != exp_verdict:
        raise TargetFailure(
            "integrity",
            f"re-sealed corroboration envelope {label} corroboration_verdict={recorded_corroboration_verdict!r} != recomputed {exp_verdict!r}",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )


def verify_corroboration_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    """Verify both SHA-256 ``evidence_id`` AND internal corroboration math/gate consistency."""
    verify_envelope_integrity(envelope)
    facets = envelope.get("facets") or {}
    facet = facets.get("corroboration")
    if not isinstance(facet, dict) or not isinstance(facet.get("data"), dict):
        raise TargetFailure(
            "integrity",
            "Envelope missing 'corroboration' facet",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    data = facet["data"]
    art = envelope.get("artifact") or {}
    actual_data_sha = sha256_hex(canonical_json(data).encode("utf-8"))
    if str(art.get("sha256") or "").lower() != actual_data_sha:
        raise TargetFailure(
            "integrity",
            "re-sealed corroboration envelope artifact.sha256 disagrees with facet payload",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )

    uk = data.get("unknown_keys")
    if not isinstance(uk, list) or any(not isinstance(k, str) for k in uk):
        raise TargetFailure(
            "integrity",
            "re-sealed corroboration envelope has invalid unknown_keys list",
            operation="verify_corroboration_envelope",
            integrity_check="corroboration_internal_consistency",
        )
    _assert_opinion_and_gate_consistent(
        "claim",
        data.get("claim_opinion"),
        data.get("gate"),
        data.get("scoring_breakdown"),
        data.get("u_basis"),
        unknown_keys=uk,
        recorded_gate_verdict=data.get("gate_verdict"),
        recorded_corroboration_verdict=data.get("corroboration_verdict"),
    )
    if data.get("identity_assessment") is not None:
        id_a = data["identity_assessment"]
        _assert_opinion_and_gate_consistent(
            "identity",
            id_a.get("identity_opinion"),
            id_a.get("gate"),
            id_a.get("scoring_breakdown"),
            id_a.get("u_basis"),
            expected_claim_type="entity_identity",
            unknown_keys=uk,
            recorded_gate_verdict=id_a.get("gate_verdict"),
            recorded_corroboration_verdict=id_a.get("corroboration_verdict"),
        )
    return data


# ---------------------------------------------------------------------------
# End-to-end pipeline report
# ---------------------------------------------------------------------------


def run_corroboration_pipeline(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Load a corroboration manifest JSON, evaluate, verify seal, pack ``bundle/2``, and export ``kg_triples/1``."""
    b = budgets or Budgets()
    mp = Path(manifest_path).resolve()
    raw = bounded_read_bytes(mp, b.max_bytes, operation="corroboration_manifest_read")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure(
            "malformed",
            f"Invalid corroboration manifest JSON: {exc}",
            operation="run_corroboration_pipeline",
            path=mp,
            format="json",
        ) from exc

    env = evaluate_corroboration(manifest, now_utc=now_utc, manifest_dir=mp.parent, budgets=b)
    data = verify_corroboration_envelope(env)
    bundle = pack_case_bundle(
        [env],
        case_metadata={"case_id": data["case_id"], "claim_id": data["claim"]["claim_id"]},
        verify_integrity=True,
    )
    kg_triples = export_knowledge_graph_triples(env)

    report: dict[str, Any] = {
        "schema": CORROBORATION_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "claim_id": data["claim"]["claim_id"],
        "evidence_id": env["evidence_id"],
        "bundle_id": bundle["bundle_id"],
        "claim_opinion": data["claim_opinion"],
        "confidence_interval": data["confidence_interval"],
        "gate": data["gate"],
        "gate_verdict": data["gate_verdict"],
        "corroboration_verdict": data["corroboration_verdict"],
        "u_basis": data["u_basis"],
        "evidence_input_state": data["evidence_input_state"],
        "raw_evidence_count": data["raw_evidence_count"],
        "effective_independent_units": data["effective_independent_units"],
        "consistent_independent_units": data["consistent_independent_units"],
        "inconsistent_independent_units": data["inconsistent_independent_units"],
        "neutral_independent_units": data["neutral_independent_units"],
        "identity_assessment": data["identity_assessment"],
        "identity_candidates": data["identity_candidates"],
        "absence_claimable": data["absence_claimable"],
        "contradiction_absence_claimable": data["contradiction_absence_claimable"],
        "unknown_keys": data["unknown_keys"],
        "suspicious_content": data["suspicious_content"],
        "exec_pattern_detected": data["exec_pattern_detected"],
        "prompt_injection_detected": data["prompt_injection_detected"],
        "limitations": list(CORROBORATION_LIMITATIONS),
        "kg_triple_count": kg_triples["triple_count"],
        "envelope": env,
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
    return report
