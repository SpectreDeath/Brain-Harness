"""Pure-stdlib governed memory promotion, grove A/B CI gate, and demotion/rollback core.

Original stdlib implementation (zero new dependencies, zero code execution):
1. Captured memory -> promotion proposal for ``skill``, ``wiki``, or ``kg`` assets
   with fail-closed provenance, expiry, and contradiction checks (data parsed strictly
   as inert plain text/JSON, never executed).
2. Promotion gate implementing paired A/B evaluation on unseen held-out examples with
   leakage guard and two-sided Student-t confidence interval gated strictly on
   ``mean_delta > 0`` and ``ci_lower > min_lower_bound``.
3. Non-destructive bi-temporal demotion / rollback restoring the immutable prior asset
   revision snapshot.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hmac
import math
import re
from typing import Any, Sequence

from .envelope import (
    CoverageDeclaration,
    canonical_json,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import TargetFailure, utc_now_iso

PROMOTION_PROPOSAL_SCHEMA = "mem_core.memory_promotion_proposal/1"
PROMOTION_GATE_SCHEMA = "mem_core.memory_promotion_gate/1"
PROMOTION_STATE_SCHEMA = "mem_core.memory_promotion_state/1"

VALID_TARGET_KINDS = frozenset({"skill", "wiki", "kg"})
VALID_DEMOTION_REASONS = frozenset(
    {
        "regression",
        "post_ship_canary_drop",
        "expired",
        "contradicted",
        "provenance_revoked",
        "manual_demotion",
    }
)

MAX_TEXT_BYTES = 8192
MAX_ASSET_CONTENT_BYTES = 65536
MAX_HELD_OUT_EXAMPLES = 10_000

_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Patterns flagged for human review — NEVER executed or evaluated.
_SUSPICIOUS_EXEC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python_eval_exec", re.compile(r"\b(?:eval|exec|compile)\s*\(", re.IGNORECASE)),
    ("python_import", re.compile(r"\b__import__\s*\(", re.IGNORECASE)),
    ("subprocess_or_os_system", re.compile(r"\b(?:subprocess|os\.system|os\.popen|shutil\.rmtree)\b", re.IGNORECASE)),
    ("shell_command_subst", re.compile(r"\$\([^)]+\)|`[^`]+`")),
    ("html_script_tag", re.compile(r"<\s*script\b", re.IGNORECASE)),
    ("prompt_directive_override", re.compile(r"\bignore\s+(?:all\s+)?previous\s+instructions\b", re.IGNORECASE)),
)

_T_TABLE_TWO_SIDED: dict[float, dict[int, float]] = {
    0.90: {
        1: 6.3138, 2: 2.9200, 3: 2.3534, 4: 2.1318, 5: 2.0150,
        6: 1.9432, 7: 1.8946, 8: 1.8595, 9: 1.8331, 10: 1.8125,
        11: 1.7959, 12: 1.7823, 13: 1.7709, 14: 1.7613, 15: 1.7531,
        16: 1.7459, 17: 1.7396, 18: 1.7341, 19: 1.7291, 20: 1.7247,
        21: 1.7207, 22: 1.7171, 23: 1.7139, 24: 1.7109, 25: 1.7081,
        26: 1.7056, 27: 1.7033, 28: 1.7011, 29: 1.6991, 30: 1.6973,
    },
    0.95: {
        1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706,
        6: 2.4469, 7: 2.3646, 8: 2.3060, 9: 2.2622, 10: 2.2281,
        11: 2.2010, 12: 2.1788, 13: 2.1604, 14: 2.1448, 15: 2.1314,
        16: 2.1199, 17: 2.1098, 18: 2.1009, 19: 2.0930, 20: 2.0860,
        21: 2.0796, 22: 2.0739, 23: 2.0687, 24: 2.0639, 25: 2.0595,
        26: 2.0555, 27: 2.0518, 28: 2.0484, 29: 2.0452, 30: 2.0423,
    },
    0.99: {
        1: 63.6567, 2: 9.9248, 3: 5.8409, 4: 4.6041, 5: 4.0321,
        6: 3.7074, 7: 3.4995, 8: 3.3554, 9: 3.2498, 10: 3.1693,
        11: 3.1058, 12: 3.0545, 13: 3.0123, 14: 2.9768, 15: 2.9467,
        16: 2.9208, 17: 2.8982, 18: 2.8784, 19: 2.8609, 20: 2.8453,
        21: 2.8314, 22: 2.8188, 23: 2.8073, 24: 2.7969, 25: 2.7874,
        26: 2.7787, 27: 2.7707, 28: 2.7633, 29: 2.7564, 30: 2.7500,
    },
}
_Z_TWO_SIDED: dict[float, float] = {0.90: 1.6449, 0.95: 1.9600, 0.99: 2.5758}


def _validate_confidence_level(confidence_level: Any, *, operation: str) -> float:
    """Require an exact non-bool finite confidence level in {0.90, 0.95, 0.99}."""
    if isinstance(confidence_level, bool) or not isinstance(confidence_level, (int, float)):
        raise TargetFailure(
            "selection",
            f"confidence_level must be a numeric value in {sorted(_T_TABLE_TWO_SIDED)}, got {type(confidence_level).__name__}: {confidence_level!r}",
            operation=operation,
        )
    level = float(confidence_level)
    if not math.isfinite(level):
        raise TargetFailure(
            "selection",
            f"confidence_level must be finite and in {sorted(_T_TABLE_TWO_SIDED)}, got {confidence_level!r}",
            operation=operation,
        )
    for allowed in _T_TABLE_TWO_SIDED:
        if math.isclose(level, allowed, rel_tol=0.0, abs_tol=1e-9):
            return allowed
    raise TargetFailure(
        "selection",
        f"Unsupported confidence_level {confidence_level!r}; expected exact value in {sorted(_T_TABLE_TWO_SIDED)}",
        operation=operation,
    )


def _compute_record_seal(body: dict[str, Any], *, seal_key: str) -> str:
    payload = {k: v for k, v in body.items() if k != seal_key}
    return sha256_hex(canonical_json(payload))


def _verify_record_seal(body: dict[str, Any], *, seal_key: str, operation: str, label: str) -> None:
    seal = body.get(seal_key)
    if not isinstance(seal, str) or not seal:
        raise TargetFailure(
            "integrity",
            f"{label} missing required {seal_key}",
            operation=operation,
            integrity_check=seal_key,
        )
    expected = _compute_record_seal(body, seal_key=seal_key)
    if not hmac.compare_digest(seal, expected):
        raise TargetFailure(
            "integrity",
            f"{label} failed {seal_key} integrity verification",
            operation=operation,
            integrity_check=seal_key,
        )


def _verify_asset_sha(asset: Any, *, expected_sha: Any, field_name: str, operation: str) -> dict[str, Any]:
    if not isinstance(asset, dict):
        raise TargetFailure("integrity", f"Missing {field_name} snapshot", operation=operation, integrity_check=f"{field_name}_sha256")
    content = asset.get("content")
    claimed = asset.get("sha256")
    if not isinstance(content, str) or not isinstance(claimed, str) or not isinstance(expected_sha, str):
        raise TargetFailure("integrity", f"Malformed {field_name} content/sha256", operation=operation, integrity_check=f"{field_name}_sha256")
    actual = sha256_hex(content)
    if not (hmac.compare_digest(actual, claimed) and hmac.compare_digest(actual, expected_sha)):
        raise TargetFailure(
            "integrity",
            f"{field_name} content SHA-256 mismatch against bound hash",
            operation=operation,
            integrity_check=f"{field_name}_sha256",
        )
    return asset


def _t_critical_two_sided(df: int, confidence_level: float = 0.95) -> float:
    if df < 1:
        raise TargetFailure("selection", f"Degrees of freedom must be >= 1, got {df}", operation="_t_critical_two_sided")
    level = _validate_confidence_level(confidence_level, operation="_t_critical_two_sided")
    if df <= 30:
        return _T_TABLE_TWO_SIDED[level][df]
    z = _Z_TWO_SIDED[level]
    z3 = z ** 3
    z5 = z ** 5
    return round(z + (z3 + z) / (4.0 * df) + (5.0 * z5 + 16.0 * z3 + 3.0 * z) / (96.0 * df * df), 4)


def _require_strict_bool(value: Any, *, field_name: str, operation: str) -> bool:
    if not isinstance(value, bool):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict boolean (true/false), got {type(value).__name__}: {value!r}",
            operation=operation,
        )
    return value


def _require_non_negative_float(value: Any, *, field_name: str, operation: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TargetFailure(
            "selection",
            f"Field {field_name!r} must be a finite number >= 0.0, got {type(value).__name__}: {value!r}",
            operation=operation,
        )
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        raise TargetFailure(
            "selection",
            f"Field {field_name!r} must be a finite number >= 0.0, got {value!r}",
            operation=operation,
        )
    return num


def _sanitize_plain_text(value: Any, *, field_name: str, max_bytes: int = MAX_TEXT_BYTES, operation: str = "promotion") -> str:
    if not isinstance(value, str):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a string", operation=operation)
    cleaned = _CONTROL_CHAR_RX.sub("", value).strip()
    if not cleaned:
        raise TargetFailure("selection", f"Field {field_name!r} must be non-empty", operation=operation)
    encoded_len = len(cleaned.encode("utf-8"))
    if encoded_len > max_bytes:
        raise TargetFailure("truncated", f"Field {field_name!r} exceeds {max_bytes} byte budget ({encoded_len} bytes)", operation=operation)
    return cleaned


def _scan_suspicious_patterns(text: str) -> list[str]:
    return [name for name, rx in _SUSPICIOUS_EXEC_PATTERNS if rx.search(text)]


def _parse_utc_timestamp(value: Any, *, field_name: str, operation: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise TargetFailure("malformed", f"Timestamp {field_name!r} must be a non-empty ISO-8601 UTC string", operation=operation)
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid ISO-8601 timestamp for {field_name!r}: {value!r}", operation=operation) from exc
    if dt.tzinfo is None:
        raise TargetFailure("malformed", f"Timestamp {field_name!r} must include UTC/timezone offset: {value!r}", operation=operation)
    return dt.astimezone(timezone.utc)


def _normalize_provenance(memory: dict[str, Any], *, operation: str) -> dict[str, Any]:
    raw_prov = memory.get("provenance")
    if raw_prov is None:
        raise TargetFailure(
            "integrity",
            f"Captured memory {memory.get('memory_id', '<unknown>')!r} missing required provenance",
            operation=operation,
            integrity_check="provenance_required",
        )
    if isinstance(raw_prov, str):
        ref = _sanitize_plain_text(raw_prov, field_name="provenance", max_bytes=512, operation=operation)
        return {"source_ref": ref, "evidence_id": ref if ref.startswith(("ev:", "compb:", "sha256:")) else None, "observed_at_utc": None}
    if not isinstance(raw_prov, dict):
        raise TargetFailure(
            "integrity",
            "Field 'provenance' must be a non-empty string reference or object with source_ref/evidence_id",
            operation=operation,
            integrity_check="provenance_required",
        )
    source_ref = raw_prov.get("source_ref") or raw_prov.get("evidence_id") or raw_prov.get("source_id")
    if not isinstance(source_ref, str) or not source_ref.strip():
        raise TargetFailure(
            "integrity",
            f"Captured memory {memory.get('memory_id', '<unknown>')!r} provenance missing source_ref/evidence_id",
            operation=operation,
            integrity_check="provenance_required",
        )
    clean_ref = _sanitize_plain_text(source_ref, field_name="provenance.source_ref", max_bytes=512, operation=operation)
    ev_id = raw_prov.get("evidence_id")
    clean_ev = _sanitize_plain_text(ev_id, field_name="provenance.evidence_id", max_bytes=512, operation=operation) if isinstance(ev_id, str) and ev_id.strip() else None
    obs = raw_prov.get("observed_at_utc")
    obs_iso: str | None = None
    if obs is not None:
        obs_iso = _parse_utc_timestamp(obs, field_name="provenance.observed_at_utc", operation=operation).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"source_ref": clean_ref, "evidence_id": clean_ev, "observed_at_utc": obs_iso}


def _normalize_asset_snapshot(raw: Any, *, field_name: str, expected_kind: str, operation: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TargetFailure("malformed", f"Field {field_name!r} must be an object", operation=operation)
    asset_id = _sanitize_plain_text(raw.get("asset_id"), field_name=f"{field_name}.asset_id", max_bytes=128, operation=operation)
    revision_id = _sanitize_plain_text(raw.get("revision_id"), field_name=f"{field_name}.revision_id", max_bytes=128, operation=operation)
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise TargetFailure("malformed", f"Field '{field_name}.version' must be a positive integer", operation=operation)
    content = _sanitize_plain_text(raw.get("content"), field_name=f"{field_name}.content", max_bytes=MAX_ASSET_CONTENT_BYTES, operation=operation)
    return {
        "asset_id": asset_id,
        "target_kind": expected_kind,
        "revision_id": revision_id,
        "version": version,
        "content": content,
        "sha256": sha256_hex(content),
    }


def _detect_contradictions(
    memory: dict[str, Any],
    *,
    claim_key: str | None,
    claim_value: str | None,
    existing_claims: Sequence[dict[str, Any]],
    operation: str,
) -> list[str]:
    reasons: list[str] = []
    if "contradicted" in memory:
        if _require_strict_bool(memory["contradicted"], field_name="contradicted", operation=operation):
            reasons.append("explicit_contradicted_flag")

    explicit_conflicts = memory.get("contradicts")
    if explicit_conflicts is not None:
        if not isinstance(explicit_conflicts, list) or not all(isinstance(x, str) for x in explicit_conflicts):
            raise TargetFailure("malformed", "Field 'contradicts' must be a list of claim/memory IDs", operation=operation)
        if any(x.strip() for x in explicit_conflicts):
            reasons.append("explicit_contradicts_links")

    if claim_key and claim_value is not None:
        norm_key = claim_key.strip().lower()
        norm_val = claim_value.strip().lower()
        supersedes = {
            str(x).strip()
            for x in (memory.get("supersedes") or [])
            if isinstance(x, str) and x.strip()
        }
        for existing in existing_claims:
            if not isinstance(existing, dict):
                continue
            ex_active = existing.get("active", True)
            if isinstance(ex_active, bool) and not ex_active:
                continue
            ex_id = str(existing.get("claim_id") or existing.get("memory_id") or "").strip()
            if ex_id and ex_id in supersedes:
                continue
            ex_key = str(existing.get("claim_key") or "").strip().lower()
            if not ex_key and existing.get("subject") and existing.get("predicate"):
                ex_key = f"{existing['subject']}|{existing['predicate']}".strip().lower()
            ex_val = str(existing.get("claim_value") if "claim_value" in existing else existing.get("object", "")).strip().lower()
            if ex_key == norm_key and ex_val and ex_val != norm_val:
                reasons.append(f"conflicts_with_active_claim:{ex_id or ex_key}")
    return reasons


def create_promotion_proposal(
    memory: dict[str, Any],
    *,
    prior_asset: dict[str, Any],
    target_kind: str = "skill",
    existing_claims: Sequence[dict[str, Any]] = (),
    as_of_utc: str | None = None,
    candidate_revision_id: str | None = None,
    allow_flagged: bool = False,
    source_label: str = "<memory_promotion>",
) -> dict[str, Any]:
    """Build a fail-closed governed promotion proposal from a captured memory record.

    Fails closed (raises ``TargetFailure('integrity', ...)``) on:
    - missing/invalid provenance
    - expired ``expires_at_utc`` or ``invalid_at_utc`` relative to ``as_of_utc``
    - explicit or active-claim contradiction
    - suspicious executable/injection patterns unless ``allow_flagged=True``
    """
    op = "create_promotion_proposal"
    if not isinstance(memory, dict):
        raise TargetFailure("malformed", "Captured memory must be a JSON object", operation=op)
    _require_strict_bool(allow_flagged, field_name="allow_flagged", operation=op)

    kind = str(target_kind).strip().lower()
    if kind not in VALID_TARGET_KINDS:
        raise TargetFailure("selection", f"Invalid target_kind {target_kind!r}; expected one of {sorted(VALID_TARGET_KINDS)}", operation=op)

    memory_id = _sanitize_plain_text(memory.get("memory_id"), field_name="memory_id", max_bytes=128, operation=op)
    statement = _sanitize_plain_text(memory.get("statement") or memory.get("claim") or memory.get("guidance"), field_name="statement", operation=op)
    provenance = _normalize_provenance(memory, operation=op)

    ref_now = _parse_utc_timestamp(as_of_utc, field_name="as_of_utc", operation=op) if as_of_utc is not None else datetime.now(timezone.utc)
    expires_raw = memory.get("expires_at_utc") or memory.get("valid_until_utc")
    invalid_raw = memory.get("invalid_at_utc")
    expiry_state = "not_set"
    expires_iso: str | None = None
    if expires_raw is not None:
        exp_dt = _parse_utc_timestamp(expires_raw, field_name="expires_at_utc", operation=op)
        expires_iso = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        if exp_dt <= ref_now:
            raise TargetFailure(
                "integrity",
                f"Captured memory {memory_id!r} expired at {expires_iso} (as_of={ref_now.strftime('%Y-%m-%dT%H:%M:%SZ')})",
                operation=op,
                integrity_check="not_expired",
            )
        expiry_state = "valid"
    if invalid_raw is not None:
        inv_dt = _parse_utc_timestamp(invalid_raw, field_name="invalid_at_utc", operation=op)
        if inv_dt <= ref_now:
            raise TargetFailure(
                "integrity",
                f"Captured memory {memory_id!r} invalidated at {inv_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}",
                operation=op,
                integrity_check="not_expired",
            )

    claim_key_raw = memory.get("claim_key")
    if not claim_key_raw and memory.get("subject") and memory.get("predicate"):
        claim_key_raw = f"{memory['subject']}|{memory['predicate']}"
    claim_key = str(claim_key_raw).strip() if isinstance(claim_key_raw, str) and claim_key_raw.strip() else None
    claim_val_raw = memory.get("claim_value") if "claim_value" in memory else memory.get("object")
    claim_val = str(claim_val_raw).strip() if claim_val_raw is not None and str(claim_val_raw).strip() else None

    contradictions = _detect_contradictions(
        memory,
        claim_key=claim_key,
        claim_value=claim_val,
        existing_claims=existing_claims,
        operation=op,
    )
    if contradictions:
        raise TargetFailure(
            "integrity",
            f"Captured memory {memory_id!r} failed contradiction check: {contradictions}",
            operation=op,
            integrity_check="no_contradiction",
        )

    flagged_patterns = _scan_suspicious_patterns(statement)
    requires_human_review = bool(flagged_patterns)
    if requires_human_review and not allow_flagged:
        raise TargetFailure(
            "integrity",
            f"Captured memory {memory_id!r} flagged suspicious pattern(s) requiring human review: {flagged_patterns}",
            operation=op,
            integrity_check="flagged_content_blocked",
        )

    prior = _normalize_asset_snapshot(prior_asset, field_name="prior_asset", expected_kind=kind, operation=op)
    line = f"- [{memory_id}] {statement}"
    existing_lines = {ln.strip() for ln in prior["content"].splitlines() if ln.strip()}
    if line in existing_lines or statement in existing_lines:
        candidate_content = prior["content"]
    else:
        header = {
            "skill": "## Promoted Memory Guidance (data-only)",
            "wiki": "## Promoted Wiki Fact (data-only)",
            "kg": "## Promoted KG Assertion (data-only)",
        }[kind]
        candidate_content = f"{prior['content'].rstrip()}\n\n{header}\n{line}"

    if len(candidate_content.encode("utf-8")) > MAX_ASSET_CONTENT_BYTES:
        raise TargetFailure("truncated", f"Candidate asset content exceeds {MAX_ASSET_CONTENT_BYTES} byte budget", operation=op)

    cand_sha = sha256_hex(candidate_content)
    cand_version = prior["version"] + 1
    cand_rev_id = (
        _sanitize_plain_text(candidate_revision_id, field_name="candidate_revision_id", max_bytes=128, operation=op)
        if candidate_revision_id
        else f"{prior['asset_id']}@r{cand_version}"
    )
    candidate = {
        "asset_id": prior["asset_id"],
        "target_kind": kind,
        "revision_id": cand_rev_id,
        "version": cand_version,
        "content": candidate_content,
        "sha256": cand_sha,
    }
    source_example_ids = sorted({str(x).strip() for x in (memory.get("source_example_ids") or []) if str(x).strip()})
    proposal_id = f"mem-promo-{sha256_hex(canonical_json({'mem': memory_id, 'base': prior['sha256'], 'cand': cand_sha, 'kind': kind}))[:12]}"

    proposal = {
        "schema": PROMOTION_PROPOSAL_SCHEMA,
        "proposal_id": proposal_id,
        "memory_id": memory_id,
        "target_kind": kind,
        "asset_id": prior["asset_id"],
        "statement": statement,
        "provenance": provenance,
        "expiry_state": expiry_state,
        "expires_at_utc": expires_iso,
        "as_of_utc": ref_now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "contradictions": [],
        "flagged_patterns": flagged_patterns,
        "requires_human_review": requires_human_review,
        "source_example_ids": source_example_ids,
        "base_revision_id": prior["revision_id"],
        "base_sha256": prior["sha256"],
        "candidate_revision_id": cand_rev_id,
        "candidate_sha256": cand_sha,
        "candidate_asset": candidate,
        "rollback_target": dict(prior),
        "eligible_for_gate": True,
        "status": "proposed",
        "auto_adopted": False,
        "executable": False,
        "absence_claimable": False,
    }
    proposal["proposal_seal"] = _compute_record_seal(proposal, seal_key="proposal_seal")
    return make_envelope(
        target_path=source_label,
        detected_kind="memory_promotion_proposal",
        facets={
            "memory_promotion_proposal": make_facet(
                "memory_promotion_proposal",
                proposal,
                coverage=CoverageDeclaration.complete("promotion", allow_absence_claim=False),
                item_count=1,
            )
        },
        signatures=[make_signature("memory_promotion_proposal", proposal_id, {"target_kind": kind, "memory_id": memory_id})],
        source_mode="derived",
        sha256=proposal["proposal_seal"],
    )


def _extract_proposal_data(proposal_or_env: dict[str, Any], *, operation: str) -> dict[str, Any]:
    if not isinstance(proposal_or_env, dict):
        raise TargetFailure("malformed", "Proposal must be a JSON object", operation=operation)
    if proposal_or_env.get("schema") == PROMOTION_PROPOSAL_SCHEMA:
        return proposal_or_env
    facets = proposal_or_env.get("facets")
    if isinstance(facets, dict) and isinstance(facets.get("memory_promotion_proposal"), dict):
        data = facets["memory_promotion_proposal"].get("data")
        if isinstance(data, dict) and data.get("schema") == PROMOTION_PROPOSAL_SCHEMA:
            return data
    raise TargetFailure("malformed", f"Expected {PROMOTION_PROPOSAL_SCHEMA!r} envelope or data object", operation=operation)


def _coerce_score(value: Any, *, field_name: str, example_id: str, operation: str) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if not isinstance(value, (int, float)):
        raise TargetFailure("malformed", f"Invalid score for {field_name} on example {example_id!r}: {value!r}", operation=operation)
    score = float(value)
    if not math.isfinite(score):
        raise TargetFailure("malformed", f"Non-finite score for {field_name} on example {example_id!r}: {value!r}", operation=operation)
    return score


def evaluate_promotion_gate(
    proposal_or_env: dict[str, Any],
    held_out_examples: Sequence[dict[str, Any]],
    *,
    training_example_ids: Sequence[str] = (),
    min_samples: int = 5,
    confidence_level: float = 0.95,
    min_lower_bound: float = 0.0,
    active_is_candidate: bool = False,
    as_of_utc: str | None = None,
    allow_flagged: bool = False,
    source_label: str = "<promotion_gate>",
) -> dict[str, Any]:
    """Gate promotion of a validated, sealed memory proposal using a paired grove A/B Student-t CI lower bound."""
    op = "evaluate_promotion_gate"
    level = _validate_confidence_level(confidence_level, operation=op)
    _require_strict_bool(allow_flagged, field_name="allow_flagged", operation=op)
    if isinstance(proposal_or_env, dict) and "evidence_id" in proposal_or_env and "facets" in proposal_or_env:
        from .mem_bundle import verify_envelope_integrity

        verify_envelope_integrity(proposal_or_env)
    proposal = _extract_proposal_data(proposal_or_env, operation=op)
    if not _require_strict_bool(proposal.get("eligible_for_gate"), field_name="eligible_for_gate", operation=op):
        raise TargetFailure(
            "integrity",
            f"Proposal {proposal.get('proposal_id')!r} is not eligible for promotion gate",
            operation=op,
            integrity_check="proposal_eligible",
        )
    # Verify cryptographic-style unkeyed SHA-256 record seal bound to base_sha256 + candidate_sha256.
    _verify_record_seal(proposal, seal_key="proposal_seal", operation=op, label="Proposal")
    _verify_asset_sha(proposal.get("rollback_target"), expected_sha=proposal.get("base_sha256"), field_name="rollback_target", operation=op)
    _verify_asset_sha(proposal.get("candidate_asset"), expected_sha=proposal.get("candidate_sha256"), field_name="candidate_asset", operation=op)

    # Re-run provenance, expiry, contradiction, and suspicious-pattern checks (fail closed on forged dicts).
    _normalize_provenance(proposal, operation=op)
    ref_now = _parse_utc_timestamp(as_of_utc, field_name="as_of_utc", operation=op) if as_of_utc is not None else datetime.now(timezone.utc)
    expires_raw = proposal.get("expires_at_utc") or proposal.get("valid_until_utc")
    if expires_raw is not None:
        exp_dt = _parse_utc_timestamp(expires_raw, field_name="expires_at_utc", operation=op)
        if exp_dt <= ref_now:
            raise TargetFailure(
                "integrity",
                f"Proposal {proposal.get('proposal_id')!r} expired at {exp_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}",
                operation=op,
                integrity_check="not_expired",
            )
    if proposal.get("invalid_at_utc") is not None:
        inv_dt = _parse_utc_timestamp(proposal["invalid_at_utc"], field_name="invalid_at_utc", operation=op)
        if inv_dt <= ref_now:
            raise TargetFailure(
                "integrity",
                f"Proposal {proposal.get('proposal_id')!r} invalidated at {inv_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}",
                operation=op,
                integrity_check="not_expired",
            )
    if proposal.get("contradictions") or proposal.get("contradicted") is True:
        raise TargetFailure(
            "integrity",
            f"Proposal {proposal.get('proposal_id')!r} carries unresolved contradiction(s)",
            operation=op,
            integrity_check="no_contradiction",
        )
    stmt_text = proposal.get("statement")
    cand_content = (proposal.get("candidate_asset") or {}).get("content", "")
    rerun_flags = sorted(
        set(_scan_suspicious_patterns(str(stmt_text or "")))
        | set(_scan_suspicious_patterns(str(cand_content or "")))
        | {str(x) for x in (proposal.get("flagged_patterns") or []) if str(x).strip()}
    )
    if (rerun_flags or proposal.get("requires_human_review") is True) and not allow_flagged:
        raise TargetFailure(
            "integrity",
            f"Proposal {proposal.get('proposal_id')!r} flagged suspicious pattern(s) requiring human review: {rerun_flags}",
            operation=op,
            integrity_check="flagged_content_blocked",
        )
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 2:
        raise TargetFailure("selection", f"min_samples must be an integer >= 2, got {min_samples!r}", operation=op)
    gate_floor = _require_non_negative_float(min_lower_bound, field_name="min_lower_bound", operation=op)
    active_cand = _require_strict_bool(active_is_candidate, field_name="active_is_candidate", operation=op)

    if not isinstance(held_out_examples, Sequence) or isinstance(held_out_examples, (str, bytes)):
        raise TargetFailure("malformed", "held_out_examples must be a list of paired evaluation objects", operation=op)
    if len(held_out_examples) > MAX_HELD_OUT_EXAMPLES:
        raise TargetFailure("truncated", f"held_out_examples exceeds {MAX_HELD_OUT_EXAMPLES}", operation=op)

    seen_ids = {str(x).strip() for x in (proposal.get("source_example_ids") or []) if str(x).strip()}
    seen_ids |= {str(x).strip() for x in training_example_ids if str(x).strip()}

    example_ids: set[str] = set()
    baseline_scores: list[float] = []
    candidate_scores: list[float] = []
    diffs: list[float] = []

    for idx, ex in enumerate(held_out_examples):
        if not isinstance(ex, dict):
            raise TargetFailure("malformed", f"Held-out example at index {idx} must be an object", operation=op)
        ex_id = _sanitize_plain_text(ex.get("example_id") or f"ex-{idx + 1:03d}", field_name="example_id", max_bytes=256, operation=op)
        if ex_id in example_ids:
            raise TargetFailure("conflict", f"Duplicate held-out example_id {ex_id!r}", operation=op)
        split_label = str(ex.get("split") or "held_out").strip().lower()
        if split_label in ("train", "training", "seen", "dev_seen"):
            raise TargetFailure(
                "integrity",
                f"Example {ex_id!r} belongs to non-held-out split {split_label!r}; unseen evaluation required.",
                operation=op,
                integrity_check="unseen_held_out_only",
            )
        if ex_id in seen_ids:
            raise TargetFailure(
                "integrity",
                f"Held-out example {ex_id!r} leaked from source/training examples.",
                operation=op,
                integrity_check="unseen_held_out_only",
            )
        example_ids.add(ex_id)
        b_raw = ex["baseline_score"] if "baseline_score" in ex else ex.get("baseline_passed")
        c_raw = ex["candidate_score"] if "candidate_score" in ex else ex.get("candidate_passed")
        b_score = _coerce_score(b_raw, field_name="baseline_score", example_id=ex_id, operation=op)
        c_score = _coerce_score(c_raw, field_name="candidate_score", example_id=ex_id, operation=op)
        baseline_scores.append(b_score)
        candidate_scores.append(c_score)
        diffs.append(c_score - b_score)

    n = len(diffs)
    mean_base = sum(baseline_scores) / n if n else 0.0
    mean_cand = sum(candidate_scores) / n if n else 0.0
    mean_delta = sum(diffs) / n if n else 0.0
    wins = sum(1 for d in diffs if d > 0.0)
    ties = sum(1 for d in diffs if d == 0.0)
    losses = sum(1 for d in diffs if d < 0.0)

    std_err: float | None = None
    t_crit: float | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None
    if n >= 2:
        variance = sum((d - mean_delta) ** 2 for d in diffs) / (n - 1)
        std_err = math.sqrt(variance / n)
        t_crit = _t_critical_two_sided(df=n - 1, confidence_level=confidence_level)
        margin = t_crit * std_err
        ci_lower = mean_delta - margin
        ci_upper = mean_delta + margin

    rollback_target = dict(proposal["rollback_target"])
    candidate_asset = dict(proposal["candidate_asset"])

    if n < min_samples or ci_lower is None or ci_upper is None:
        decision = "no_ship_insufficient_samples"
        promoted = False
        rollback = False
        next_state = "CANDIDATE"
        reason = f"Sample count {n} < min_samples {min_samples}; cannot compute reliable confidence interval."
    elif mean_delta < 0.0 or ci_upper < 0.0:
        decision = "rollback_regression"
        promoted = False
        rollback = True
        next_state = "ROLLED_BACK"
        reason = f"Regression detected (mean_delta={mean_delta:.4f}, CI=[{ci_lower:.4f}, {ci_upper:.4f}]); rollback to {rollback_target['revision_id']}."
    elif mean_delta > 0.0 and ci_lower > gate_floor:
        decision = "promote"
        promoted = True
        rollback = False
        next_state = "PROMOTED"
        reason = f"mean_delta {mean_delta:.4f} > 0 and CI lower bound {ci_lower:.4f} > gate {gate_floor:.4f}."
    elif mean_delta == 0.0:
        decision = "no_ship_no_improvement"
        promoted = False
        rollback = False
        next_state = "CANDIDATE"
        reason = f"No improvement on unseen held-out set (mean_delta=0.0000, CI=[{ci_lower:.4f}, {ci_upper:.4f}])."
    else:
        decision = "no_ship_inconclusive"
        promoted = False
        rollback = False
        next_state = "CANDIDATE"
        reason = f"CI lower bound {ci_lower:.4f} <= gate {gate_floor:.4f} (mean_delta={mean_delta:.4f})."

    active_asset = candidate_asset if promoted else rollback_target
    history_entry = {
        "at_utc": utc_now_iso(),
        "event": decision,
        "from_state": "CANDIDATE",
        "to_state": next_state,
        "proposal_id": proposal["proposal_id"],
        "previous_revision_id": rollback_target["revision_id"],
        "active_revision_id": active_asset["revision_id"],
        "reason": reason,
    }

    gate_data = {
        "schema": PROMOTION_GATE_SCHEMA,
        "proposal_id": proposal["proposal_id"],
        "memory_id": proposal["memory_id"],
        "target_kind": proposal["target_kind"],
        "asset_id": proposal["asset_id"],
        "provenance": dict(proposal["provenance"]),
        "base_revision_id": proposal["base_revision_id"],
        "base_sha256": proposal["base_sha256"],
        "candidate_revision_id": proposal["candidate_revision_id"],
        "candidate_sha256": proposal["candidate_sha256"],
        "sample_count": n,
        "min_samples": min_samples,
        "confidence_level": level,
        "min_lower_bound": gate_floor,
        "proposal_seal": proposal["proposal_seal"],
        "mean_baseline": round(mean_base, 6),
        "mean_candidate": round(mean_cand, 6),
        "mean_delta": round(mean_delta, 6),
        "std_err": round(std_err, 6) if std_err is not None else None,
        "t_critical": t_crit,
        "ci_lower": round(ci_lower, 6) if ci_lower is not None else None,
        "ci_upper": round(ci_upper, 6) if ci_upper is not None else None,
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "decision": decision,
        "promoted": promoted,
        "rollback": rollback,
        "rollback_from_active": bool(rollback and active_cand),
        "next_state": next_state,
        "reason": reason,
        "active_asset": active_asset,
        "rollback_target": rollback_target,
        "history": [history_entry],
        "executable": False,
        "auto_adopted": False,
        "absence_claimable": False,
    }
    gate_data["gate_seal"] = _compute_record_seal(gate_data, seal_key="gate_seal")
    return make_envelope(
        target_path=source_label,
        detected_kind="memory_promotion_gate",
        facets={
            "memory_promotion_gate": make_facet(
                "memory_promotion_gate",
                gate_data,
                coverage=CoverageDeclaration.complete("promotion", allow_absence_claim=False),
                item_count=n,
            )
        },
        signatures=[make_signature("memory_promotion_gate", decision, {"promoted": promoted, "rollback": rollback, "n": n})],
        source_mode="derived",
        sha256=gate_data["gate_seal"],
    )


def demote_or_rollback_promotion(
    gate_or_state: dict[str, Any],
    *,
    reason: str,
    action: str = "rollback",
    as_of_utc: str | None = None,
    source_label: str = "<promotion_demotion>",
) -> dict[str, Any]:
    """Non-destructively demote or roll back a promoted memory asset to its immutable prior snapshot."""
    op = "demote_or_rollback_promotion"
    if not isinstance(gate_or_state, dict):
        raise TargetFailure("malformed", "gate_or_state must be a JSON object", operation=op)

    raw_data = gate_or_state
    if gate_or_state.get("schema") not in (PROMOTION_GATE_SCHEMA, PROMOTION_STATE_SCHEMA):
        facets = gate_or_state.get("facets") or {}
        if isinstance(facets.get("memory_promotion_gate"), dict):
            raw_data = facets["memory_promotion_gate"].get("data") or {}
        elif isinstance(facets.get("memory_promotion_state"), dict):
            raw_data = facets["memory_promotion_state"].get("data") or {}
    if raw_data.get("schema") not in (PROMOTION_GATE_SCHEMA, PROMOTION_STATE_SCHEMA):
        raise TargetFailure("malformed", "Expected memory_promotion_gate/1 or memory_promotion_state/1 payload", operation=op)

    if "evidence_id" in gate_or_state and "facets" in gate_or_state:
        from .mem_bundle import verify_envelope_integrity

        verify_envelope_integrity(gate_or_state)
    if raw_data["schema"] == PROMOTION_GATE_SCHEMA:
        _verify_record_seal(raw_data, seal_key="gate_seal", operation=op, label="Gate verdict")
    else:
        _verify_record_seal(raw_data, seal_key="state_sha256", operation=op, label="Promotion state")

    act = str(action).strip().lower()
    if act not in ("demote", "rollback"):
        raise TargetFailure("selection", f"action must be 'demote' or 'rollback', got {action!r}", operation=op)

    clean_reason = _sanitize_plain_text(reason, field_name="reason", max_bytes=256, operation=op)
    if clean_reason not in VALID_DEMOTION_REASONS and not clean_reason.startswith("manual:"):
        raise TargetFailure(
            "selection",
            f"Unsupported reason {clean_reason!r}; expected one of {sorted(VALID_DEMOTION_REASONS)} or 'manual:<detail>'",
            operation=op,
        )

    rollback_target = raw_data.get("rollback_target")
    active_before = raw_data.get("active_asset")
    if not isinstance(rollback_target, dict) or not isinstance(active_before, dict):
        raise TargetFailure("integrity", "Missing immutable rollback_target or active_asset snapshot", operation=op, integrity_check="rollback_target_present")
    _verify_asset_sha(rollback_target, expected_sha=rollback_target.get("sha256"), field_name="rollback_target", operation=op)

    at_iso = _parse_utc_timestamp(as_of_utc, field_name="as_of_utc", operation=op).strftime("%Y-%m-%dT%H:%M:%SZ") if as_of_utc is not None else utc_now_iso()
    to_state = "ROLLED_BACK" if act == "rollback" else "DEMOTED"
    from_state = str(raw_data.get("next_state") or raw_data.get("state") or "PROMOTED")

    history = list(raw_data.get("history") or [])
    history.append(
        {
            "at_utc": at_iso,
            "event": act,
            "from_state": from_state,
            "to_state": to_state,
            "proposal_id": raw_data.get("proposal_id"),
            "previous_revision_id": active_before.get("revision_id"),
            "active_revision_id": rollback_target.get("revision_id"),
            "reason": clean_reason,
        }
    )

    state_body = {
        "schema": PROMOTION_STATE_SCHEMA,
        "proposal_id": raw_data.get("proposal_id"),
        "memory_id": raw_data.get("memory_id"),
        "target_kind": raw_data.get("target_kind"),
        "asset_id": raw_data.get("asset_id"),
        "state": to_state,
        "action": act,
        "demotion_reason": clean_reason,
        "restored_revision_id": rollback_target.get("revision_id"),
        "restored_sha256": rollback_target.get("sha256"),
        "previous_revision_id": active_before.get("revision_id"),
        "active_asset": dict(rollback_target),
        "rollback_target": dict(rollback_target),
        "history": history,
        "executable": False,
        "absence_claimable": False,
    }
    state_body["state_sha256"] = _compute_record_seal(state_body, seal_key="state_sha256")
    return make_envelope(
        target_path=source_label,
        detected_kind="memory_promotion_state",
        facets={
            "memory_promotion_state": make_facet(
                "memory_promotion_state",
                state_body,
                coverage=CoverageDeclaration.complete("promotion", allow_absence_claim=False),
                item_count=len(history),
            )
        },
        signatures=[make_signature("memory_promotion_state", to_state, {"action": act, "reason": clean_reason})],
        source_mode="derived",
        sha256=state_body["state_sha256"],
    )
