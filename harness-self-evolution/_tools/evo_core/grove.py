"""Pure-stdlib Grove correction-to-lesson, tool-instruction proposal, CI-gated A/B test & rollback core.

Original stdlib implementation (no new dependencies) capturing the Grove discipline:
1. Correction -> inert lesson record (data parsed strictly as JSON/text, never executed).
2. Tool-instruction revision proposal anchored to an immutable prior revision snapshot.
3. Paired A/B evaluation against unseen held-out examples with leakage guard and
   two-sided Student-t confidence interval gated on the lower bound (`ci_lower > min_lower_bound`).
4. Explicit no-ship on no improvement / inconclusive CI / insufficient samples, and
   explicit rollback to the prior revision on regression or post-ship canary drop.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Sequence

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json
from .meta_harness_loop import assert_no_test_leakage

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "capability_contracts.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.capability_contracts import (  # noqa: E402
    CapabilityContractFailure,
    verify_capability_scorecard,
)

GROVE_LESSON_SCHEMA = "evo_core.grove_lesson/1"
GROVE_PROPOSAL_SCHEMA = "evo_core.grove_proposal/1"
GROVE_AB_GATE_SCHEMA = "evo_core.grove_ab_gate/1"
GROVE_SCORECARD_GATE_SCHEMA = "evo_core.grove_scorecard_gate/1"
GROVE_STATE_SCHEMA = "evo_core.grove_state/1"

MAX_TEXT_FIELD_BYTES = 8192
MAX_INSTRUCTION_BYTES = 65536
MAX_LESSONS_PER_PROPOSAL = 64

# Control chars except tab/LF/CR are stripped to keep records inert plain data.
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

# Two-sided Student-t critical values for df=1..30 at common confidence levels.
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


def _t_critical_two_sided(df: int, confidence_level: float = 0.95) -> float:
    """Return conservative two-sided Student-t critical value (pure stdlib)."""
    if df < 1:
        raise TargetFailure("selection", f"Degrees of freedom must be >= 1, got {df}", operation="_t_critical_two_sided")
    level = round(float(confidence_level), 2)
    if level not in _T_TABLE_TWO_SIDED:
        raise TargetFailure(
            "selection",
            f"Unsupported confidence_level {confidence_level!r}; expected one of {sorted(_T_TABLE_TWO_SIDED)}",
            operation="_t_critical_two_sided",
        )
    if df <= 30:
        return _T_TABLE_TWO_SIDED[level][df]
    # Cornish-Fisher expansion around z for large df (strictly >= z, conservative).
    z = _Z_TWO_SIDED[level]
    z3 = z ** 3
    z5 = z ** 5
    return round(z + (z3 + z) / (4.0 * df) + (5.0 * z5 + 16.0 * z3 + 3.0 * z) / (96.0 * df * df), 4)


def _require_strict_bool(value: Any, *, field_name: str, operation: str) -> bool:
    """Require an actual Python/JSON bool; never coerce strings like 'false' or ints like 0/1."""
    if not isinstance(value, bool):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict boolean (true/false), got {type(value).__name__}: {value!r}",
            operation=operation,
        )
    return value


def _require_non_negative_float(value: Any, *, field_name: str, operation: str) -> float:
    """Require a finite non-boolean numeric value >= 0.0."""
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


def _sanitize_plain_text(value: Any, *, field_name: str, max_bytes: int = MAX_TEXT_FIELD_BYTES) -> str:
    """Coerce scalar input into bounded, control-char-stripped plain text (never executed)."""
    if isinstance(value, (dict, list)):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be plain text, not nested {type(value).__name__}",
            operation="parse_correction_to_lesson",
        )
    text = _CONTROL_CHAR_RX.sub("", str(value if value is not None else "")).strip()
    raw_len = len(text.encode("utf-8"))
    if raw_len > max_bytes:
        raise TargetFailure(
            "truncated",
            f"Field {field_name!r} exceeds byte budget ({raw_len} > {max_bytes})",
            operation="parse_correction_to_lesson",
        )
    return text


def _detect_suspicious_exec_flags(*texts: str) -> list[str]:
    flags: list[str] = []
    combined = "\n".join(texts)
    for label, pattern in _SUSPICIOUS_EXEC_PATTERNS:
        if pattern.search(combined):
            flags.append(label)
    return flags


def parse_correction_to_lesson(
    correction: dict[str, Any] | str,
    *,
    touched_paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Parse a raw correction record into an inert, non-executable lesson record (data only)."""
    assert_no_test_leakage(touched_paths)
    if isinstance(correction, str):
        try:
            parsed = json.loads(correction)
        except json.JSONDecodeError as exc:
            raise TargetFailure(
                "malformed",
                f"Correction payload is not valid JSON data: {exc}",
                operation="parse_correction_to_lesson",
                format="json",
            ) from exc
    elif isinstance(correction, dict):
        parsed = correction
    else:
        raise TargetFailure(
            "malformed",
            f"Correction must be a JSON object or JSON string, got {type(correction).__name__}",
            operation="parse_correction_to_lesson",
        )

    if not isinstance(parsed, dict):
        raise TargetFailure(
            "malformed",
            "Correction JSON root must be an object",
            operation="parse_correction_to_lesson",
        )

    if parsed.get("execute") is True or parsed.get("executable") is True:
        raise TargetFailure(
            "integrity",
            "Executable corrections are forbidden; lessons are parsed strictly as inert data.",
            operation="parse_correction_to_lesson",
            integrity_check="data_never_executed",
        )

    if parsed.get("touched_paths"):
        assert_no_test_leakage(list(parsed["touched_paths"]))

    tool_name = _sanitize_plain_text(parsed.get("tool_name"), field_name="tool_name", max_bytes=256)
    if not tool_name:
        raise TargetFailure("selection", "Correction missing required 'tool_name'", operation="parse_correction_to_lesson")

    observed_error = _sanitize_plain_text(
        parsed.get("observed_error") if parsed.get("observed_error") is not None else parsed.get("before", ""),
        field_name="observed_error",
    )
    corrected_guidance = _sanitize_plain_text(
        parsed.get("corrected_guidance") if parsed.get("corrected_guidance") is not None else parsed.get("after", ""),
        field_name="corrected_guidance",
    )
    if not corrected_guidance:
        raise TargetFailure(
            "selection",
            "Correction missing required 'corrected_guidance' (or 'after')",
            operation="parse_correction_to_lesson",
        )

    category = _sanitize_plain_text(parsed.get("category") or "tool_instruction", field_name="category", max_bytes=128)
    raw_runs = parsed.get("evidence_runs")
    if raw_runs is None and parsed.get("source_run_id"):
        raw_runs = [parsed["source_run_id"]]
    evidence_runs = sorted({_sanitize_plain_text(r, field_name="evidence_runs", max_bytes=256) for r in (raw_runs or []) if str(r).strip()})

    raw_examples = parsed.get("source_example_ids")
    if raw_examples is None and parsed.get("example_id"):
        raw_examples = [parsed["example_id"]]
    source_example_ids = sorted(
        {_sanitize_plain_text(e, field_name="source_example_ids", max_bytes=256) for e in (raw_examples or []) if str(e).strip()}
    )

    # Check explicit source path for held-out split leakage as well.
    src_path = parsed.get("source_path")
    if src_path:
        assert_no_test_leakage([str(src_path)])

    safety_flags = _detect_suspicious_exec_flags(observed_error, corrected_guidance)
    core_payload = {
        "tool_name": tool_name,
        "category": category,
        "observed_error": observed_error,
        "corrected_guidance": corrected_guidance,
        "evidence_runs": evidence_runs,
        "source_example_ids": source_example_ids,
    }
    raw_corr_id = _sanitize_plain_text(parsed.get("correction_id") or "", field_name="correction_id", max_bytes=128)
    corr_id = raw_corr_id or f"corr-{sha256_hex(canonical_json(core_payload))[:12]}"
    lesson_id = f"lesson-{sha256_hex(canonical_json({'correction_id': corr_id, **core_payload}))[:12]}"

    return {
        "schema": GROVE_LESSON_SCHEMA,
        "lesson_id": lesson_id,
        "correction_id": corr_id,
        "tool_name": tool_name,
        "category": category,
        "observed_error": observed_error,
        "corrected_guidance": corrected_guidance,
        "evidence_runs": evidence_runs,
        "source_example_ids": source_example_ids,
        "data_only": True,
        "executable": False,
        "auto_adopted": False,
        "safety_flags": safety_flags,
        "requires_human_review": len(safety_flags) > 0,
        "payload_sha256": sha256_hex(canonical_json(core_payload)),
    }


