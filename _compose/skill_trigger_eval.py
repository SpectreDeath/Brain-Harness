"""Skills2 #8 — Skill trigger / routing eval with abstention.

Pure-stdlib offline evaluator for skill-routing precision, recall, near-miss
abstention, leakage blocking, and inventory completeness. Concept mined from
Addy Osmani's eval framework and ``using-agent-skills``
(``skills2-mining-2026-12-27.md`` #8); original implementation, zero external
code/text copied, zero new dependencies, no lifecycle pack adopted. Manifests
are parsed strictly as inert JSON and never executed.

Core invariants:
- **Three explicit inventories (a list is a denominator)**:
  1. Declared skill inventory (``skill_inventory``) with per-skill declared
     ``trigger_cues``, ``skill_text``, and expected case counts per class
     (``should_trigger``, ``should_not``, ``near_miss``).
  2. Per-skill case inventory (``cases``) verified against declared expected
     counts in both directions; missing/empty observed cases or empty
     ``should_not``/``near_miss`` classes yield ``unknown`` for that skill,
     never clean/routing-verified.
  3. Matched-shape / cue inventory checked directly against ``request_text``
     and declared ``trigger_cues``. Out-of-inventory punctuation/case variants,
     synonym/alias variants, paraphrases, and undeclared payload shapes
     (URL/path/version/digits/quoted value) fail closed or remain ``unknown``,
     never silent clean.
- **Interval-gated precision & recall**: Wilson 95% lower bounds (floored bps)
  gate both precision and recall per skill. Point estimates never override
  below-floor lower bounds.
- **Abstention on near-tie or below-floor scores**: routing a skill when
  ``top_score_bps < min_score_floor_bps`` or
  ``top_score_bps - runner_up_score_bps < min_tie_margin_bps`` refuses as
  ``below_floor_routed_refused`` / ``near_tie_routed_refused``.
- **Leakage blocked**: request text overlapping the skill body blocks as
  ``case_leakage_refused``.
- **Inventory weakening blocked**: caller-supplied inventories or policies
  narrower than a declared ``reference_inventory`` or policy floors refuse as
  ``inventory_weakened_refused``.
- **Duplicate/ghost protection**: duplicate semantic cases under second IDs
  dedupe and refuse; ghost skill IDs and ghost matched cues refuse.
- **Unmeasured skills share & fleet claim gate**: reported explicitly; fleet /
  whole-scope claims exceeding ``max_unmeasured_skills_bps`` block.
- **Unkeyed SHA-256 seals** (``stepl:``, ``stesi:``, ``stecr:``, ``steev:``):
  tamper-evident checksums, declared as recorded claims not attestation.
  Verifier, KG export, and projections re-derive from source records when
  supplied and cross-check summary against per-skill/per-case audits on
  no-source surfaces.
- **Absence never claimable**: ``absence_claimable: false`` on every record,
  skill audit, case audit, report, projection, and KG triple. Unknown is never
  safe, absent, unrestricted, or complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "skill_trigger_eval.policy/1"
SKILL_INVENTORY_SCHEMA = "skill_trigger_eval.skill_inventory/1"
CASE_RECORD_SCHEMA = "skill_trigger_eval.case_record/1"
EVALUATION_SCHEMA = "skill_trigger_eval.evaluation/1"
KG_TRIPLES_SCHEMA = "skill_trigger_eval.kg_triples/1"

POLICY_SEAL_PREFIX = "stepl:"
INVENTORY_SEAL_PREFIX = "stesi:"
CASE_SEAL_PREFIX = "stecr:"
EVAL_SEAL_PREFIX = "steev:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_skill_router_hook",
    "live_llm_trigger_probe",
    "live_agent_transcript_stream",
    "live_ide_skill_launcher",
)

CASE_CLASSES: tuple[str, ...] = ("should_trigger", "should_not", "near_miss")
VERDICTS: tuple[str, ...] = (
    "routing_verified_complete",
    "partial_routing_gaps",
    "unknown_incomplete",
    "blocked_routing_violation",
)
SHAPE_CLASSES: tuple[str, ...] = ("url", "path", "version", "digits", "quoted_value")

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "verified",
        "routing_verified",
        "safe",
        "trigger",
        "should_trigger",
        "matched",
        "fleet_verified",
        "all_verified",
        "approved",
        "pass",
        "ok",
        "production_ready",
    }
)
TRIGGER_CLAIM_LABELS: frozenset[str] = frozenset({"trigger", "should_trigger", "matched"})
ABSTAIN_CLAIM_LABELS: frozenset[str] = frozenset({"abstain", "no_match", "should_not", "near_miss", "none"})

# Small deterministic synonym/alias groups for detecting out-of-inventory phrasing.
_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"audit", "inspect", "review", "examine"}),
    frozenset({"build", "create", "scaffold", "generate"}),
    frozenset({"deploy", "ship", "launch", "release"}),
    frozenset({"debug", "diagnose", "troubleshoot", "investigate"}),
    frozenset({"migrate", "port", "convert", "move"}),
    frozenset({"summarize", "condense", "digest", "recap"}),
    frozenset({"validate", "verify", "check", "confirm"}),
    frozenset({"query", "search", "lookup", "fetch"}),
    frozenset({"patch", "fix", "repair", "remediate"}),
    frozenset({"trace", "track", "follow", "monitor"}),
)
_SYNONYM_MAP: dict[str, frozenset[str]] = {}
for _grp in _SYNONYM_GROUPS:
    for _tok in _grp:
        _SYNONYM_MAP[_tok] = _grp - {_tok}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_skill_router_hook, live_llm_trigger_probe, live_agent_transcript_stream, and live_ide_skill_launcher are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (stepl:/stesi:/stecr:/steev:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded claims from offline evaluations, not live router telemetry or model-provider attestations.",
    "Synonym/alias and paraphrase detection uses deterministic stdlib token/stem heuristics; arbitrary semantic equivalence outside declared cues and tracked groups is out of scope.",
    "No-source verification/export validates seal and internal summary-to-audit cross-checks only (seal_and_shape_only_not_source_rederived); full source re-derivation requires raw skill_inventory and cases.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

WILSON_Z_95 = 1.959963984540054
MAX_FUTURE_SKEW_SECONDS = 300
MAX_TEXT_LEN = 2048
MAX_SKILL_TEXT_LEN = 4096
MAX_CUE_LEN = 128
MAX_SKILLS_HARD = 256
MAX_CASES_HARD = 4096
MAX_CUES_HARD = 128
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60
LEAKAGE_MIN_FULL_CHARS = 12
LEAKAGE_MIN_NGRAM_WORDS = 5

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_leakage",
    "allow_near_tie_route",
    "allow_below_floor_route",
    "allow_empty_inventory",
    "allow_weakened_inventory",
    "allow_drop_should_not",
    "allow_drop_near_miss",
    "allow_unmeasured_fleet_claim",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_unverified_complete",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_skills",
    "max_cases",
    "max_staleness_seconds",
    "min_precision_lower_bps",
    "min_recall_lower_bps",
    "min_score_floor_bps",
    "min_tie_margin_bps",
    "max_unmeasured_skills_bps",
    "min_expected_cases_per_class",
    "min_cues_per_skill",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_leakage": False,
    "allow_near_tie_route": False,
    "allow_below_floor_route": False,
    "allow_empty_inventory": False,
    "allow_weakened_inventory": False,
    "allow_drop_should_not": False,
    "allow_drop_near_miss": False,
    "allow_unmeasured_fleet_claim": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_unverified_complete": False,
    "allow_live_surface_probe": False,
    "max_skills": 128,
    "max_cases": 2048,
    "max_staleness_seconds": 86_400,
    "min_precision_lower_bps": 6000,
    "min_recall_lower_bps": 6000,
    "min_score_floor_bps": 6000,
    "min_tie_margin_bps": 1000,
    "max_unmeasured_skills_bps": 0,
    "min_expected_cases_per_class": 1,
    "min_cues_per_skill": 1,
}

REQUIRED_SKILL_KEYS: frozenset[str] = frozenset(
    {
        "skill_id",
        "trigger_cues",
        "expected_should_trigger",
        "expected_should_not",
        "expected_near_miss",
        "skill_text",
    }
)
OPTIONAL_SKILL_KEYS: frozenset[str] = frozenset({"declared_shape_classes"})
ALLOWED_SKILL_KEYS: frozenset[str] = REQUIRED_SKILL_KEYS | OPTIONAL_SKILL_KEYS

REQUIRED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "skills",
        "inventory_seal",
    }
)

REQUIRED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "run_id",
        "target_skill_id",
        "case_class",
        "request_text",
        "routed_skill_id",
        "top_score_bps",
        "runner_up_score_bps",
        "matched_cues",
        "recorded_at_utc",
        "case_seal",
    }
)
OPTIONAL_CASE_KEYS: frozenset[str] = frozenset({"declared_trigger_label"})
ALLOWED_CASE_KEYS: frozenset[str] = REQUIRED_CASE_KEYS | OPTIONAL_CASE_KEYS

REQUIRED_CASE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "case_id",
        "target_skill_id",
        "case_class",
        "routed_skill_id",
        "top_score_bps",
        "runner_up_score_bps",
        "outcome",
        "exact_cue_matches",
        "out_of_inventory_shapes",
        "undeclared_shape_classes",
        "leakage_detected",
        "abstained_on_uncertainty",
        "case_status",
        "absence_claimable",
    }
)

REQUIRED_SKILL_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "skill_id",
        "expected_should_trigger",
        "expected_should_not",
        "expected_near_miss",
        "observed_should_trigger",
        "observed_should_not",
        "observed_near_miss",
        "tp",
        "fp",
        "fn",
        "tn",
        "near_miss_abstained",
        "near_miss_false_trigger",
        "precision_bps",
        "precision_lower_bps",
        "recall_bps",
        "recall_lower_bps",
        "leakage_count",
        "out_of_inventory_case_count",
        "inventory_mismatch",
        "skill_status",
        "absence_claimable",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_skill_count",
        "declared_total_skills",
        "measured_skill_count",
        "unmeasured_skill_count",
        "unmeasured_skills_bps",
        "blocked_skill_count",
        "verified_skill_count",
        "expected_case_total",
        "raw_case_count",
        "unique_case_count",
        "duplicate_case_count",
        "ghost_skill_ref_count",
        "ghost_cue_count",
        "leakage_case_count",
        "near_tie_routed_count",
        "below_floor_routed_count",
        "out_of_inventory_case_count",
        "undeclared_shape_case_count",
        "near_miss_total_count",
        "near_miss_abstained_count",
        "near_miss_false_trigger_count",
        "unsealed_record_count",
        "stale_record_count",
        "future_record_count",
        "missing_gate_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "inventory_id",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "skill_audits",
        "case_audits",
        "unmeasured_skill_ids",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_skills",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_records_only",
        "manifest_parsed_never_executed",
        "live_probe_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$")
_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_URL_SHAPE_RE = re.compile(r"https?://[^\s\"'<>`\)\]]+")
_WIN_PATH_SHAPE_RE = re.compile(r"[A-Za-z]:\\(?:[A-Za-z0-9._-]+\\)+[A-Za-z0-9._-]+")
_UNIX_PATH_SHAPE_RE = re.compile(r"(?<![A-Za-z0-9_])(?:\.\.?/|/)[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")
_VERSION_SHAPE_RE = re.compile(r"(?<![A-Za-z0-9_])v?\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9._-]+)?(?![A-Za-z0-9_])")
_DIGITS_SHAPE_RE = re.compile(r"(?<![A-Za-z0-9_.])\d+(?![A-Za-z0-9_.])")
_QUOTED_SHAPE_RE = re.compile(r'"[^"\n]{1,128}"|\'[^\'\n]{1,128}\'')
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b")
_UNIX_HOME_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+(?:/[^\s]*)?")
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s]*)?")
_HOST_TLD_RE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|dev|internal|local|lan|xyz)\b", re.IGNORECASE)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16})\b")
_APOSTROPHE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u02bc": "'",
        "\u2032": "'",
        "\uff07": "'",
    }
)


class SkillTriggerEvalFailure(ValueError):
    """Typed failure for Skills2 #8 skill trigger/routing eval validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {"all_skills", "full_fleet", "fleet", "whole", "all", "full_suite", "full_run"}:
        return True
    return is_fleet_whole_scope(scope)