def ingest_corrections_to_lessons(
    corrections: Sequence[dict[str, Any] | str],
    *,
    touched_paths: Sequence[str] = (),
    source_label: str = "<grove_corrections>",
) -> dict[str, Any]:
    """Parse one or more corrections into an inert ``grove_lessons`` envelope."""
    if not corrections:
        raise TargetFailure("selection", "At least one correction is required", operation="ingest_corrections_to_lessons")
    assert_no_test_leakage(touched_paths)
    lessons: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    flagged_count = 0
    for item in corrections:
        lesson = parse_correction_to_lesson(item)
        if lesson["lesson_id"] not in seen_ids:
            seen_ids.add(lesson["lesson_id"])
            lessons.append(lesson)
            if lesson["requires_human_review"]:
                flagged_count += 1

    data = {
        "schema": GROVE_LESSON_SCHEMA,
        "lesson_count": len(lessons),
        "flagged_count": flagged_count,
        "data_only": True,
        "executable": False,
        "auto_adopted": False,
        "lessons": lessons,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="grove_lessons",
        facets={"grove_lessons": make_facet("grove_lessons", data, coverage=CoverageDeclaration.complete("reflection"), item_count=len(lessons))},
        signatures=[make_signature("grove_lessons", "data_only", {"lessons": len(lessons), "flagged": flagged_count})],
        source_mode="offline_capture",
        sha256=sha256_hex(canonical_json(lessons)),
    )