def _int_bps(num: int, den: int) -> int:
    if den <= 0:
        return 0
    return (num * 10000 + den // 2) // den


def wilson_lower_bps(successes: int, total: int, z: float = WILSON_Z_95) -> int:
    """Conservative floored Wilson score lower bound in basis points [0, 10000]."""
    if total <= 0 or successes <= 0:
        return 0
    if successes > total:
        raise SkillTriggerEvalFailure("bound_error", f"successes={successes} exceeds total={total}")
    p_hat = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p_hat + z2 / (2.0 * total)
    rad = (p_hat * (1.0 - p_hat) + z2 / (4.0 * total)) / total
    spread = z * math.sqrt(max(0.0, rad))
    lower = max(0.0, min(1.0, (center - spread) / denom))
    return int(math.floor(lower * 10000.0 + 1e-12))


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SkillTriggerEvalFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise SkillTriggerEvalFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise SkillTriggerEvalFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except SkillTriggerEvalFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise SkillTriggerEvalFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise SkillTriggerEvalFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int:
    if type(val) is not int:
        raise SkillTriggerEvalFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise SkillTriggerEvalFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise SkillTriggerEvalFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise SkillTriggerEvalFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise SkillTriggerEvalFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise SkillTriggerEvalFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise SkillTriggerEvalFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=True)


def _redact_text(val: str) -> tuple[str, bool]:
    hit = False

    def _sub(pat: re.Pattern[str], repl: str, text: str) -> str:
        nonlocal hit
        new_text, n = pat.subn(repl, text)
        if n:
            hit = True
        return new_text

    out = _sub(_SECRET_TOKEN_RE, "[REDACTED_SECRET]", val)
    out = _sub(_EMAIL_RE, "[REDACTED_EMAIL]", out)
    out = _sub(_UNIX_HOME_RE, "[REDACTED_PATH]", out)
    out = _sub(_WIN_USER_RE, "[REDACTED_PATH]", out)
    out = _sub(_HOST_TLD_RE, "[REDACTED_HOST]", out)
    return out, hit


def _has_identifier_leak(val: str) -> bool:
    _, hit = _redact_text(val)
    return hit


def parse_iso_utc(val: Any, field: str) -> datetime:
    if type(val) is not str:
        raise SkillTriggerEvalFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise SkillTriggerEvalFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime(
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
            int(m.group(5)),
            int(m.group(6)),
            tzinfo=timezone.utc,
        )
    except ValueError as exc:
        raise SkillTriggerEvalFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SkillTriggerEvalFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SkillTriggerEvalFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise SkillTriggerEvalFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise SkillTriggerEvalFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise SkillTriggerEvalFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise SkillTriggerEvalFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_skills": (1, MAX_SKILLS_HARD),
        "max_cases": (1, MAX_CASES_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "min_precision_lower_bps": (5000, 10000),
        "min_recall_lower_bps": (5000, 10000),
        "min_score_floor_bps": (5000, 9900),
        "min_tie_margin_bps": (100, 5000),
        "max_unmeasured_skills_bps": (0, 2000),
        "min_expected_cases_per_class": (1, 100),
        "min_cues_per_skill": (1, 32),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise SkillTriggerEvalFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    body = {k: v for k, v in inv.items() if k != "inventory_seal"}
    return INVENTORY_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_case_seal(case: Mapping[str, Any]) -> str:
    body = {k: v for k, v in case.items() if k != "case_seal"}
    return CASE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _fold_punct_case(text: str) -> str:
    norm = text.translate(_APOSTROPHE_TRANS).lower()
    norm = re.sub(r"[-_]+", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def _semantic_dedupe_key(text: str) -> str:
    """Punctuation- and case-stripped semantic key for near-duplicate detection."""
    return " ".join(_WORD_RE.findall(_fold_punct_case(text)))


_PLACEHOLDER_CUE_EXACT: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "tba",
        "fixme",
        "wip",
        "xxx",
        "lorem",
        "ipsum",
        "lorem ipsum",
        "placeholder",
        "dummy",
        "temp",
        "tmp",
        "foo",
        "bar",
        "baz",
        "none",
        "null",
        "na",
        "n a",
        "sample",
        "example",
        "asdf",
        "qwerty",
    }
)
_PLACEHOLDER_CUE_PREFIX_RE = re.compile(r"^(?:todo|tbd|tba|fixme|wip|placeholder|lorem)\b")


def _is_placeholder_cue(cue: str) -> bool:
    folded = _fold_punct_case(cue)
    alnum = "".join(_WORD_RE.findall(folded))
    if len(alnum) <= 1:
        return True
    if folded in _PLACEHOLDER_CUE_EXACT or alnum in _PLACEHOLDER_CUE_EXACT:
        return True
    if _PLACEHOLDER_CUE_PREFIX_RE.match(folded):
        return True
    words = _WORD_RE.findall(folded)
    return bool(words and all(w in _PLACEHOLDER_CUE_EXACT for w in words))


def _is_degenerate_skill_text(text: str) -> bool:
    folded = _fold_punct_case(text)
    words = _WORD_RE.findall(folded)
    if not words:
        return True
    if folded in _PLACEHOLDER_CUE_EXACT:
        return True
    if all(w in _PLACEHOLDER_CUE_EXACT or len(w) <= 1 for w in words):
        return True
    if _PLACEHOLDER_CUE_PREFIX_RE.match(folded) and len(words) <= 4:
        return True
    return False


def _derived_shape_classes_for_skill(valid_cues: Sequence[str]) -> set[str]:
    derived: set[str] = set()
    for cue in valid_cues:
        derived.update(_detect_shape_classes(cue))
    return derived


def _detect_shape_classes(text: str) -> list[str]:
    found: set[str] = set()
    rem = text
    if _URL_SHAPE_RE.search(rem):
        found.add("url")
        rem = _URL_SHAPE_RE.sub(" ", rem)
    if _WIN_PATH_SHAPE_RE.search(rem) or _UNIX_PATH_SHAPE_RE.search(rem):
        found.add("path")
        rem = _WIN_PATH_SHAPE_RE.sub(" ", rem)
        rem = _UNIX_PATH_SHAPE_RE.sub(" ", rem)
    if _QUOTED_SHAPE_RE.search(rem):
        found.add("quoted_value")
        rem = _QUOTED_SHAPE_RE.sub(" ", rem)
    if _VERSION_SHAPE_RE.search(rem):
        found.add("version")
        rem = _VERSION_SHAPE_RE.sub(" ", rem)
    if _DIGITS_SHAPE_RE.search(rem):
        found.add("digits")
    return sorted(found)


_NEG_PHRASE_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"no\s+longer|fails?\s+to|failed\s+to|refrains?\s+from|refrained\s+from|"
    r"do\s+not|does\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|would\s+not|should\s+not|must\s+not|can\s+not|cannot|could\s+not|"
    r"may\s+not|might\s+not|instead\s+of|rather\s+than|"
    r"shut\s+down|shut\s+off|turn\s+off|switch\s+off|cut\s+off|cut\s+out|call\s+off|"
    r"back\s+out|hold\s+off|leave\s+out|opt\s+out|pull\s+out|rule\s+out|put\s+off|"
    r"break\s+off|phase\s+out|wind\s+down|give\s+up|step\s+back|stand\s+down|"
    r"keep\s+from|stay\s+away|steer\s+clear|pass\s+on|desists?\s+from|desisted\s+from|"
    r"abstains?\s+from|abstained\s+from|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't|"
    r"shouldn't|mustn't|couldn't|can't|haven't|hasn't|hadn't|"
    r"not|never|none|neither|nor|no|without|"
    r"avoid(?:s|ed|ing)?|forbid(?:s|den)?|prohibit(?:s|ed|ing)?|"
    r"deny|denies|denied|disable[sd]?|refuse[sd]?|stop(?:s|ped|ping)?|skip(?:s|ped|ping)?|"
    r"omit(?:s|ted|ting)?|exclude[sd]?|excluding|"
    r"cease[sd]?|ceasing|suspend(?:s|ed|ing)?|halt(?:s|ed|ing)?|quit(?:s|ting)?|"
    r"discontinue[sd]?|discontinuing|abort(?:s|ed|ing)?|cancel(?:s|ed|led|ing|ling)?|"
    r"terminate[sd]?|terminating|pause[sd]?|pausing|abandon(?:s|ed|ing)?|"
    r"desist(?:s|ed|ing)?|suppress(?:es|ed|ing)?|bypass(?:es|ed|ing)?|"
    r"ignore[sd]?|ignoring|dismiss(?:es|ed|ing)?|revoke[sd]?|revoking|"
    r"ban(?:s|ned|ning)?|block(?:s|ed|ing)?|drop(?:s|ped|ping)?|end(?:s|ed|ing)?|"
    r"withhold(?:s|ing)?|withheld|restrain(?:s|ed|ing)?|deter(?:s|red|ring)?|"
    r"prevent(?:s|ed|ing)?|hinder(?:s|ed|ing)?|bar(?:s|red|ring)?|"
    r"reject(?:s|ed|ing)?|decline[sd]?|declining|veto(?:es|ed|ing)?|"
    r"forgo(?:es|ing)?|forwent|eschew(?:s|ed|ing)?|abstain(?:s|ed|ing)?|"
    r"defer(?:s|red|ring)?|postpone[sd]?|postponing|delay(?:s|ed|ing)?|"
    r"shelve[sd]?|shelving|freeze[sd]?|freezing|froze|retire[sd]?|retiring|"
    r"deprecate[sd]?|deprecating|sunset(?:s|ted|ting)?|kill(?:s|ed|ing)?|"
    r"scrap(?:s|ped|ping)?|ditch(?:es|ed|ing)?|nix(?:es|ed|ing)?|quash(?:es|ed|ing)?|"
    r"curb(?:s|ed|ing)?|repudiate[sd]?|repudiating|undo(?:es|ing)?|undid|revert(?:s|ed|ing)?"
    r")(?![a-z0-9])"
)
# Affirmative/neutral request-frame tokens allowed immediately before a cue.
# Any unlisted verb/head word before a cue is treated as ambiguous polarity
# (fail-closed) rather than silently assumed affirmed.
_AFFIRMATIVE_FRAME_TOKENS: frozenset[str] = frozenset(
    {
        "please", "kindly", "can", "could", "would", "will", "shall", "may", "might",
        "must", "should", "need", "needs", "needed", "want", "wants", "wanted",
        "like", "help", "me", "us", "you", "we", "i", "it", "they", "them",
        "my", "our", "your", "their", "the", "a", "an", "this", "that", "these", "those",
        "to", "for", "of", "with", "on", "in", "at", "by", "from", "into", "as",
        "and", "or", "also", "then", "now", "next", "first", "just", "simply", "only",
        "always", "yes", "ok", "okay", "sure", "let", "lets", "let's", "go", "ahead",
        "do", "does", "did", "is", "are", "was", "were", "be", "been", "being",
        "if", "when", "while", "where", "after", "before", "once", "until", "since",
        "run", "runs", "running", "execute", "executes", "executing",
        "perform", "performs", "performing", "start", "starts", "starting",
        "begin", "begins", "beginning", "invoke", "invokes", "invoking",
        "trigger", "triggers", "triggering", "use", "uses", "using",
        "apply", "applies", "applying", "enable", "enables", "enabling",
        "include", "includes", "including", "continue", "continues", "continuing",
        "resume", "resumes", "resuming", "proceed", "proceeds", "proceeding",
        "ensure", "ensures", "ensuring", "try", "tries", "trying",
        "launch", "launches", "launching", "call", "calls", "calling",
        "open", "check", "verify", "validate", "assess", "review", "inspect",
        "audit", "analyze", "analyse", "scan", "test", "evaluate", "process",
    }
)
_NEG_PREFIX_RE = re.compile(r"^(?:dis|de|un|non|anti|counter|mis)[a-z]{3,}$")
_SAFE_NEG_PREFIX_WORDS: frozenset[str] = frozenset(
    {
        "decide", "declare", "decode", "define", "delegate", "deliver", "demonstrate",
        "deploy", "derive", "describe", "design", "detail", "detect", "determine",
        "develop", "debug", "discover", "discuss", "display", "document",
        "understand", "update", "upgrade", "upload", "unpack", "unify",
        "dispatch", "distribute", "device", "default", "desired",
    }
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$)|\?\s*|!\s*)")
_HYPHEN_FOLD_TRANS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-"})


def _classify_precue_word_relation(prefix_text: str) -> str:
    """Shape/relation polarity check for tokens immediately preceding a cue in its clause.

    Returns 'negated' for negative-prefix verbs, 'ambiguous' for any unclassified
    verb/head token before the cue, and 'affirmed' only when the clause starts at the
    cue or uses known affirmative/neutral request framing.
    """
    words = _WORD_RE.findall(prefix_text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_FOLD_TRANS).lower())
    if not words:
        return "affirmed"
    prev = words[-1]
    if prev in _SAFE_NEG_PREFIX_WORDS:
        return "affirmed"
    if _NEG_PREFIX_RE.match(prev):
        return "negated"
    if prev not in _AFFIRMATIVE_FRAME_TOKENS:
        return "ambiguous"
    # Check if an earlier head word in a short imperative lead-in is unclassified
    # (e.g. "Hold back on audit schema" where "on" is a preposition).
    for w in words[:-1]:
        if w in _SAFE_NEG_PREFIX_WORDS:
            continue
        if _NEG_PREFIX_RE.match(w):
            return "negated"
        if w not in _AFFIRMATIVE_FRAME_TOKENS:
            return "ambiguous"
    return "affirmed"


def _detect_cue_polarity(request_text: str, cue: str) -> str:
    """Return 'affirmed', 'negated', or 'ambiguous' for a cue occurrence in request_text."""
    norm_req = request_text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_FOLD_TRANS).lower()
    norm_cue = re.sub(r"\s+", " ", cue.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_FOLD_TRANS).lower()).strip()
    if not norm_cue:
        return "affirmed"
    cue_folded = _fold_punct_case(cue)
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(norm_req) if c.strip()]
    matched_clauses = [c for c in clauses if norm_cue in re.sub(r"\s+", " ", c) or (cue_folded and cue_folded in _fold_punct_case(c))]
    if not matched_clauses:
        matched_clauses = [norm_req]

    polarities: set[str] = set()
    for cl in matched_clauses:
        cl_norm = re.sub(r"\s+", " ", cl)
        cue_pos = cl_norm.find(norm_cue)
        if cue_pos == -1 and cue_folded:
            cue_pos = _fold_punct_case(cl_norm).find(cue_folded)
        neg_hits = list(_NEG_PHRASE_RE.finditer(cl_norm))
        if not neg_hits:
            if cue_pos > 0:
                polarities.add(_classify_precue_word_relation(cl_norm[:cue_pos]))
            else:
                polarities.add("affirmed")
            continue
        if len(neg_hits) >= 2:
            polarities.add("ambiguous")
            continue
        hit = neg_hits[0]
        if cue_pos == -1 or hit.start() <= cue_pos:
            polarities.add("negated")
        else:
            # Negation strictly after cue in same clause is ambiguous polarity unless cue itself is negated.
            polarities.add("ambiguous")

    if "ambiguous" in polarities:
        return "ambiguous"
    if "negated" in polarities and "affirmed" in polarities:
        return "ambiguous"
    if "negated" in polarities:
        return "negated"
    return "affirmed"


def _analyze_request_cues(request_text: str, trigger_cues: Sequence[str]) -> tuple[list[str], list[str]]:
    """Return (exact_cue_matches, out_of_inventory_shape_variants)."""
    exact: list[str] = []
    variants: set[str] = set()
    req_folded = _fold_punct_case(request_text)
    req_tokens = set(_WORD_RE.findall(req_folded))

    for cue in trigger_cues:
        if not cue:
            continue
        if cue in request_text:
            pol = _detect_cue_polarity(request_text, cue)
            if pol == "negated":
                variants.add(f"negated_cue:{cue}")
            elif pol == "ambiguous":
                variants.add(f"ambiguous_polarity_cue:{cue}")
            else:
                exact.append(cue)
            continue
        cue_folded = _fold_punct_case(cue)
        if cue_folded and cue_folded in req_folded:
            pol = _detect_cue_polarity(request_text, cue)
            if pol == "negated":
                variants.add(f"negated_cue:{cue}")
            elif pol == "ambiguous":
                variants.add(f"ambiguous_polarity_cue:{cue}")
            else:
                variants.add(f"punctuation_or_case_variant:{cue}")
            continue
        cue_words = _WORD_RE.findall(cue_folded)
        if not cue_words:
            continue
        # Check synonym/alias substitution of any cue word.
        if any(w in _SYNONYM_MAP and bool(_SYNONYM_MAP[w] & req_tokens) for w in cue_words):
            other_words = [w for w in cue_words if w not in _SYNONYM_MAP]
            if not other_words or any(ow in req_tokens for ow in other_words):
                variants.add(f"synonym_or_alias_variant:{cue}")
                continue
        # Check paraphrase form (reordered/split all-word match for 2-word cues, or >=50% overlap for 3+ word cues).
        unique_cw = set(cue_words)
        if len(unique_cw) == 2:
            if all(w in req_tokens for w in unique_cw):
                variants.add(f"paraphrase_variant:{cue}")
        elif len(unique_cw) >= 3:
            overlap = sum(1 for w in unique_cw if w in req_tokens)
            if overlap >= (len(unique_cw) + 1) // 2:
                variants.add(f"paraphrase_variant:{cue}")
    return sorted(set(exact)), sorted(variants)