def _normalize_revision(rev: dict[str, Any], *, label: str) -> dict[str, Any]:
    if not isinstance(rev, dict):
        raise TargetFailure("malformed", f"{label} must be a JSON object", operation="_normalize_revision")
    rev_id = _sanitize_plain_text(rev.get("revision_id"), field_name=f"{label}.revision_id", max_bytes=128)
    tool_name = _sanitize_plain_text(rev.get("tool_name"), field_name=f"{label}.tool_name", max_bytes=256)
    instructions = _sanitize_plain_text(
        rev.get("instructions"),
        field_name=f"{label}.instructions",
        max_bytes=MAX_INSTRUCTION_BYTES,
    )
    if not rev_id or not tool_name:
        raise TargetFailure("selection", f"{label} requires 'revision_id' and 'tool_name'", operation="_normalize_revision")
    computed_sha = sha256_hex(instructions)
    declared_sha = rev.get("sha256")
    if declared_sha and str(declared_sha) != computed_sha:
        raise TargetFailure(
            "integrity",
            f"{label} sha256 mismatch: declared={declared_sha} computed={computed_sha}",
            operation="_normalize_revision",
            integrity_check="revision_sha256",
        )
    return {
        "revision_id": rev_id,
        "tool_name": tool_name,
        "version": int(rev.get("version", 1)),
        "instructions": instructions,
        "sha256": computed_sha,
    }