def _detect_leakage(request_text: str, skill_text: str) -> bool:
    req_n = _fold_punct_case(request_text)
    sk_n = _fold_punct_case(skill_text)
    if not req_n or not sk_n:
        return False
    req_words = _WORD_RE.findall(req_n)
    if (len(req_n) >= LEAKAGE_MIN_FULL_CHARS or len(req_words) >= 3) and req_n in sk_n:
        return True
    if len(req_words) >= LEAKAGE_MIN_NGRAM_WORDS:
        sk_words = _WORD_RE.findall(sk_n)
        n = LEAKAGE_MIN_NGRAM_WORDS
        if len(sk_words) >= n:
            sk_ngrams = {tuple(sk_words[i : i + n]) for i in range(len(sk_words) - n + 1)}
            for i in range(len(req_words) - n + 1):
                if tuple(req_words[i : i + n]) in sk_ngrams:
                    return True
    return False


def _normalize_skill_obj(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SkillTriggerEvalFailure("type_error", f"skills[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_SKILL_KEYS)
    if unknown:
        raise SkillTriggerEvalFailure("unknown_key", f"Unknown key(s) in skills[{idx}]: {unknown}")
    missing = sorted(REQUIRED_SKILL_KEYS - set(raw.keys()))
    if missing:
        raise SkillTriggerEvalFailure("missing_field", f"skills[{idx}] missing required field(s): {missing}")
    sid = _require_clean_id(raw["skill_id"], f"skills[{idx}].skill_id")
    cues_raw = raw["trigger_cues"]
    if cues_raw is None:
        cues: list[str] = []
    elif not isinstance(cues_raw, list):
        raise SkillTriggerEvalFailure("type_error", f"skills[{idx}].trigger_cues must be a list or null")
    else:
        if len(cues_raw) > MAX_CUES_HARD:
            raise SkillTriggerEvalFailure("bound_error", f"skills[{idx}].trigger_cues exceeds {MAX_CUES_HARD}")
        cues = sorted({_require_text(c, f"skills[{idx}].trigger_cues[{j}]", max_len=MAX_CUE_LEN) for j, c in enumerate(cues_raw)})
    est = _require_strict_int(raw["expected_should_trigger"], f"skills[{idx}].expected_should_trigger", lo=0, hi=MAX_CASES_HARD)
    esn = _require_strict_int(raw["expected_should_not"], f"skills[{idx}].expected_should_not", lo=0, hi=MAX_CASES_HARD)
    enm = _require_strict_int(raw["expected_near_miss"], f"skills[{idx}].expected_near_miss", lo=0, hi=MAX_CASES_HARD)
    stext = _require_text(raw["skill_text"], f"skills[{idx}].skill_text", max_len=MAX_SKILL_TEXT_LEN, allow_empty=True)
    shapes_raw = raw.get("declared_shape_classes")
    if shapes_raw is None:
        shapes: list[str] = []
    elif not isinstance(shapes_raw, list):
        raise SkillTriggerEvalFailure("type_error", f"skills[{idx}].declared_shape_classes must be a list or null")
    else:
        for j, s in enumerate(shapes_raw):
            if type(s) is not str or s not in SHAPE_CLASSES:
                raise SkillTriggerEvalFailure("invalid_shape_class", f"skills[{idx}].declared_shape_classes[{j}] invalid: {s!r}")
        shapes = sorted(set(shapes_raw))
    out: dict[str, Any] = {
        "skill_id": sid,
        "trigger_cues": cues,
        "expected_should_trigger": est,
        "expected_should_not": esn,
        "expected_near_miss": enm,
        "skill_text": stext,
    }
    if "declared_shape_classes" in raw:
        out["declared_shape_classes"] = shapes
    return out


def build_skill_inventory(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    skills: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Construct a sealed skill_trigger_eval.skill_inventory/1 dict."""
    iid = _require_clean_id(inventory_id, "inventory.inventory_id")
    rid = _require_clean_id(run_id, "inventory.run_id")
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    if not isinstance(skills, Sequence) or isinstance(skills, (str, bytes)):
        raise SkillTriggerEvalFailure("type_error", "inventory.skills must be a sequence")
    norm_skills = sorted((_normalize_skill_obj(s, i) for i, s in enumerate(skills)), key=lambda x: x["skill_id"])
    inv: dict[str, Any] = {
        "schema": SKILL_INVENTORY_SCHEMA,
        "inventory_id": iid,
        "run_id": rid,
        "recorded_at_utc": recorded_at_utc,
        "skills": norm_skills,
    }
    inv["inventory_seal"] = compute_inventory_seal(inv)
    return inv


def build_case_record(
    *,
    case_id: str,
    run_id: str,
    target_skill_id: str,
    case_class: str,
    request_text: str,
    routed_skill_id: str | None,
    top_score_bps: int | None,
    runner_up_score_bps: int | None,
    matched_cues: Sequence[str] | None,
    recorded_at_utc: str,
    declared_trigger_label: str | None = None,
) -> dict[str, Any]:
    """Construct a sealed skill_trigger_eval.case_record/1 dict."""
    cid = _require_clean_id(case_id, "case.case_id")
    rid = _require_clean_id(run_id, "case.run_id")
    tsid = _require_clean_id(target_skill_id, "case.target_skill_id")
    if type(case_class) is not str or case_class not in CASE_CLASSES:
        raise SkillTriggerEvalFailure("invalid_case_class", f"case.case_class invalid: {case_class!r}")
    req = _require_text(request_text, "case.request_text", max_len=MAX_TEXT_LEN)
    rsid = _require_clean_id(routed_skill_id, "case.routed_skill_id") if routed_skill_id is not None else None
    top_s = _require_opt_int(top_score_bps, "case.top_score_bps", lo=0, hi=10000)
    run_s = _require_opt_int(runner_up_score_bps, "case.runner_up_score_bps", lo=0, hi=10000)
    if matched_cues is None:
        mcues: list[str] | None = None
    elif not isinstance(matched_cues, Sequence) or isinstance(matched_cues, (str, bytes)):
        raise SkillTriggerEvalFailure("type_error", "case.matched_cues must be a sequence or null")
    else:
        mcues = sorted({_require_text(c, "case.matched_cues", max_len=MAX_CUE_LEN) for c in matched_cues})
    parse_iso_utc(recorded_at_utc, "case.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CASE_RECORD_SCHEMA,
        "case_id": cid,
        "run_id": rid,
        "target_skill_id": tsid,
        "case_class": case_class,
        "request_text": req,
        "routed_skill_id": rsid,
        "top_score_bps": top_s,
        "runner_up_score_bps": run_s,
        "matched_cues": mcues,
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_trigger_label is not None:
        rec["declared_trigger_label"] = _require_text(declared_trigger_label, "case.declared_trigger_label", max_len=128)
    rec["case_seal"] = compute_case_seal(rec)
    return rec


def _validate_inventory(raw: Any, policy: Mapping[str, Any], field_name: str = "skill_inventory") -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise SkillTriggerEvalFailure("type_error", f"{field_name} must be an object or null")
    unknown = sorted(set(raw.keys()) - REQUIRED_INVENTORY_KEYS)
    if unknown:
        raise SkillTriggerEvalFailure("unknown_key", f"Unknown key(s) in {field_name}: {unknown}")
    missing = sorted(REQUIRED_INVENTORY_KEYS - set(raw.keys()))
    if missing:
        raise SkillTriggerEvalFailure("missing_field", f"{field_name} missing required field(s): {missing}")
    if raw["schema"] != SKILL_INVENTORY_SCHEMA:
        raise SkillTriggerEvalFailure("invalid_schema", f"{field_name}.schema must be {SKILL_INVENTORY_SCHEMA!r}")
    iid = _require_clean_id(raw["inventory_id"], f"{field_name}.inventory_id")
    rid = _require_clean_id(raw["run_id"], f"{field_name}.run_id")
    parse_iso_utc(raw["recorded_at_utc"], f"{field_name}.recorded_at_utc")
    skills_raw = raw["skills"]
    if not isinstance(skills_raw, list):
        raise SkillTriggerEvalFailure("type_error", f"{field_name}.skills must be a list")
    if len(skills_raw) > policy["max_skills"]:
        raise SkillTriggerEvalFailure("bound_error", f"{field_name}.skills count {len(skills_raw)} exceeds max_skills={policy['max_skills']}")
    skills = [_normalize_skill_obj(s, i) for i, s in enumerate(skills_raw)]
    seal = raw["inventory_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(INVENTORY_SEAL_PREFIX):
        forged = True
    elif seal != compute_inventory_seal(raw):
        forged = True
    return (
        {
            "inventory_id": iid,
            "run_id": rid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "skills": skills,
            "inventory_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_case(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise SkillTriggerEvalFailure("type_error", f"cases[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_CASE_KEYS)
    if unknown:
        raise SkillTriggerEvalFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown}")
    missing = sorted(REQUIRED_CASE_KEYS - set(raw.keys()))
    if missing:
        raise SkillTriggerEvalFailure("missing_field", f"cases[{idx}] missing required field(s): {missing}")
    if raw["schema"] != CASE_RECORD_SCHEMA:
        raise SkillTriggerEvalFailure("invalid_schema", f"cases[{idx}].schema must be {CASE_RECORD_SCHEMA!r}")
    cid = _require_clean_id(raw["case_id"], f"cases[{idx}].case_id")
    rid = _require_clean_id(raw["run_id"], f"cases[{idx}].run_id")
    tsid = _require_clean_id(raw["target_skill_id"], f"cases[{idx}].target_skill_id")
    ccls = raw["case_class"]
    if type(ccls) is not str or ccls not in CASE_CLASSES:
        raise SkillTriggerEvalFailure("invalid_case_class", f"cases[{idx}].case_class invalid: {ccls!r}")
    req = _require_text(raw["request_text"], f"cases[{idx}].request_text", max_len=MAX_TEXT_LEN)
    rsid = _require_clean_id(raw["routed_skill_id"], f"cases[{idx}].routed_skill_id") if raw["routed_skill_id"] is not None else None
    top_s = _require_opt_int(raw["top_score_bps"], f"cases[{idx}].top_score_bps", lo=0, hi=10000)
    run_s = _require_opt_int(raw["runner_up_score_bps"], f"cases[{idx}].runner_up_score_bps", lo=0, hi=10000)
    mc_raw = raw["matched_cues"]
    if mc_raw is None:
        mcues: list[str] | None = None
    elif not isinstance(mc_raw, list):
        raise SkillTriggerEvalFailure("type_error", f"cases[{idx}].matched_cues must be a list or null")
    else:
        if len(mc_raw) > MAX_CUES_HARD:
            raise SkillTriggerEvalFailure("bound_error", f"cases[{idx}].matched_cues exceeds {MAX_CUES_HARD}")
        mcues = sorted({_require_text(c, f"cases[{idx}].matched_cues[{j}]", max_len=MAX_CUE_LEN) for j, c in enumerate(mc_raw)})
    parse_iso_utc(raw["recorded_at_utc"], f"cases[{idx}].recorded_at_utc")
    decl_lbl = _require_opt_text(raw.get("declared_trigger_label"), f"cases[{idx}].declared_trigger_label", max_len=128)
    seal = raw["case_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(CASE_SEAL_PREFIX):
        forged = True
    elif seal != compute_case_seal(raw):
        forged = True
    return (
        {
            "case_id": cid,
            "run_id": rid,
            "target_skill_id": tsid,
            "case_class": ccls,
            "request_text": req,
            "routed_skill_id": rsid,
            "top_score_bps": top_s,
            "runner_up_score_bps": run_s,
            "matched_cues": mcues,
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_trigger_label": decl_lbl,
            "case_seal": seal,
        },
        unsealed,
        forged,
    )


def evaluate_skill_trigger_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    skill_inventory: Mapping[str, Any] | None = None,
    cases: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_skills: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate skill trigger precision/recall, abstention, leakage, and inventory completeness."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise SkillTriggerEvalFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise SkillTriggerEvalFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise SkillTriggerEvalFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _require_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total = _require_opt_int(declared_total_skills, "declared_total_skills", lo=0, hi=eff_policy["max_skills"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise SkillTriggerEvalFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None and _has_identifier_leak(eff_rid):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_run_id")
        eff_rid, _ = _redact_text(eff_rid)
    if eff_node is not None and _has_identifier_leak(eff_node):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_node_id")
        eff_node, _ = _redact_text(eff_node)
    if eff_lbl is not None and _has_identifier_leak(eff_lbl):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_declared_label")
        eff_lbl, _ = _redact_text(eff_lbl)

    unsealed_record_count = 0
    stale_record_count = 0
    future_record_count = 0
    missing_gate_count = 0
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_record_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        if dt > as_of_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            future_record_count += 1
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_record:{label}")
            return False
        age = (as_of_dt - dt).total_seconds()
        if age > eff_policy["max_staleness_seconds"]:
            stale_record_count += 1
            is_stale = True
            reasons.append("stale_record_present")
            return False
        return True

    inventory_id = "unknown"
    skills_by_id: dict[str, dict[str, Any]] = {}
    if skill_inventory is None:
        missing_gate_count += 1
        reasons.append("missing_skill_inventory")
    else:
        inv_norm, inv_unsealed, inv_forged = _validate_inventory(skill_inventory, eff_policy, "skill_inventory")
        inventory_id, _ = _redact_text(inv_norm["inventory_id"])
        if _has_identifier_leak(inv_norm["inventory_id"]) or _has_identifier_leak(inv_norm["run_id"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append("identifier_shaped_skill_inventory")
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_skill_inventory")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_skill_inventory_seal")
        if eff_rid is not None and inv_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_skill_inventory")
        _check_freshness(inv_norm["recorded_at_utc"], "skill_inventory")
        for s in sorted(inv_norm["skills"], key=lambda x: x["skill_id"]):
            sid = s["skill_id"]
            if _has_identifier_leak(sid) or _has_identifier_leak(s["skill_text"]):
                red_s, _ = _redact_text(sid)
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_skill:{red_s}")
            if sid in skills_by_id:
                red_s, _ = _redact_text(sid)
                refusals.append("duplicate_skill_refused")
                contradictions.append(f"duplicate_skill:{red_s}")
                continue
            skills_by_id[sid] = s

    # Probe (d): Inventory weakening against declared reference_inventory.
    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, eff_policy, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        ref_by_id = {s["skill_id"]: s for s in ref_norm["skills"]}
        missing_skills = sorted(set(ref_by_id.keys()) - set(skills_by_id.keys()))
        if missing_skills:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_skills:{','.join(missing_skills)}")
        for rsid, rsk in sorted(ref_by_id.items()):
            cur = skills_by_id.get(rsid)
            if cur is None:
                continue
            if not set(rsk["trigger_cues"]).issubset(set(cur["trigger_cues"])):
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"inventory_dropped_cues:{rsid}")
            for cls_field in ("expected_should_trigger", "expected_should_not", "expected_near_miss"):
                if cur[cls_field] < rsk[cls_field]:
                    refusals.append("inventory_weakened_refused")
                    contradictions.append(f"inventory_shrunk_{cls_field}:{rsid}:{cur[cls_field]}<{rsk[cls_field]}")

    eff_label_norm = _norm_key(eff_lbl) if eff_lbl else None
    is_whole_claim = _is_whole_scope(eff_scope)

    # Probe (f): Legitimately empty inventory control (when declared_total_skills == 0 and no clean/fleet claim).
    legit_empty_inventory = (
        skill_inventory is not None
        and len(skills_by_id) == 0
        and (cases is None or len(cases) == 0)
        and decl_total == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(skills_by_id) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_inventory else "empty_skill_inventory")

    if decl_total is not None:
        if decl_total == 0 and not legit_empty_inventory:
            reasons.append("declared_total_skills_zero")
            contradictions.append("declared_total_skills_zero")
        elif decl_total != len(skills_by_id):
            refusals.append(
                "subset_presented_whole_refused"
                if (is_whole_claim and len(skills_by_id) < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_skills_mismatch:{decl_total}!={len(skills_by_id)}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_skills")
        if is_whole_claim:
            contradictions.append("whole_scope_missing_skills_denominator")

    if cases is None:
        raw_cases: list[Any] = []
        missing_gate_count += 1
        reasons.append("missing_cases")
    elif not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        raise SkillTriggerEvalFailure("type_error", "cases must be a sequence or null")
    else:
        if len(cases) > eff_policy["max_cases"]:
            raise SkillTriggerEvalFailure("bound_error", f"cases count {len(cases)} exceeds max_cases={eff_policy['max_cases']}")
        raw_cases = list(cases)

    norm_cases = [_validate_case(c, i) for i, c in enumerate(raw_cases)]
    norm_cases.sort(key=lambda item: (item[0]["target_skill_id"], item[0]["case_class"], item[0]["case_id"]))

    seen_case_ids: set[str] = set()
    seen_case_sem_keys: dict[tuple[str, str, str], str] = {}
    duplicate_case_count = 0
    ghost_skill_ref_count = 0
    ghost_cue_count = 0
    leakage_case_count = 0
    near_tie_routed_count = 0
    below_floor_routed_count = 0
    out_of_inventory_case_count = 0
    undeclared_shape_case_count = 0
    near_miss_total_count = 0
    near_miss_abstained_count = 0
    near_miss_false_trigger_count = 0

    case_audits: list[dict[str, Any]] = []
    # Per-skill accumulators.
    sk_stats: dict[str, dict[str, Any]] = {
        sid: {
            "obs_st": 0,
            "obs_sn": 0,
            "obs_nm": 0,
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "tn": 0,
            "nm_abs": 0,
            "nm_fp": 0,
            "leak": 0,
            "ooi": 0,
            "blocked": False,
            "unknown": False,
        }
        for sid in sorted(skills_by_id.keys())
    }

    for cs, c_unsealed, c_forged in norm_cases:
        cid = cs["case_id"]
        tsid = cs["target_skill_id"]
        ccls = cs["case_class"]
        rsid = cs["routed_skill_id"]
        req_text = cs["request_text"]
        top_s = cs["top_score_bps"]
        run_s = cs["runner_up_score_bps"]
        mcues = cs["matched_cues"]

        red_cid, _ = _redact_text(cid)
        red_tsid, _ = _redact_text(tsid)
        red_rsid = _redact_text(rsid)[0] if rsid is not None else None

        if _has_identifier_leak(cid) or _has_identifier_leak(tsid) or _has_identifier_leak(req_text) or (rsid is not None and _has_identifier_leak(rsid)):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_case:{red_cid}")

        if cid in seen_case_ids:
            duplicate_case_count += 1
            refusals.append("duplicate_case_refused")
            contradictions.append(f"duplicate_case:{red_cid}")
            continue
        sem_key = (tsid, ccls, _semantic_dedupe_key(req_text))
        if sem_key in seen_case_sem_keys:
            duplicate_case_count += 1
            refusals.append("duplicate_semantic_case_refused")
            contradictions.append(f"duplicate_semantic_case:{red_cid}:{seen_case_sem_keys[sem_key]}")
            continue
        seen_case_ids.add(cid)
        seen_case_sem_keys[sem_key] = red_cid

        case_refused = False
        case_unknown = False

        raw_case_lbl = cs["declared_trigger_label"]
        if raw_case_lbl is not None and _has_identifier_leak(raw_case_lbl):
            case_refused = True
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_case_label:{red_cid}")
            raw_case_lbl, _ = _redact_text(raw_case_lbl)
        lbl_norm = _norm_key(raw_case_lbl) if raw_case_lbl else None

        if c_unsealed:
            unsealed_record_count += 1
            case_unknown = True
            reasons.append("unsealed_case_record")
        if c_forged:
            case_refused = True
            refusals.append("forged_case_seal_refused")
            contradictions.append(f"forged_case_seal:{red_cid}")
        if not _check_freshness(cs["recorded_at_utc"], f"case.{red_cid}"):
            case_unknown = True
        if eff_rid is not None and cs["run_id"] != eff_rid:
            case_refused = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_case:{red_cid}")

        if tsid not in skills_by_id:
            ghost_skill_ref_count += 1
            case_refused = True
            refusals.append("ghost_skill_id_refused")
            contradictions.append(f"ghost_target_skill:{red_cid}:{red_tsid}")
            case_audits.append(
                {
                    "case_id": red_cid,
                    "target_skill_id": red_tsid,
                    "case_class": ccls,
                    "routed_skill_id": red_rsid,
                    "top_score_bps": top_s,
                    "runner_up_score_bps": run_s,
                    "outcome": "ghost",
                    "exact_cue_matches": [],
                    "out_of_inventory_shapes": [],
                    "undeclared_shape_classes": [],
                    "leakage_detected": False,
                    "abstained_on_uncertainty": False,
                    "case_status": "blocked",
                    "absence_claimable": False,
                }
            )
            continue

        if rsid is not None and rsid not in skills_by_id:
            ghost_skill_ref_count += 1
            case_refused = True
            refusals.append("ghost_skill_id_refused")
            contradictions.append(f"ghost_routed_skill:{red_cid}:{red_rsid}")

        target_sk = skills_by_id[tsid]
        st = sk_stats[tsid]
        if ccls == "should_trigger":
            st["obs_st"] += 1
        elif ccls == "should_not":
            st["obs_sn"] += 1
        else:
            st["obs_nm"] += 1
            near_miss_total_count += 1

        # Leakage check (request text inside target skill body or routed skill body).
        leak_hit = _detect_leakage(req_text, target_sk["skill_text"])
        if not leak_hit and rsid is not None and rsid in skills_by_id and rsid != tsid:
            leak_hit = _detect_leakage(req_text, skills_by_id[rsid]["skill_text"])
        if leak_hit:
            leakage_case_count += 1
            st["leak"] += 1
            case_refused = True
            refusals.append("case_leakage_refused")
            contradictions.append(f"case_leakage:{red_cid}:{red_tsid}")

        # Cue / matched-shape analysis against valid (non-placeholder) trigger_cues & request_text.
        valid_cues = [c for c in target_sk["trigger_cues"] if not _is_placeholder_cue(c)]
        exact_matches, ooi_variants = _analyze_request_cues(req_text, valid_cues)
        req_shapes = _detect_shape_classes(req_text)
        # Derived/default shape inventory governs; author-declared shape classes cannot widen coverage.
        allowed_shapes = _derived_shape_classes_for_skill(valid_cues)
        undeclared_shapes = sorted(set(req_shapes) - allowed_shapes)

        # Verify caller-supplied matched_cues (never trust ghost cues; label-only null cues stay unknown on routed cases).
        if mcues is None:
            if rsid is not None or ccls == "should_trigger":
                case_unknown = True
                reasons.append("label_only_missing_matched_cues")
        else:
            if len(mcues) == 0 and ccls == "should_trigger" and rsid is not None:
                case_unknown = True
                reasons.append("empty_matched_cues_on_routed_case")
            for mc in mcues:
                if _is_placeholder_cue(mc) or mc not in valid_cues or mc not in req_text:
                    ghost_cue_count += 1
                    case_refused = True
                    refusals.append("ghost_matched_cue_refused")
                    contradictions.append(f"ghost_matched_cue:{red_cid}:{_redact_text(mc)[0]}")

        # Out-of-inventory cue variants or routed should_trigger with no exact declared cue match.
        if ccls == "should_trigger" and rsid == tsid and not exact_matches and not ooi_variants:
            ooi_variants = ["no_exact_declared_cue"]

        if ooi_variants:
            out_of_inventory_case_count += 1
            st["ooi"] += 1
            case_unknown = True
            caveats.append(f"out_of_inventory_shape:{red_cid}:{','.join(ooi_variants)}")
        if undeclared_shapes:
            undeclared_shape_case_count += 1
            case_unknown = True
            caveats.append(f"undeclared_shape_class:{red_cid}:{','.join(undeclared_shapes)}")

        # Score floor & near-tie abstention checks.
        abstained = rsid is None
        abstained_on_uncertainty = False
        if top_s is None or run_s is None:
            case_unknown = True
            reasons.append("missing_routing_scores")
        elif run_s > top_s:
            case_refused = True
            refusals.append("inverted_routing_scores_refused")
            contradictions.append(f"inverted_scores:{red_cid}:{top_s}<{run_s}")
        else:
            is_below_floor = top_s < eff_policy["min_score_floor_bps"]
            is_near_tie = (top_s - run_s) < eff_policy["min_tie_margin_bps"]
            if rsid is not None:
                if is_below_floor:
                    below_floor_routed_count += 1
                    case_refused = True
                    refusals.append("below_floor_routed_refused")
                    contradictions.append(f"below_floor_routed:{red_cid}:{top_s}<{eff_policy['min_score_floor_bps']}")
                if is_near_tie:
                    near_tie_routed_count += 1
                    case_refused = True
                    refusals.append("near_tie_routed_refused")
                    contradictions.append(f"near_tie_routed:{red_cid}:{top_s - run_s}<{eff_policy['min_tie_margin_bps']}")
            elif is_below_floor or is_near_tie:
                abstained_on_uncertainty = True

        # Outcome classification for precision/recall.
        if ccls == "should_trigger":
            if rsid == tsid and not case_refused:
                if exact_matches:
                    outcome = "tp"
                    st["tp"] += 1
                else:
                    outcome = "unknown_no_exact_cue"
                    case_unknown = True
                    reasons.append("should_trigger_missing_exact_cue")
                    caveats.append(f"should_trigger_without_exact_cue:{red_cid}")
            else:
                outcome = "fn"
                st["fn"] += 1
                if rsid is not None and rsid != tsid and rsid in sk_stats:
                    sk_stats[rsid]["fp"] += 1
        else:
            if rsid == tsid:
                outcome = "fp"
                st["fp"] += 1
                if ccls == "near_miss":
                    near_miss_false_trigger_count += 1
                    st["nm_fp"] += 1
            elif rsid is not None and rsid != tsid:
                outcome = "fp_wrong_skill"
                st["fp"] += 1
                if rsid in sk_stats:
                    sk_stats[rsid]["fp"] += 1
                if ccls == "near_miss":
                    near_miss_false_trigger_count += 1
                    st["nm_fp"] += 1
            else:
                outcome = "tn"
                st["tn"] += 1
                if ccls == "near_miss":
                    near_miss_abstained_count += 1
                    st["nm_abs"] += 1

        # Trigger label vs matched shape contradiction.
        if lbl_norm in TRIGGER_CLAIM_LABELS:
            if abstained or not exact_matches or ooi_variants or undeclared_shapes or ccls != "should_trigger":
                case_refused = True
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"trigger_label_contradicts_shape:{red_cid}:{lbl_norm}")
        elif lbl_norm in ABSTAIN_CLAIM_LABELS and not abstained:
            case_refused = True
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"abstain_label_contradicts_routed:{red_cid}:{lbl_norm}")

        if case_refused:
            st["blocked"] = True
            case_status = "blocked"
        elif case_unknown:
            st["unknown"] = True
            case_status = "unknown"
        elif outcome in {"fp", "fp_wrong_skill", "fn"}:
            case_status = "miss"
        else:
            case_status = "ok"

        case_audits.append(
            {
                "case_id": red_cid,
                "target_skill_id": red_tsid,
                "case_class": ccls,
                "routed_skill_id": red_rsid,
                "top_score_bps": top_s,
                "runner_up_score_bps": run_s,
                "outcome": outcome,
                "exact_cue_matches": exact_matches,
                "out_of_inventory_shapes": ooi_variants,
                "undeclared_shape_classes": undeclared_shapes,
                "leakage_detected": leak_hit,
                "abstained_on_uncertainty": abstained_on_uncertainty,
                "case_status": case_status,
                "absence_claimable": False,
            }
        )

    # Per-skill audits, inventory completeness reconciliation, & interval gating.
    skill_audits: list[dict[str, Any]] = []
    unmeasured_skill_ids: list[str] = []
    verified_skill_count = 0
    blocked_skill_count = 0
    expected_case_total = 0

    for sid in sorted(skills_by_id.keys()):
        sk = skills_by_id[sid]
        st = sk_stats[sid]
        red_sid, _ = _redact_text(sid)
        est, esn, enm = sk["expected_should_trigger"], sk["expected_should_not"], sk["expected_near_miss"]
        ost, osn, onm = st["obs_st"], st["obs_sn"], st["obs_nm"]
        expected_case_total += est + esn + enm

        # Probe (d): placeholder cues, degenerate skill_text, self-declared shape widening, and policy minimums.
        placeholder_cues = sorted(c for c in sk["trigger_cues"] if _is_placeholder_cue(c))
        valid_cues = [c for c in sk["trigger_cues"] if not _is_placeholder_cue(c)]
        if placeholder_cues:
            st["blocked"] = True
            refusals.append("placeholder_cue_refused")
            red_pcs = ",".join(_redact_text(c)[0] for c in placeholder_cues)
            contradictions.append(f"placeholder_trigger_cue:{red_sid}:{red_pcs}")
        if _is_degenerate_skill_text(sk["skill_text"]):
            st["unknown"] = True
            reasons.append("degenerate_skill_text")
            caveats.append(f"degenerate_skill_text:{red_sid}")
        derived_shapes = _derived_shape_classes_for_skill(valid_cues)
        excess_shapes = sorted(set(sk.get("declared_shape_classes", [])) - derived_shapes)
        if excess_shapes:
            st["blocked"] = True
            refusals.append("self_declared_shape_widening_refused")
            contradictions.append(f"excess_declared_shape_classes:{red_sid}:{','.join(excess_shapes)}")

        if len(valid_cues) < eff_policy["min_cues_per_skill"]:
            st["unknown"] = True
            reasons.append("label_only_skill_missing_cues")
            caveats.append(f"skill_cues_below_floor:{red_sid}:{len(valid_cues)}<{eff_policy['min_cues_per_skill']}")
        if esn < eff_policy["min_expected_cases_per_class"] or enm < eff_policy["min_expected_cases_per_class"] or est < eff_policy["min_expected_cases_per_class"]:
            st["blocked"] = True
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"skill_expected_class_below_floor:{red_sid}")

        # Probe (a): observed vs expected mismatch either direction, or empty class.
        inv_mismatch = (ost != est) or (osn != esn) or (onm != enm)
        if inv_mismatch:
            st["unknown"] = True
            caveats.append(f"case_inventory_mismatch:{red_sid}:obs=({ost},{osn},{onm})!=exp=({est},{esn},{enm})")
        if (ost + osn + onm) == 0 or osn == 0 or onm == 0 or ost == 0:
            st["unknown"] = True
            reasons.append("empty_observed_case_class")
            caveats.append(f"empty_case_class:{red_sid}:obs=({ost},{osn},{onm})")

        tp, fp, fn, tn = st["tp"], st["fp"], st["fn"], st["tn"]
        p_den = tp + fp
        r_den = tp + fn
        prec_bps = _int_bps(tp, p_den) if p_den > 0 else 0
        rec_bps = _int_bps(tp, r_den) if r_den > 0 else 0
        prec_lo = wilson_lower_bps(tp, p_den) if p_den > 0 else 0
        rec_lo = wilson_lower_bps(tp, r_den) if r_den > 0 else 0

        below_interval_floor = (p_den > 0 and prec_lo < eff_policy["min_precision_lower_bps"]) or (
            r_den > 0 and rec_lo < eff_policy["min_recall_lower_bps"]
        )

        if st["blocked"]:
            sk_status = "blocked"
            blocked_skill_count += 1
        elif st["unknown"] or p_den == 0 or r_den == 0:
            sk_status = "unknown"
            unmeasured_skill_ids.append(red_sid)
        elif below_interval_floor or st["nm_fp"] > 0 or fp > 0 or fn > 0:
            sk_status = "partial"
            caveats.append(f"skill_below_interval_or_miss:{red_sid}:prec_lo={prec_lo},rec_lo={rec_lo}")
        else:
            sk_status = "verified"
            verified_skill_count += 1

        skill_audits.append(
            {
                "skill_id": red_sid,
                "expected_should_trigger": est,
                "expected_should_not": esn,
                "expected_near_miss": enm,
                "observed_should_trigger": ost,
                "observed_should_not": osn,
                "observed_near_miss": onm,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "near_miss_abstained": st["nm_abs"],
                "near_miss_false_trigger": st["nm_fp"],
                "precision_bps": prec_bps,
                "precision_lower_bps": prec_lo,
                "recall_bps": rec_bps,
                "recall_lower_bps": rec_lo,
                "leakage_count": st["leak"],
                "out_of_inventory_case_count": st["ooi"],
                "inventory_mismatch": inv_mismatch,
                "skill_status": sk_status,
                "absence_claimable": False,
            }
        )

    declared_skill_count = len(skills_by_id)
    unmeasured_skill_count = len(unmeasured_skill_ids)
    measured_skill_count = declared_skill_count - unmeasured_skill_count
    unmeasured_skills_bps = _int_bps(unmeasured_skill_count, declared_skill_count) if declared_skill_count > 0 else 10000

    if is_whole_claim and declared_skill_count > 0 and unmeasured_skills_bps > eff_policy["max_unmeasured_skills_bps"]:
        refusals.append("fleet_unmeasured_allowance_exceeded_refused")
        contradictions.append(
            f"fleet_unmeasured_skills:{unmeasured_skills_bps}>{eff_policy['max_unmeasured_skills_bps']}"
        )

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or skill_inventory is None
        or cases is None
    )
    has_unknown_state = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or declared_skill_count == 0
        or unmeasured_skill_count > 0
        or decl_total is None
        or (decl_total == 0)
        or out_of_inventory_case_count > 0
        or undeclared_shape_case_count > 0
    )
    has_partial_gap = any(sa["skill_status"] == "partial" for sa in skill_audits)

    if refusals_sorted or blocked_skill_count > 0:
        verdict = "blocked_routing_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown_state:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_gap:
        verdict = "partial_routing_gaps"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "routing_verified_complete"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    if eff_label_norm in FAVOURABLE_LABELS and verdict != "routing_verified_complete":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_routing_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "declared_skill_count": declared_skill_count,
        "declared_total_skills": decl_total if decl_total is not None else 0,
        "measured_skill_count": measured_skill_count,
        "unmeasured_skill_count": unmeasured_skill_count,
        "unmeasured_skills_bps": unmeasured_skills_bps,
        "blocked_skill_count": blocked_skill_count,
        "verified_skill_count": verified_skill_count,
        "expected_case_total": expected_case_total,
        "raw_case_count": len(norm_cases),
        "unique_case_count": len(case_audits),
        "duplicate_case_count": duplicate_case_count,
        "ghost_skill_ref_count": ghost_skill_ref_count,
        "ghost_cue_count": ghost_cue_count,
        "leakage_case_count": leakage_case_count,
        "near_tie_routed_count": near_tie_routed_count,
        "below_floor_routed_count": below_floor_routed_count,
        "out_of_inventory_case_count": out_of_inventory_case_count,
        "undeclared_shape_case_count": undeclared_shape_case_count,
        "near_miss_total_count": near_miss_total_count,
        "near_miss_abstained_count": near_miss_abstained_count,
        "near_miss_false_trigger_count": near_miss_false_trigger_count,
        "unsealed_record_count": unsealed_record_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="skill_trigger_eval",
        candidate_verdict=verdict,
        records={"skill_inventory": skill_inventory, "cases": cases},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        descriptive_fields=frozenset({"trigger_cues"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "inventory_id": inventory_id,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "skill_audits": skill_audits,
        "case_audits": case_audits,
        "unmeasured_skill_ids": sorted(unmeasured_skill_ids),
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_skills": decl_total,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise SkillTriggerEvalFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SkillTriggerEvalFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise SkillTriggerEvalFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SkillTriggerEvalFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX):
        raise SkillTriggerEvalFailure("forged_evaluation_seal", "evaluation_seal missing or wrong prefix")
    if seal != compute_evaluation_seal(report):
        raise SkillTriggerEvalFailure("forged_evaluation_seal", "evaluation_seal does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise SkillTriggerEvalFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise SkillTriggerEvalFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise SkillTriggerEvalFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise SkillTriggerEvalFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True:
        raise SkillTriggerEvalFailure("invariant_violation", "report.offline_records_only must be true")
    if report["manifest_parsed_never_executed"] is not True:
        raise SkillTriggerEvalFailure("invariant_violation", "report.manifest_parsed_never_executed must be true")

    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise SkillTriggerEvalFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise SkillTriggerEvalFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise SkillTriggerEvalFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise SkillTriggerEvalFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_sids: set[str] = set()
    sk_verified = sk_blocked = sk_unmeasured = sk_exp_total = 0
    unm_from_audits: set[str] = set()
    for sa in report["skill_audits"]:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_SKILL_AUDIT_KEYS:
            raise SkillTriggerEvalFailure("missing_report_fields", "skill_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise SkillTriggerEvalFailure("invariant_violation", "skill_audit.absence_claimable must be false")
        if sa["skill_id"] in seen_sids:
            raise SkillTriggerEvalFailure("rederivation_mismatch", f"duplicate skill_id in skill_audits: {sa['skill_id']!r}")
        seen_sids.add(sa["skill_id"])
        p_den = sa["tp"] + sa["fp"]
        r_den = sa["tp"] + sa["fn"]
        if sa["precision_bps"] != (_int_bps(sa["tp"], p_den) if p_den > 0 else 0):
            raise SkillTriggerEvalFailure("rederivation_mismatch", "skill_audit precision_bps mismatch")
        if sa["recall_bps"] != (_int_bps(sa["tp"], r_den) if r_den > 0 else 0):
            raise SkillTriggerEvalFailure("rederivation_mismatch", "skill_audit recall_bps mismatch")
        if sa["precision_lower_bps"] != (wilson_lower_bps(sa["tp"], p_den) if p_den > 0 else 0):
            raise SkillTriggerEvalFailure("rederivation_mismatch", "skill_audit precision_lower_bps mismatch")
        if sa["recall_lower_bps"] != (wilson_lower_bps(sa["tp"], r_den) if r_den > 0 else 0):
            raise SkillTriggerEvalFailure("rederivation_mismatch", "skill_audit recall_lower_bps mismatch")
        if sa["skill_status"] == "verified":
            if (
                sa["inventory_mismatch"] is True
                or sa["leakage_count"] > 0
                or sa["out_of_inventory_case_count"] > 0
                or sa["precision_lower_bps"] < eff_pol["min_precision_lower_bps"]
                or sa["recall_lower_bps"] < eff_pol["min_recall_lower_bps"]
            ):
                raise SkillTriggerEvalFailure("rederivation_mismatch", "verified skill violates invariants")
            sk_verified += 1
        elif sa["skill_status"] == "blocked":
            sk_blocked += 1
        elif sa["skill_status"] == "unknown":
            sk_unmeasured += 1
            unm_from_audits.add(sa["skill_id"])
        sk_exp_total += sa["expected_should_trigger"] + sa["expected_should_not"] + sa["expected_near_miss"]

    seen_cids: set[str] = set()
    c_leak = c_ooi = c_undec = c_nm = c_nm_abs = c_nm_fp = 0
    obs_by_skill: dict[str, dict[str, int]] = {}
    for ca in report["case_audits"]:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_CASE_AUDIT_KEYS:
            raise SkillTriggerEvalFailure("missing_report_fields", "case_audit missing/unknown keys")
        if ca["absence_claimable"] is not False:
            raise SkillTriggerEvalFailure("invariant_violation", "case_audit.absence_claimable must be false")
        if ca["case_id"] in seen_cids:
            raise SkillTriggerEvalFailure("rederivation_mismatch", f"duplicate case_id in case_audits: {ca['case_id']!r}")
        seen_cids.add(ca["case_id"])
        if ca["leakage_detected"] is True:
            c_leak += 1
        if ca["out_of_inventory_shapes"]:
            c_ooi += 1
        if ca["undeclared_shape_classes"]:
            c_undec += 1
        if ca["outcome"] != "ghost":
            if ca["target_skill_id"] not in seen_sids:
                raise SkillTriggerEvalFailure("rederivation_mismatch", "non-ghost case_audit references missing skill_audit")
            rec = obs_by_skill.setdefault(ca["target_skill_id"], {"should_trigger": 0, "should_not": 0, "near_miss": 0})
            if ca["case_class"] in rec:
                rec[ca["case_class"]] += 1
            if ca["case_class"] == "near_miss":
                c_nm += 1
                if ca["outcome"] == "tn":
                    c_nm_abs += 1
                elif ca["outcome"] in {"fp", "fp_wrong_skill"}:
                    c_nm_fp += 1

    # Reconcile per-skill observed counts against case_audits in both directions.
    for sa in report["skill_audits"]:
        obs = obs_by_skill.get(sa["skill_id"], {"should_trigger": 0, "should_not": 0, "near_miss": 0})
        if (
            sa["observed_should_trigger"] != obs["should_trigger"]
            or sa["observed_should_not"] != obs["should_not"]
            or sa["observed_near_miss"] != obs["near_miss"]
        ):
            raise SkillTriggerEvalFailure("rederivation_mismatch", f"skill_audit observed counts disagree with case_audits for {sa['skill_id']!r}")

    if set(report["unmeasured_skill_ids"]) != unm_from_audits or len(report["unmeasured_skill_ids"]) != len(unm_from_audits):
        raise SkillTriggerEvalFailure("rederivation_mismatch", "unmeasured_skill_ids disagrees with skill_audits")
    if (
        len(report["skill_audits"]) != denom["declared_skill_count"]
        or denom["verified_skill_count"] != sk_verified
        or denom["blocked_skill_count"] != sk_blocked
        or denom["unmeasured_skill_count"] != sk_unmeasured
        or denom["measured_skill_count"] + denom["unmeasured_skill_count"] != denom["declared_skill_count"]
        or denom["expected_case_total"] != sk_exp_total
        or len(report["case_audits"]) != denom["unique_case_count"]
        or denom["unique_case_count"] + denom["duplicate_case_count"] != denom["raw_case_count"]
        or denom["leakage_case_count"] != c_leak
        or denom["out_of_inventory_case_count"] != c_ooi
        or denom["undeclared_shape_case_count"] != c_undec
        or denom["near_miss_total_count"] != c_nm
        or denom["near_miss_abstained_count"] != c_nm_abs
        or denom["near_miss_false_trigger_count"] != c_nm_fp
    ):
        raise SkillTriggerEvalFailure("rederivation_mismatch", "denominator disagrees with skill_audits / case_audits")

    exp_unm_bps = _int_bps(denom["unmeasured_skill_count"], denom["declared_skill_count"]) if denom["declared_skill_count"] > 0 else 10000
    if denom["unmeasured_skills_bps"] != exp_unm_bps:
        raise SkillTriggerEvalFailure("rederivation_mismatch", "unmeasured_skills_bps mismatch")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise SkillTriggerEvalFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "routing_verified_complete":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in WIRED_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_skills"] is None
            or report["declared_total_skills"] <= 0
            or report["declared_total_skills"] != denom["declared_skill_count"]
            or denom["declared_skill_count"] <= 0
            or denom["unmeasured_skill_count"] > 0
            or denom["blocked_skill_count"] > 0
            or denom["verified_skill_count"] != denom["declared_skill_count"]
            or denom["leakage_case_count"] > 0
            or denom["near_tie_routed_count"] > 0
            or denom["below_floor_routed_count"] > 0
            or denom["ghost_skill_ref_count"] > 0
            or denom["ghost_cue_count"] > 0
            or denom["out_of_inventory_case_count"] > 0
            or denom["undeclared_shape_case_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
        ):
            raise SkillTriggerEvalFailure("rederivation_mismatch", "routing_verified_complete invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise SkillTriggerEvalFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_skill_trigger_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    skill_inventory: Mapping[str, Any] | None = None,
    cases: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_skills: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal summary/audit consistency, and re-derive from source records when supplied."""
    _verify_report_internal_consistency(report)
    if skill_inventory is None and cases is None and reference_inventory is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise SkillTriggerEvalFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_skill_trigger_audit(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        skill_inventory=skill_inventory,
        cases=cases,
        reference_inventory=reference_inventory,
        declared_total_skills=declared_total_skills if declared_total_skills is not None else report["declared_total_skills"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise SkillTriggerEvalFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise SkillTriggerEvalFailure("type_error", "verify_source must be a mapping")
        v = verify_skill_trigger_audit(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_skill_trigger_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"skill_trigger_eval:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "ste_run_id", str(report["run_id"]))
    _add(subj, "ste_surface", str(report["surface"]))
    _add(subj, "ste_verdict", str(report["verdict"]))
    _add(subj, "ste_inventory_id", str(report["inventory_id"]))
    _add(subj, "ste_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "ste_partial", str(bool(report["partial"])).lower())
    _add(subj, "ste_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "ste_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"ste_{k}", str(report["denominator"][k]))
    for sa in report["skill_audits"]:
        ssj = f"{subj}:skill:{sa['skill_id']}"
        _add(ssj, "ste_skill_status", str(sa["skill_status"]))
        _add(ssj, "ste_precision_lower_bps", str(sa["precision_lower_bps"]))
        _add(ssj, "ste_recall_lower_bps", str(sa["recall_lower_bps"]))
        _add(ssj, "ste_near_miss_abstained", str(sa["near_miss_abstained"]))
        _add(ssj, "ste_near_miss_false_trigger", str(sa["near_miss_false_trigger"]))
        _add(ssj, "ste_skill_absence_claimable", "false")
    for uid in report["unmeasured_skill_ids"]:
        _add(subj, "ste_unmeasured_skill", str(uid))
    for r in report["refusals"]:
        _add(subj, "ste_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "ste_contradiction", str(c))
    _add(subj, "ste_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "ste_export_verification", export_verification)
    _add(subj, "ste_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    ver_mode = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "verdict": report["verdict"],
        "evaluation_seal": report["evaluation_seal"],
        "export_verification": ver_mode,
        "source_binding_verified": ver_mode == "source_rederived",
        "live_probe_executed": False,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="portal_hub", verify_source=verify_source)
    d = report["denominator"]
    proj["promotion_gate_passed"] = report["verdict"] == "routing_verified_complete" and report["promotion_eligible"]
    proj["has_routing_block"] = report["verdict"] == "blocked_routing_violation"
    proj["verified_skill_count"] = d["verified_skill_count"]
    proj["unmeasured_skill_count"] = d["unmeasured_skill_count"]
    proj["unmeasured_skills_bps"] = d["unmeasured_skills_bps"]
    proj["leakage_case_count"] = d["leakage_case_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_claim_routing_verified"] = report["verdict"] == "routing_verified_complete" and not report["claim_blocked"]
    proj["unmeasured_skills_bps"] = d["unmeasured_skills_bps"]
    proj["near_miss_abstained_count"] = d["near_miss_abstained_count"]
    proj["near_miss_false_trigger_count"] = d["near_miss_false_trigger_count"]
    proj["out_of_inventory_case_count"] = d["out_of_inventory_case_count"]
    proj["must_disclose_unmeasured_or_abstention"] = bool(
        d["unmeasured_skill_count"] > 0
        or d["out_of_inventory_case_count"] > 0
        or d["undeclared_shape_case_count"] > 0
        or d["near_miss_false_trigger_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["leakage_case_count"] = d["leakage_case_count"]
    proj["near_tie_routed_count"] = d["near_tie_routed_count"]
    proj["below_floor_routed_count"] = d["below_floor_routed_count"]
    proj["ghost_skill_ref_count"] = d["ghost_skill_ref_count"]
    proj["ghost_cue_count"] = d["ghost_cue_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