def propose_tool_instruction_revision(
    prior_revision: dict[str, Any],
    lessons: Sequence[dict[str, Any]],
    *,
    candidate_revision_id: str | None = None,
    allow_flagged_lessons: bool = False,
    source_label: str = "<grove_proposal>",
) -> dict[str, Any]:
    """Synthesize a non-auto-adopted tool-instruction revision proposal from inert lessons."""
    allow_flagged = _require_strict_bool(
        allow_flagged_lessons,
        field_name="allow_flagged_lessons",
        operation="propose_tool_instruction_revision",
    )
    if not lessons:
        raise TargetFailure("selection", "At least one lesson record is required", operation="propose_tool_instruction_revision")
    if len(lessons) > MAX_LESSONS_PER_PROPOSAL:
        raise TargetFailure(
            "truncated",
            f"Lesson count {len(lessons)} exceeds max {MAX_LESSONS_PER_PROPOSAL}",
            operation="propose_tool_instruction_revision",
        )

    prior = _normalize_revision(prior_revision, label="prior_revision")
    validated_lessons: list[dict[str, Any]] = []
    source_example_ids: set[str] = set()
    skipped_flagged: list[str] = []

    for raw in lessons:
        if not isinstance(raw, dict) or raw.get("schema") != GROVE_LESSON_SCHEMA:
            raise TargetFailure(
                "malformed",
                f"Expected lesson record with schema {GROVE_LESSON_SCHEMA!r}",
                operation="propose_tool_instruction_revision",
            )
        if raw.get("executable") is True or raw.get("data_only") is not True:
            raise TargetFailure(
                "integrity",
                "Refusing lesson record not marked data_only=True and executable=False.",
                operation="propose_tool_instruction_revision",
                integrity_check="data_never_executed",
            )
        if str(raw.get("tool_name") or "") != prior["tool_name"]:
            raise TargetFailure(
                "conflict",
                f"Lesson {raw.get('lesson_id')} targets tool {raw.get('tool_name')!r}, not {prior['tool_name']!r}",
                operation="propose_tool_instruction_revision",
            )
        if raw.get("requires_human_review") and not allow_flagged:
            skipped_flagged.append(str(raw.get("lesson_id")))
            continue
        validated_lessons.append(raw)
        for ex_id in raw.get("source_example_ids") or []:
            source_example_ids.add(str(ex_id))

    if not validated_lessons:
        raise TargetFailure(
            "integrity",
            f"All lesson records require human review and cannot be auto-proposed: {skipped_flagged}",
            operation="propose_tool_instruction_revision",
            integrity_check="flagged_lessons_blocked",
        )

    # Deduplicate guidance lines deterministically without mutating prior instructions.
    existing_lines = {ln.strip() for ln in prior["instructions"].splitlines() if ln.strip()}
    added_lines: list[str] = []
    for lesson in sorted(validated_lessons, key=lambda x: str(x["lesson_id"])):
        bullet = f"- [{lesson['lesson_id']}] {lesson['corrected_guidance']}"
        if bullet.strip() not in existing_lines and lesson["corrected_guidance"].strip() not in existing_lines:
            added_lines.append(bullet)

    if added_lines:
        base_txt = prior["instructions"].rstrip()
        sep = "\n\n" if base_txt else ""
        proposed_instructions = f"{base_txt}{sep}## Grove Lessons (data-only guidance)\n" + "\n".join(added_lines)
    else:
        proposed_instructions = prior["instructions"]

    if len(proposed_instructions.encode("utf-8")) > MAX_INSTRUCTION_BYTES:
        raise TargetFailure(
            "truncated",
            f"Proposed instructions exceed {MAX_INSTRUCTION_BYTES} byte budget",
            operation="propose_tool_instruction_revision",
        )

    cand_sha = sha256_hex(proposed_instructions)
    cand_version = prior["version"] + 1
    cand_rev_id = (
        _sanitize_plain_text(candidate_revision_id, field_name="candidate_revision_id", max_bytes=128)
        if candidate_revision_id
        else f"{prior['tool_name']}@r{cand_version}"
    )
    lesson_ids = [str(l["lesson_id"]) for l in sorted(validated_lessons, key=lambda x: str(x["lesson_id"]))]
    proposal_id = f"grove-rev-{sha256_hex(canonical_json({'base': prior['sha256'], 'cand': cand_sha, 'lessons': lesson_ids}))[:12]}"

    proposal = {
        "schema": GROVE_PROPOSAL_SCHEMA,
        "proposal_id": proposal_id,
        "tool_name": prior["tool_name"],
        "base_revision_id": prior["revision_id"],
        "base_sha256": prior["sha256"],
        "candidate_revision_id": cand_rev_id,
        "candidate_version": cand_version,
        "candidate_sha256": cand_sha,
        "proposed_instructions": proposed_instructions,
        "added_guidance_lines": added_lines,
        "added_line_count": len(added_lines),
        "lesson_ids": lesson_ids,
        "skipped_flagged_lesson_ids": skipped_flagged,
        "source_example_ids": sorted(source_example_ids),
        "rollback_target": dict(prior),
        "status": "proposed",
        "auto_adopted": False,
        "executable": False,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="grove_revision_proposal",
        facets={
            "grove_revision_proposal": make_facet(
                "grove_revision_proposal",
                proposal,
                coverage=CoverageDeclaration.complete("reflection"),
                item_count=len(lesson_ids),
            )
        },
        signatures=[make_signature("grove_proposal", proposal_id, {"tool": prior["tool_name"], "added_lines": len(added_lines)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(proposal)),
    )


def _coerce_score(value: Any, *, field_name: str, example_id: str) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise TargetFailure(
            "malformed",
            f"Invalid numeric/boolean score for {field_name} on example {example_id!r}: {value!r}",
            operation="evaluate_grove_ab_test",
        ) from exc
    if not math.isfinite(score):
        raise TargetFailure(
            "malformed",
            f"Non-finite score for {field_name} on example {example_id!r}: {score!r}",
            operation="evaluate_grove_ab_test",
        )
    return score


def evaluate_grove_ab_test(
    proposal: dict[str, Any],
    held_out_examples: Sequence[dict[str, Any]],
    *,
    training_example_ids: Sequence[str] = (),
    touched_paths: Sequence[str] = (),
    confidence_level: float = 0.95,
    min_lower_bound: float = 0.0,
    min_samples: int = 2,
    active_is_candidate: bool = False,
    source_label: str = "<grove_ab_gate>",
) -> dict[str, Any]:
    """Paired A/B test on unseen held-out examples; ships ONLY if mean_delta > 0 and CI lower bound > min_lower_bound >= 0."""
    assert_no_test_leakage(touched_paths)
    active_cand = _require_strict_bool(
        active_is_candidate,
        field_name="active_is_candidate",
        operation="evaluate_grove_ab_test",
    )
    gate_floor = _require_non_negative_float(
        min_lower_bound,
        field_name="min_lower_bound",
        operation="evaluate_grove_ab_test",
    )
    if not isinstance(proposal, dict) or proposal.get("schema") != GROVE_PROPOSAL_SCHEMA:
        raise TargetFailure("malformed", f"Expected proposal with schema {GROVE_PROPOSAL_SCHEMA!r}", operation="evaluate_grove_ab_test")
    if not held_out_examples:
        raise TargetFailure("selection", "At least one unseen held-out example is required", operation="evaluate_grove_ab_test")
    if min_samples < 2:
        raise TargetFailure("selection", f"min_samples must be >= 2 for CI estimation, got {min_samples}", operation="evaluate_grove_ab_test")

    seen_ids = {str(x).strip() for x in training_example_ids if str(x).strip()}
    seen_ids |= {str(x).strip() for x in (proposal.get("source_example_ids") or []) if str(x).strip()}

    baseline_scores: list[float] = []
    candidate_scores: list[float] = []
    diffs: list[float] = []
    example_ids: set[str] = set()
    example_records: list[dict[str, Any]] = []

    for idx, ex in enumerate(held_out_examples):
        if not isinstance(ex, dict):
            raise TargetFailure("malformed", f"Held-out example at index {idx} must be an object", operation="evaluate_grove_ab_test")
        ex_id = _sanitize_plain_text(ex.get("example_id") or f"ex-{idx + 1:03d}", field_name="example_id", max_bytes=256)
        if ex_id in example_ids:
            raise TargetFailure("conflict", f"Duplicate held-out example_id {ex_id!r}", operation="evaluate_grove_ab_test")
        split_label = str(ex.get("split") or "held_out").strip().lower()
        if split_label in ("train", "training", "seen", "dev_seen"):
            raise TargetFailure(
                "integrity",
                f"Example {ex_id!r} belongs to non-held-out split {split_label!r}; unseen evaluation required.",
                operation="evaluate_grove_ab_test",
                integrity_check="unseen_held_out_only",
            )
        if ex_id in seen_ids:
            raise TargetFailure(
                "integrity",
                f"Held-out example {ex_id!r} leaked from training/correction examples.",
                operation="evaluate_grove_ab_test",
                integrity_check="unseen_held_out_only",
            )
        example_ids.add(ex_id)

        b_raw = ex["baseline_score"] if "baseline_score" in ex else ex.get("baseline_passed")
        c_raw = ex["candidate_score"] if "candidate_score" in ex else ex.get("candidate_passed")
        b_score = _coerce_score(b_raw, field_name="baseline_score", example_id=ex_id)
        c_score = _coerce_score(c_raw, field_name="candidate_score", example_id=ex_id)
        diff = c_score - b_score
        baseline_scores.append(b_score)
        candidate_scores.append(c_score)
        diffs.append(diff)
        example_records.append({
            "example_id": ex_id,
            "baseline_score": round(b_score, 6),
            "candidate_score": round(c_score, 6),
            "delta": round(diff, 6),
        })

    n = len(diffs)
    mean_base = sum(baseline_scores) / n
    mean_cand = sum(candidate_scores) / n
    mean_delta = sum(diffs) / n
    wins = sum(1 for d in diffs if d > 0.0)
    ties = sum(1 for d in diffs if d == 0.0)
    losses = sum(1 for d in diffs if d < 0.0)

    variance: float | None = None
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

    # Gate strictly on mean_delta > 0 and CI lower bound > min_lower_bound (>= 0); regress => rollback.
    rollback_target = proposal["rollback_target"]
    if n < min_samples or ci_lower is None or ci_upper is None:
        decision = "no_ship_insufficient_samples"
        ship = False
        rollback = False
        reason = f"Sample count {n} < min_samples {min_samples}; cannot compute reliable confidence interval."
    elif mean_delta < 0.0 or ci_upper < 0.0:
        decision = "rollback_regression"
        ship = False
        rollback = True
        reason = (
            f"Regression detected on unseen held-out set (mean_delta={mean_delta:.4f}, "
            f"CI=[{ci_lower:.4f}, {ci_upper:.4f}]); rollback to {rollback_target['revision_id']}."
        )
    elif mean_delta > 0.0 and ci_lower > gate_floor:
        decision = "ship"
        ship = True
        rollback = False
        reason = (
            f"mean_delta {mean_delta:.4f} > 0 and CI lower bound {ci_lower:.4f} > gate {gate_floor:.4f} at "
            f"{int(round(confidence_level * 100))}% confidence (CI=[{ci_lower:.4f}, {ci_upper:.4f}])."
        )
    elif mean_delta == 0.0:
        decision = "no_ship_no_improvement"
        ship = False
        rollback = False
        reason = f"No improvement on unseen held-out set (mean_delta=0.0000, CI=[{ci_lower:.4f}, {ci_upper:.4f}])."
    else:
        decision = "no_ship_inconclusive"
        ship = False
        rollback = False
        reason = (
            f"CI lower bound {ci_lower:.4f} <= gate {gate_floor:.4f} at {int(round(confidence_level * 100))}% "
            f"confidence (mean_delta={mean_delta:.4f}, CI=[{ci_lower:.4f}, {ci_upper:.4f}])."
        )

    if ship:
        active_revision = {
            "revision_id": proposal["candidate_revision_id"],
            "tool_name": proposal["tool_name"],
            "version": proposal["candidate_version"],
            "instructions": proposal["proposed_instructions"],
            "sha256": proposal["candidate_sha256"],
        }
    else:
        active_revision = dict(rollback_target)

    gate_data = {
        "schema": GROVE_AB_GATE_SCHEMA,
        "proposal_id": proposal["proposal_id"],
        "tool_name": proposal["tool_name"],
        "base_revision_id": proposal["base_revision_id"],
        "base_sha256": proposal["base_sha256"],
        "candidate_revision_id": proposal["candidate_revision_id"],
        "candidate_sha256": proposal["candidate_sha256"],
        "sample_count": n,
        "min_samples": min_samples,
        "confidence_level": round(float(confidence_level), 2),
        "min_lower_bound": gate_floor,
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
        "ship": ship,
        "rollback": rollback,
        "rollback_from_active": bool(rollback and active_cand),
        "restored_revision_id": rollback_target["revision_id"] if rollback else None,
        "decision": decision,
        "reason": reason,
        "active_revision": active_revision,
        "rollback_target": dict(rollback_target),
        "lesson_ids": list(proposal["lesson_ids"]),
        "examples": example_records,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="grove_ab_gate",
        facets={
            "grove_ab_gate": make_facet(
                "grove_ab_gate",
                gate_data,
                coverage=CoverageDeclaration.complete("reflection"),
                item_count=n,
            )
        },
        signatures=[make_signature("grove_ab_gate", decision, {"proposal_id": proposal["proposal_id"], "ship": ship, "rollback": rollback})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(gate_data)),
    )


def evaluate_grove_scorecard_gate(
    proposal: dict[str, Any],
    *,
    scorecard: dict[str, Any] | None,
    contract: dict[str, Any] | None,
    expected_capability_id: str | None = None,
    now_utc: str | None = None,
    fleet_scope_score: dict[str, Any] | None = None,
    source_label: str = "<grove_scorecard_gate>",
) -> dict[str, Any]:
    """Gate a Grove promotion proposal on a verified capability-contract scorecard (lower bound > threshold)."""
    if not isinstance(proposal, dict) or proposal.get("schema") != GROVE_PROPOSAL_SCHEMA:
        raise TargetFailure("malformed", f"Expected proposal with schema {GROVE_PROPOSAL_SCHEMA!r}", operation="evaluate_grove_scorecard_gate")

    if contract is None:
        gate_data: dict[str, Any] = {
            "schema": GROVE_SCORECARD_GATE_SCHEMA,
            "proposal_id": proposal["proposal_id"],
            "tool_name": proposal["tool_name"],
            "capability_id": expected_capability_id,
            "ship": False,
            "decision": "no_ship_contract_unknown",
            "contract_status": "unknown",
            "contract_hash": None,
            "scorecard_status": "unknown",
            "scorecard_hash": None,
            "scorecard_seal": None,
            "score_interval": None,
            "pass_threshold": None,
            "case_count": 0,
            "min_cases": None,
            "rejected_hypothesis_count": 0,
            "leakage_detected": False,
            "reasons": ["no_contract_declared"],
            "absence_claimable": False,
        }
        cov = CoverageDeclaration(scope="reflection", status="unknown", omitted_count=1)
    elif scorecard is None:
        gate_data = {
            "schema": GROVE_SCORECARD_GATE_SCHEMA,
            "proposal_id": proposal["proposal_id"],
            "tool_name": proposal["tool_name"],
            "capability_id": expected_capability_id or contract.get("capability_id"),
            "ship": False,
            "decision": "no_ship_scorecard_missing",
            "contract_status": "contracted",
            "contract_hash": contract.get("contract_hash"),
            "scorecard_status": "incomplete",
            "scorecard_hash": None,
            "scorecard_seal": None,
            "score_interval": None,
            "pass_threshold": (contract.get("eval_surface") or {}).get("pass_threshold"),
            "case_count": 0,
            "min_cases": (contract.get("eval_surface") or {}).get("min_cases"),
            "rejected_hypothesis_count": 0,
            "leakage_detected": False,
            "reasons": ["missing_scorecard"],
            "absence_claimable": False,
        }
        cov = CoverageDeclaration(scope="reflection", status="partial", omitted_count=1)
    else:
        try:
            sc = verify_capability_scorecard(
                scorecard,
                contract=contract,
                expected_capability_id=expected_capability_id,
                now_utc=now_utc,
                fleet_scope_score=fleet_scope_score,
            )
        except CapabilityContractFailure as exc:
            kind_map = {"malformed": "malformed", "conflict": "conflict", "integrity": "integrity", "access": "access", "selection": "selection"}
            raise TargetFailure(
                kind_map.get(exc.failure_kind, "integrity"),
                exc.reason,
                operation="evaluate_grove_scorecard_gate",
                integrity_check=exc.integrity_check,
            ) from exc

        ship = bool(sc["promotion_eligible"])
        sst = str(sc["status"])
        scope_st = sc.get("fleet_scope_status")
        if ship:
            decision = "ship"
            cov = CoverageDeclaration.complete("reflection")
        elif sst == "blocked":
            decision = "no_ship_scorecard_blocked"
            cov = CoverageDeclaration(scope="reflection", status="partial", omitted_count=1)
        elif sst == "incomplete":
            decision = "no_ship_scorecard_incomplete"
            cov = CoverageDeclaration(scope="reflection", status="partial", omitted_count=1)
        elif sst == "stale":
            decision = "no_ship_scorecard_stale"
            cov = CoverageDeclaration(scope="reflection", status="unknown", omitted_count=1)
        elif sst == "unknown":
            decision = "no_ship_scorecard_unknown"
            cov = CoverageDeclaration(scope="reflection", status="unknown", omitted_count=1)
        elif sst == "passed" and sc.get("cost_status") != "complete":
            decision = "no_ship_cost_unknown"
            cov = CoverageDeclaration(scope="reflection", status="partial", omitted_count=1)
        elif sst == "passed" and scope_st is not None and scope_st != "adherent":
            decision = f"no_ship_scope_{scope_st}"
            cov = CoverageDeclaration(scope="reflection", status="unknown" if scope_st in ("unmeasured", "unknown", "stale") else "partial", omitted_count=1)
        else:
            decision = "no_ship_below_threshold"
            cov = CoverageDeclaration.complete("reflection")

        gate_data = {
            "schema": GROVE_SCORECARD_GATE_SCHEMA,
            "proposal_id": proposal["proposal_id"],
            "tool_name": proposal["tool_name"],
            "capability_id": sc["capability_id"],
            "ship": ship,
            "decision": decision,
            "contract_status": "contracted",
            "contract_hash": sc["contract_hash"],
            "scorecard_status": sst,
            "cost_status": sc.get("cost_status", "unknown"),
            "scorecard_hash": sc["scorecard_hash"],
            "scorecard_seal": sc["scorecard_seal"],
            "score_interval": sc["score_interval"],
            "pass_threshold": sc["pass_threshold"],
            "case_count": sc["counts"]["total_cases"],
            "min_cases": sc["min_cases"],
            "rejected_hypothesis_count": sc["rejected_hypothesis_count"],
            "leakage_detected": sc["leakage_detected"],
            "reasons": list(sc["reasons"]),
            "absence_claimable": False,
            **({"fleet_scope_status": scope_st, "fleet_scope_score_seal": sc.get("fleet_scope_score_seal")} if scope_st is not None else {}),
        }

    return make_envelope(
        target_path=source_label,
        detected_kind="grove_scorecard_gate",
        facets={
            "grove_scorecard_gate": make_facet(
                "grove_scorecard_gate",
                gate_data,
                coverage=cov,
                item_count=gate_data["case_count"],
            )
        },
        signatures=[
            make_signature(
                "grove_scorecard_gate",
                gate_data["decision"],
                {
                    "proposal_id": proposal["proposal_id"],
                    "ship": gate_data["ship"],
                    "scorecard_status": gate_data["scorecard_status"],
                },
            )
        ],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(gate_data)),
    )


def rollback_grove_revision(
    state: dict[str, Any],
    *,
    reason: str = "regression_on_held_out",
    evidence_ref: str | None = None,
    source_label: str = "<grove_rollback>",
) -> dict[str, Any]:
    """Deterministically roll back an active tool-instruction revision to its prior snapshot."""
    if not isinstance(state, dict):
        raise TargetFailure("malformed", "Rollback state must be a JSON object", operation="rollback_grove_revision")
    active = _normalize_revision(state.get("active_revision") or {}, label="active_revision")
    history = list(state.get("history") or [])
    prior_raw = state.get("prior_revision")
    if prior_raw is None and history:
        prior_raw = history[-1]
    if prior_raw is None:
        raise TargetFailure("conflict", "No prior revision available for rollback", operation="rollback_grove_revision")

    prior = _normalize_revision(prior_raw, label="prior_revision")
    if prior["tool_name"] != active["tool_name"]:
        raise TargetFailure(
            "conflict",
            f"Prior revision tool {prior['tool_name']!r} does not match active tool {active['tool_name']!r}",
            operation="rollback_grove_revision",
        )
    if history and isinstance(history[-1], dict) and history[-1].get("revision_id") == prior["revision_id"]:
        remaining_history = history[:-1]
    else:
        remaining_history = history

    clean_reason = _sanitize_plain_text(reason, field_name="reason", max_bytes=1024) or "regression_on_held_out"
    event = {
        "rolled_back_from": active["revision_id"],
        "rolled_back_from_sha256": active["sha256"],
        "restored_revision_id": prior["revision_id"],
        "restored_sha256": prior["sha256"],
        "tool_name": prior["tool_name"],
        "reason": clean_reason,
        "evidence_ref": evidence_ref,
    }
    updated_state = {
        "schema": GROVE_STATE_SCHEMA,
        "tool_name": prior["tool_name"],
        "active_revision": prior,
        "history": remaining_history,
        "rollback_events": [*list(state.get("rollback_events") or []), event],
    }
    data = {
        **event,
        "rollback_applied": True,
        "state": updated_state,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="grove_rollback",
        facets={"grove_rollback": make_facet("grove_rollback", data, coverage=CoverageDeclaration.complete("reflection"), item_count=1)},
        signatures=[make_signature("grove_rollback", prior["revision_id"], {"from": active["revision_id"]})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(data)),
    )


def run_grove_cycle(
    manifest_or_path: dict[str, Any] | str | Path,
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run an end-to-end Grove reflection cycle and emit a sealed ``evo_core.pipeline_report/1``."""
    from .evo_bundle import export_knowledge_graph_triples, pack_evo_bundle

    b = budgets or Budgets()
    if isinstance(manifest_or_path, (str, Path)):
        mp = Path(manifest_or_path)
        manifest = bounded_read_json(mp, b.max_bytes, operation="run_grove_cycle")
        source_label = str(mp)
    elif isinstance(manifest_or_path, dict):
        manifest = manifest_or_path
        source_label = str(manifest.get("case_id") or "<grove_cycle>")
    else:
        raise TargetFailure("malformed", "Grove manifest must be a JSON object or path", operation="run_grove_cycle")

    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Grove manifest root must be a JSON object", operation="run_grove_cycle")

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Grove manifest missing required 'case_id'", operation="run_grove_cycle")

    touched_paths = list(manifest.get("touched_paths") or ())
    lessons_env = ingest_corrections_to_lessons(
        manifest.get("corrections") or [],
        touched_paths=touched_paths,
        source_label=f"{source_label}:corrections",
    )
    lessons_data = lessons_env["facets"]["grove_lessons"]["data"]

    allow_flagged = _require_strict_bool(
        manifest.get("allow_flagged_lessons", False),
        field_name="allow_flagged_lessons",
        operation="run_grove_cycle",
    )
    active_is_candidate = _require_strict_bool(
        manifest.get("active_is_candidate", False),
        field_name="active_is_candidate",
        operation="run_grove_cycle",
    )
    min_lower_bound = _require_non_negative_float(
        manifest.get("min_lower_bound", 0.0),
        field_name="min_lower_bound",
        operation="run_grove_cycle",
    )

    proposal_env = propose_tool_instruction_revision(
        manifest["prior_revision"],
        lessons_data["lessons"],
        candidate_revision_id=manifest.get("candidate_revision_id"),
        allow_flagged_lessons=allow_flagged,
        source_label=f"{source_label}:proposal",
    )
    proposal_data = proposal_env["facets"]["grove_revision_proposal"]["data"]

    gate_env = evaluate_grove_ab_test(
        proposal_data,
        manifest.get("held_out_examples") or [],
        training_example_ids=manifest.get("training_example_ids") or (),
        touched_paths=touched_paths,
        confidence_level=float(manifest.get("confidence_level", 0.95)),
        min_lower_bound=min_lower_bound,
        min_samples=int(manifest.get("min_samples", 2)),
        active_is_candidate=active_is_candidate,
        source_label=f"{source_label}:ab_gate",
    )
    gate_data = gate_env["facets"]["grove_ab_gate"]["data"]

    envelopes = [lessons_env, proposal_env, gate_env]
    scorecard_gate_summary: dict[str, Any] | None = None
    effective_ship = bool(gate_data["ship"])
    effective_decision = str(gate_data["decision"])
    effective_active_id = str(gate_data["active_revision"]["revision_id"])

    if "capability_contract" in manifest or "scorecard" in manifest:
        sc_gate_env = evaluate_grove_scorecard_gate(
            proposal_data,
            scorecard=manifest.get("scorecard"),
            contract=manifest.get("capability_contract"),
            expected_capability_id=manifest.get("capability_id"),
            now_utc=manifest.get("now_utc"),
            fleet_scope_score=manifest.get("fleet_scope_score"),
            source_label=f"{source_label}:scorecard_gate",
        )
        envelopes.append(sc_gate_env)
        sc_gate_data = sc_gate_env["facets"]["grove_scorecard_gate"]["data"]
        scorecard_gate_summary = {
            "decision": sc_gate_data["decision"],
            "ship": sc_gate_data["ship"],
            "contract_status": sc_gate_data["contract_status"],
            "scorecard_status": sc_gate_data["scorecard_status"],
            "score_interval": sc_gate_data["score_interval"],
            "pass_threshold": sc_gate_data["pass_threshold"],
            "leakage_detected": sc_gate_data["leakage_detected"],
            "absence_claimable": False,
        }
        if not sc_gate_data["ship"]:
            effective_ship = False
            effective_decision = str(sc_gate_data["decision"])
            effective_active_id = str(proposal_data["rollback_target"]["revision_id"])

    rollback_summary: dict[str, Any] | None = None
    if gate_data["rollback"] and active_is_candidate:
        current_active = {
            "revision_id": proposal_data["candidate_revision_id"],
            "tool_name": proposal_data["tool_name"],
            "version": proposal_data["candidate_version"],
            "instructions": proposal_data["proposed_instructions"],
            "sha256": proposal_data["candidate_sha256"],
        }
        rb_env = rollback_grove_revision(
            {
                "active_revision": current_active,
                "prior_revision": proposal_data["rollback_target"],
                "history": [proposal_data["rollback_target"]],
            },
            reason=gate_data["reason"],
            evidence_ref=gate_env["evidence_id"],
            source_label=f"{source_label}:rollback",
        )
        envelopes.append(rb_env)
        rb_data = rb_env["facets"]["grove_rollback"]["data"]
        rollback_summary = {k: v for k, v in rb_data.items() if k != "state"}

    bundle = pack_evo_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or "Grove reflection cycle"))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "evo_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "grove_summary": {
            "lesson_count": lessons_data["lesson_count"],
            "flagged_count": lessons_data["flagged_count"],
            "proposal_id": proposal_data["proposal_id"],
            "tool_name": proposal_data["tool_name"],
            "base_revision_id": proposal_data["base_revision_id"],
            "candidate_revision_id": proposal_data["candidate_revision_id"],
            "decision": effective_decision,
            "ship": effective_ship,
            "rollback": gate_data["rollback"],
            "mean_delta": gate_data["mean_delta"],
            "ci_lower": gate_data["ci_lower"],
            "ci_upper": gate_data["ci_upper"],
            "confidence_level": gate_data["confidence_level"],
            "min_lower_bound": gate_data["min_lower_bound"],
            "active_revision_id": effective_active_id,
            "rollback_detail": rollback_summary,
            **({"scorecard_gate": scorecard_gate_summary} if scorecard_gate_summary is not None else {}),
        },
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
