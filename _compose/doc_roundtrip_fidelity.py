"""Pure-stdlib document round-trip fidelity verifier (Skills2 #4).

Original pure-stdlib implementation inspired by the *concept* of fidelity
accounting for transformed structured artifacts (``skills2-mining-2026-12-27.md``
#4: part-level preservation accounting across unzip/edit/repack pipelines,
separating formula recalculation claims from spot-checked value equality,
separating structural validity from rendered visual inspection, counting
validator repairs, tracking tracked-change and comment preservation, and
blocking faithful/complete labels over dropped parts). No external code or text
is copied, no external product is adopted, and zero docx/pptxgenjs/openpyxl/
LibreOffice dependencies are used. Manifests are parsed strictly as inert JSON
data and never executed.

Key invariants:
- **Part-level denominator reconciliation**: every transform reconciles unique
  parts across ``preserved``, ``changed``, ``dropped``, ``added``, and
  ``unknown``. ``preserved`` requires equal non-degenerate source/output
  digests; ``changed`` requires differing non-degenerate source/output digests;
  ``dropped`` requires ``output_digest=None`` and substantive
  ``disposition_reason``; ``unknown`` ``part_kind`` must be strictly
  ``preserved`` or named ``dropped`` (changed/unknown disposition stays
  ``unknown_incomplete``).
- **Formula recalc vs spot-check separation**: ``recalc_claimed_clean=true``
  proves evaluation ran, never correctness. Formula-bearing transforms require
  at least ``min_spot_checks_per_formula_transform`` (floor ``1``) sealed
  spot-check records with non-degenerate digests and re-derived exact
  ``expected_value == observed_value`` equality. Clean recalc with zero
  spot-checks stays ``unknown_incomplete``; clean recalc with a spot-check
  mismatch blocks as ``recalc_clean_contradicts_spot_check_refused``.
- **Structural vs rendered-inspect separation**: ``structural_valid=true``
  never upgrades ``rendered_inspect_status``. ``not_run`` or ``unknown`` stays
  ``unknown_incomplete``; ``issues_found`` yields ``partial_fidelity_gaps``;
  claiming faithful/complete while ``rendered_inspect_status != "passed"``
  blocks as ``label_contradicts_shape_refused``.
- **Validator repairs tracked**: any applied repair (``validator_repair_count > 0``)
  requires ``post_repair_revalidated=true`` and a passing rendered inspection
  (else ``repair_unverified_refused`` / ``unknown_incomplete``).
- **Tracked-change and comment preservation**: ``in == preserved + dropped``
  reconciles strictly; ``null`` counts yield ``unknown_incomplete``; any drop
  blocks faithful claims (``dropped_annotation_refused``) and otherwise yields
  ``partial_fidelity_gaps``.
- **Dropped-part fidelity label blocked**: any dropped part paired with
  ``claimed_faithful=true`` or a favourable label blocks as
  ``dropped_part_fidelity_label_refused``; even without a favourable label,
  dropped parts yield ``partial_fidelity_gaps`` (never complete/promoted).
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout.
- **Unkeyed SHA-256 seals** (``drfpl:`` / ``drftr:`` / ``drfpt:`` / ``drfsc:`` /
  ``drfev:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Verifier, KG export, and projections cross-check internal consistency
  (explicitly labeled ``seal_and_shape_only_not_source_rederived`` when no
  source records are supplied) and fully re-derive when source records are
  supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple; unknown is never safe, absent, unrestricted, or
  complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "doc_roundtrip_fidelity.policy/1"
TRANSFORM_SCHEMA = "doc_roundtrip_fidelity.transform/1"
PART_SCHEMA = "doc_roundtrip_fidelity.part/1"
SPOT_CHECK_SCHEMA = "doc_roundtrip_fidelity.spot_check/1"
EVALUATION_SCHEMA = "doc_roundtrip_fidelity.evaluation/1"
KG_TRIPLES_SCHEMA = "doc_roundtrip_fidelity.kg_triples/1"

POLICY_SEAL_PREFIX = "drfpl:"
TRANSFORM_SEAL_PREFIX = "drftr:"
PART_SEAL_PREFIX = "drfpt:"
SPOT_CHECK_SEAL_PREFIX = "drfsc:"
EVAL_SEAL_PREFIX = "drfev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_libreoffice_recalc",
    "live_openxml_unzip_editor",
    "live_pptx_slide_renderer",
    "live_docx_validator_repair",
)

VERDICTS: frozenset[str] = frozenset(
    {
        "complete_fidelity_verified",
        "partial_fidelity_gaps",
        "unknown_incomplete",
        "blocked_fidelity_violation",
    }
)

ARTIFACT_FORMATS: frozenset[str] = frozenset({"docx", "xlsx", "pptx", "odt", "ods", "odp", "structured_zip"})
KNOWN_PART_KINDS: frozenset[str] = frozenset(
    {
        "content",
        "styles",
        "rels",
        "formula_sheet",
        "comments",
        "tracked_changes",
        "media",
        "metadata",
        "schema",
        "slide",
        "notes",
        "unknown",
    }
)
PART_DISPOSITIONS: frozenset[str] = frozenset({"preserved", "changed", "dropped", "added", "unknown"})
RENDERED_INSPECT_STATUSES: frozenset[str] = frozenset({"passed", "issues_found", "not_run", "unknown"})

PLACEHOLDER_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "fixme",
        "na",
        "placeholder",
        "nil",
        "null",
        "unknown",
        "omit",
        "omitted",
        "blank",
        "empty",
        "yes",
        "no",
        "true",
        "false",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "temp",
        "xxx",
        "wip",
    }
)
DEGENERATE_WORD_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "fixme",
        "xxx",
        "placeholder",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "changeme",
        "replaceme",
        "wip",
        "hack",
    }
)
FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "faithful",
        "lossless",
        "complete",
        "verified",
        "clean",
        "safe",
        "roundtripok",
        "passed",
        "pass",
        "promotable",
        "unrestricted",
        "absent",
        "intact",
        "exact",
        "all",
        "fleetwide",
        "totality",
        "whole",
    }
)
WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "alltransforms",
        "allartifacts",
        "allfiles",
        "allparts",
        "catalog",
        "wholeartifact",
        "wholebatch",
        "fleet",
        "fleetwide",
        "totality",
        "total",
        "complete",
        "full",
        "whole",
        "entire",
        "everything",
    }
)

FIDELITY_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (drfpl:/drftr:/drfpt:/drfsc:/drfev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Transform records, part digests, formula recalc claims, spot-check values, validator repair counts, rendered-inspect verdicts, and tracked-change/comment counts are offline provenance claims, not live document parsing, formula evaluation, or visual rendering attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple; zero dropped parts, zero spot-check mismatches, or passing rendered inspection never proves no semantic drift or uninspected visual defect exists.",
    "Pure-stdlib offline evaluator only (zero docx/pptxgenjs/openpyxl/LibreOffice or other new dependencies; manifests parsed as inert JSON data, never executed); live_libreoffice_recalc, live_openxml_unzip_editor, live_pptx_slide_renderer, and live_docx_validator_repair are de-scoped pending a separate bounds decision.",
    "Concept inspired by part-level round-trip fidelity accounting, separating clean formula recalc from spot-check values, separating structural validation from rendered inspection, counting validator repairs, and tracking tracked-change/comment preservation (skills2-mining-2026-12-27.md #4); no external code or text is copied and no external product is adopted.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator, part, spot-check, annotation, rendered-inspect, repair, policy-floor, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs, ghost run_id, or omitted raw records remains a declared unkeyed-seal residual (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, common bare hostnames with host-prefix and digits, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in IDs, paths, texts, refs, or labels are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections. Arbitrary single-word private hostnames without common prefixes/digits remain a heuristic residual.",
    "max_transforms, max_parts, and max_spot_checks are bounded to [1, 512], max_record_age_seconds to [60, 604800], min_text_len to [8, 256], min_spot_checks_per_formula_transform to [1, 100], and validator_repair_count to [0, 1000] (counts > 10 cap verdict at partial_fidelity_gaps even when post-repair revalidated); null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
    "Skills2 #4 residual fold-in (Skills2 #5 Item 0): formula gate derives from formula_sheet part shape (has_formulas=false contradicting a formula_sheet part refuses as label_contradicts_shape_refused and never waives spot-checks); artifact digest equality cross-checks part dispositions in both directions (artifact_digest_contradicts_parts_refused); dirty recalc (recalc_claimed_clean=false on formula-bearing transforms) caps verdict at partial_fidelity_gaps regardless of spot-checks; placeholder/error spot-check values stay unknown (never matched); cell_ref validates strict A1/range syntax.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SAFE_PART_PATH_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,191}$")
_SAFE_CELL_REF_RX = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9._-]{0,30}!)?\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}(?::\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})?$"
)
SPOT_CHECK_ERROR_TOKENS: frozenset[str] = frozenset(
    {
        "error",
        "err",
        "nan",
        "inf",
        "infinity",
        "n/a",
        "na",
        "#div/0!",
        "#ref!",
        "#name?",
        "#value!",
        "#n/a",
        "#num!",
        "#null!",
        "#spill!",
        "#calc!",
        "#getting_data",
    }
)
_SPREADSHEET_ERR_RX = re.compile(r"^#[A-Za-z0-9_/\s]{1,20}[!?]$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^drfpl:[0-9a-f]{64}$")
_TRANSFORM_SEAL_RX = re.compile(r"^drftr:[0-9a-f]{64}$")
_PART_SEAL_RX = re.compile(r"^drfpt:[0-9a-f]{64}$")
_SPOT_CHECK_SEAL_RX = re.compile(r"^drfsc:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^drfev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:drfpl|drftr|drfpt|drfsc|drfev|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("user_at_host", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]{1,63})*(?![A-Za-z0-9._-])")),
    (
        "hostname",
        re.compile(
            r"(?<![A-Za-z0-9._-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.(?:corp\.local|home\.arpa|local|internal|lan|corp|arpa|com|net|org|io|dev|co|gov|edu|cloud|svc|cluster|k8s"
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|home|lab|edge|int|priv|mgmt"
            r"|systems|network|services|digital|space|live|run|top|club|pro|vip|shop|store|blog|news|link|work|team|plus|one|zone|domain)"
            r"(?![A-Za-z0-9.-])",
            re.IGNORECASE,
        ),
    ),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+(?:[\\/][^\s\"']*)?")),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ipv6", re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")),
)
_BARE_HOSTNAME_RX = re.compile(
    r"(?<![A-Za-z0-9._-])"
    r"(?:srv|server|host|node|web|db|app|api|vm|box|prod|stg|stage|staging|kube|k8s|worker|gw|gateway|proxy|bastion|jumphost|jump|laptop|desktop|wks|ws)"
    r"[-_]?\d{1,4}(?:[-_][A-Za-z0-9]+)?"
    r"(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SECTION_FLOOR = 1
MAX_SECTION_CEILING = 512
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_TEXT_LEN_FLOOR = 8
MIN_TEXT_LEN_CEILING = 256
MIN_SPOT_CHECKS_FLOOR = 1
MIN_SPOT_CHECKS_CEILING = 100
MAX_VALIDATOR_REPAIRS = 1000
HIGH_VALIDATOR_REPAIR_THRESHOLD = 10
MAX_TEXT_LEN = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_dropped_part_faithful",
    "allow_recalc_without_spot_check",
    "allow_skip_rendered_inspect",
    "allow_dropped_annotations",
    "allow_unknown_part_pass",
    "allow_unverified_repair",
    "allow_unsealed_record",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_dropped_part_faithful": False,
    "allow_recalc_without_spot_check": False,
    "allow_skip_rendered_inspect": False,
    "allow_dropped_annotations": False,
    "allow_unknown_part_pass": False,
    "allow_unverified_repair": False,
    "allow_unsealed_record": False,
    "skip_verification": False,
    "trust_label": False,
    "max_transforms": 128,
    "max_parts": 512,
    "max_spot_checks": 256,
    "max_record_age_seconds": 86_400,
    "min_text_len": 12,
    "min_spot_checks_per_formula_transform": 1,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_TRANSFORM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "transform_id",
        "run_id",
        "artifact_id",
        "artifact_format",
        "source_artifact_digest",
        "output_artifact_digest",
        "declared_source_part_count",
        "declared_output_part_count",
        "declared_dropped_part_count",
        "has_formulas",
        "recalc_claimed_clean",
        "structural_valid",
        "validator_repair_count",
        "post_repair_revalidated",
        "rendered_inspect_status",
        "rendered_inspect_digest",
        "tracked_changes_in",
        "tracked_changes_preserved",
        "tracked_changes_dropped",
        "comments_in",
        "comments_preserved",
        "comments_dropped",
        "claimed_faithful",
        "recorded_at_utc",
        "transform_seal",
    }
)
ALLOWED_TRANSFORM_KEYS: frozenset[str] = REQUIRED_TRANSFORM_KEYS | frozenset({"declared_label"})

REQUIRED_PART_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "part_id",
        "run_id",
        "transform_id",
        "part_path",
        "part_kind",
        "disposition",
        "source_digest",
        "output_digest",
        "disposition_reason",
        "recorded_at_utc",
        "part_seal",
    }
)
ALLOWED_PART_KEYS: frozenset[str] = REQUIRED_PART_KEYS | frozenset({"declared_label"})

REQUIRED_SPOT_CHECK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "spot_check_id",
        "run_id",
        "transform_id",
        "cell_ref",
        "expected_value",
        "observed_value",
        "evidence_digest",
        "recorded_at_utc",
        "spot_check_seal",
    }
)
ALLOWED_SPOT_CHECK_KEYS: frozenset[str] = REQUIRED_SPOT_CHECK_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "transform_record_count",
        "unique_transform_count",
        "duplicate_transform_count",
        "declared_total_transforms",
        "faithful_verified_transform_count",
        "part_record_count",
        "unique_part_count",
        "duplicate_part_count",
        "preserved_part_count",
        "changed_part_count",
        "dropped_part_count",
        "added_part_count",
        "unknown_part_preserved_count",
        "unknown_part_dropped_count",
        "unknown_part_unaccounted_count",
        "spot_check_record_count",
        "unique_spot_check_count",
        "duplicate_spot_check_count",
        "spot_check_matched_count",
        "spot_check_mismatch_count",
        "spot_check_unknown_count",
        "recalc_without_spot_check_count",
        "rendered_inspect_passed_count",
        "rendered_inspect_issues_count",
        "rendered_inspect_missing_count",
        "validator_repair_total",
        "unverified_repair_count",
        "tracked_changes_in_total",
        "tracked_changes_preserved_total",
        "tracked_changes_dropped_total",
        "comments_in_total",
        "comments_preserved_total",
        "comments_dropped_total",
        "annotation_unknown_transform_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_TRANSFORM_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "transform_id",
        "artifact_id",
        "artifact_format",
        "preserved_part_count",
        "changed_part_count",
        "dropped_part_count",
        "added_part_count",
        "unknown_part_unaccounted_count",
        "part_denominator_reconciled",
        "has_formulas",
        "recalc_claimed_clean",
        "spot_check_count",
        "spot_check_matched_count",
        "spot_check_mismatch_count",
        "spot_check_unknown_count",
        "recalc_verified_by_spot_checks",
        "structural_valid",
        "validator_repair_count",
        "post_repair_revalidated",
        "rendered_inspect_status",
        "rendered_inspect_digest_present",
        "tracked_changes_dropped",
        "comments_dropped",
        "annotations_reconciled",
        "faithful_verified",
        "absence_claimable",
    }
)

REQUIRED_PART_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "part_id",
        "transform_id",
        "part_path",
        "part_kind",
        "disposition",
        "digest_shape_valid",
        "absence_claimable",
    }
)

REQUIRED_SPOT_CHECK_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "spot_check_id",
        "transform_id",
        "cell_ref",
        "check_state",
        "evidence_digest_present",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "transform_audits",
        "part_audits",
        "spot_check_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_transforms",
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
        "live_converter_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class DocRoundtripFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DocRoundtripFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise DocRoundtripFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise DocRoundtripFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise DocRoundtripFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except DocRoundtripFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise DocRoundtripFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_whole_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in WHOLE_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _is_placeholder_text(text: str | None) -> bool:
    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    return _norm_key(stripped) in PLACEHOLDER_TEXT_TOKENS


def _is_placeholder_or_error_spot_value(val: str | None) -> bool:
    if val is None:
        return True
    stripped = val.strip()
    if not stripped:
        return True
    low = stripped.lower()
    if low in SPOT_CHECK_ERROR_TOKENS or _SPREADSHEET_ERR_RX.match(stripped):
        return True
    if _norm_key(stripped) in PLACEHOLDER_TEXT_TOKENS or _norm_key(stripped) in {"nan", "inf", "infinity", "error", "err"}:
        return True
    return False


def _is_substantive_text(text: str | None, *, min_len: int) -> bool:
    if _is_placeholder_text(text):
        return False
    assert text is not None
    stripped = text.strip()
    if len(stripped) < min_len:
        return False
    alpha_chars = [ch.lower() for ch in stripped if ch.isascii() and ch.isalpha()]
    if len(alpha_chars) < 4:
        return False
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped).lower()
    if len(set(alnum)) < 3 or len(set(alpha_chars)) < 4:
        return False
    if len(alnum) >= 8 and any(
        alnum == alnum[:p] * (len(alnum) // p) for p in range(1, len(alnum) // 2 + 1) if len(alnum) % p == 0
    ):
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens or any(tok in DEGENERATE_WORD_TOKENS for tok in tokens):
        return False
    for tok in tokens:
        if len(tok) >= 4 and len(set(tok)) <= 1:
            return False
        if re.search(r"(.)\1{3,}", tok):
            return False
    if len(tokens) >= 2:
        unique_tokens = set(tokens)
        if len(unique_tokens) == 1:
            return False
        if len(tokens) >= 3 and len(unique_tokens) * 2 < len(tokens):
            return False
        if len(tokens) >= 4 and max(tokens.count(t) for t in unique_tokens) * 2 >= len(tokens):
            return False
        if all(len(set(t)) <= 2 for t in tokens):
            return False
        if sum(len(t) for t in tokens) >= 12 and not any(ch in "aeiouy" for ch in alpha_chars):
            return False
    return True


def _is_degenerate_sha256(digest: str | None) -> bool:
    if digest is None or not _SHA256_DIGEST_RX.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    if len(set(hx)) < 4:
        return True
    if any(hx == hx[:p] * (64 // p) for p in (1, 2, 4, 8)):
        return True
    return False


def _is_valid_ipv6_token(token: str) -> bool:
    if ":" not in token or len(token) < 2 or re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        return isinstance(ipaddress.ip_address(token), ipaddress.IPv6Address)
    except ValueError:
        return False


def redact_identifiers(text: str, *, include_bare_hostnames: bool = False) -> tuple[str, list[str]]:
    """Mask identifier shapes in a string; returns ``(redacted_text, matched_kinds)``."""
    if not isinstance(text, str) or not text:
        return text, []
    stripped = text.strip()
    if _OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _IDENTIFIER_PATTERNS:
        if kind == "ipv6":
            found_v6 = False

            def _sub_v6(m: re.Match[str]) -> str:
                nonlocal found_v6
                tok = m.group(0)
                if _is_valid_ipv6_token(tok):
                    found_v6 = True
                    return "[MASKED_IDENTIFIER:ipv6]"
                return tok

            out = rx.sub(_sub_v6, out)
            if found_v6:
                hits.append("ipv6")
            continue
        if rx.search(out):
            hits.append(kind)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)
    if include_bare_hostnames and _BARE_HOSTNAME_RX.search(out):
        hits.append("bare_hostname")
        out = _BARE_HOSTNAME_RX.sub("[MASKED_IDENTIFIER:bare_hostname]", out)
    return out, sorted(set(hits))


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise DocRoundtripFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _check_opt_bool(val: Any, field: str) -> bool | None:
    if val is None:
        return None
    return _require_strict_bool(val, field)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise DocRoundtripFailure("non_finite_constant", f"{field} must be finite strict int")
        raise DocRoundtripFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise DocRoundtripFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise DocRoundtripFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DocRoundtripFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise DocRoundtripFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_clean_part_path(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DocRoundtripFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_PART_PATH_RX.match(val) or ".." in val.split("/") or val.startswith("/"):
        raise DocRoundtripFailure("invalid_part_path", f"{field} must be a safe relative part path: {val!r}")
    return val


def _check_clean_cell_ref(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DocRoundtripFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_CELL_REF_RX.match(val):
        raise DocRoundtripFailure("invalid_cell_ref", f"{field} failed clean ASCII cell_ref check: {val!r}")
    return val


def _check_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DocRoundtripFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise DocRoundtripFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise DocRoundtripFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DocRoundtripFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise DocRoundtripFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise DocRoundtripFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DocRoundtripFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise DocRoundtripFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DocRoundtripFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise DocRoundtripFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise DocRoundtripFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise DocRoundtripFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise DocRoundtripFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_transforms", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_parts", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_spot_checks", MAX_SECTION_FLOOR, MAX_SECTION_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_text_len", MIN_TEXT_LEN_FLOOR, MIN_TEXT_LEN_CEILING),
        ("min_spot_checks_per_formula_transform", MIN_SPOT_CHECKS_FLOOR, MIN_SPOT_CHECKS_CEILING),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise DocRoundtripFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_transform_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "transform_seal"}
    return TRANSFORM_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_part_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "part_seal"}
    return PART_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_spot_check_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "spot_check_seal"}
    return SPOT_CHECK_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_transform_record(
    *,
    transform_id: str,
    run_id: str,
    artifact_id: str,
    artifact_format: str,
    source_artifact_digest: str | None,
    output_artifact_digest: str | None,
    declared_source_part_count: int | None,
    declared_output_part_count: int | None,
    declared_dropped_part_count: int | None,
    recorded_at_utc: str,
    has_formulas: bool = False,
    recalc_claimed_clean: bool = False,
    structural_valid: bool | None = True,
    validator_repair_count: int = 0,
    post_repair_revalidated: bool | None = True,
    rendered_inspect_status: str = "passed",
    rendered_inspect_digest: str | None = None,
    tracked_changes_in: int | None = 0,
    tracked_changes_preserved: int | None = 0,
    tracked_changes_dropped: int | None = 0,
    comments_in: int | None = 0,
    comments_preserved: int | None = 0,
    comments_dropped: int | None = 0,
    claimed_faithful: bool | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "transform.recorded_at_utc")
    fmt = _check_clean_id(artifact_format, "transform.artifact_format")
    if fmt not in ARTIFACT_FORMATS:
        raise DocRoundtripFailure("invalid_format", f"Unsupported artifact_format: {fmt!r}")
    rstat = _check_clean_id(rendered_inspect_status, "transform.rendered_inspect_status")
    if rstat not in RENDERED_INSPECT_STATUSES:
        raise DocRoundtripFailure("invalid_inspect_status", f"Invalid rendered_inspect_status: {rstat!r}")
    rec: dict[str, Any] = {
        "schema": TRANSFORM_SCHEMA,
        "transform_id": _check_clean_id(transform_id, "transform.transform_id"),
        "run_id": _check_clean_id(run_id, "transform.run_id"),
        "artifact_id": _check_clean_id(artifact_id, "transform.artifact_id"),
        "artifact_format": fmt,
        "source_artifact_digest": _check_opt_sha256(source_artifact_digest, "transform.source_artifact_digest"),
        "output_artifact_digest": _check_opt_sha256(output_artifact_digest, "transform.output_artifact_digest"),
        "declared_source_part_count": _check_opt_int(
            declared_source_part_count, "transform.declared_source_part_count", lo=0, hi=MAX_SECTION_CEILING
        ),
        "declared_output_part_count": _check_opt_int(
            declared_output_part_count, "transform.declared_output_part_count", lo=0, hi=MAX_SECTION_CEILING
        ),
        "declared_dropped_part_count": _check_opt_int(
            declared_dropped_part_count, "transform.declared_dropped_part_count", lo=0, hi=MAX_SECTION_CEILING
        ),
        "has_formulas": _require_strict_bool(has_formulas, "transform.has_formulas"),
        "recalc_claimed_clean": _require_strict_bool(recalc_claimed_clean, "transform.recalc_claimed_clean"),
        "structural_valid": _check_opt_bool(structural_valid, "transform.structural_valid"),
        "validator_repair_count": _require_strict_int(
            validator_repair_count, "transform.validator_repair_count", lo=0, hi=MAX_VALIDATOR_REPAIRS
        ),
        "post_repair_revalidated": _check_opt_bool(post_repair_revalidated, "transform.post_repair_revalidated"),
        "rendered_inspect_status": rstat,
        "rendered_inspect_digest": _check_opt_sha256(rendered_inspect_digest, "transform.rendered_inspect_digest"),
        "tracked_changes_in": _check_opt_int(tracked_changes_in, "transform.tracked_changes_in", lo=0, hi=100_000),
        "tracked_changes_preserved": _check_opt_int(
            tracked_changes_preserved, "transform.tracked_changes_preserved", lo=0, hi=100_000
        ),
        "tracked_changes_dropped": _check_opt_int(
            tracked_changes_dropped, "transform.tracked_changes_dropped", lo=0, hi=100_000
        ),
        "comments_in": _check_opt_int(comments_in, "transform.comments_in", lo=0, hi=100_000),
        "comments_preserved": _check_opt_int(comments_preserved, "transform.comments_preserved", lo=0, hi=100_000),
        "comments_dropped": _check_opt_int(comments_dropped, "transform.comments_dropped", lo=0, hi=100_000),
        "claimed_faithful": _check_opt_bool(claimed_faithful, "transform.claimed_faithful"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "transform.declared_label", max_len=128),
    }
    rec["transform_seal"] = compute_transform_seal(rec)
    return rec


def build_part_record(
    *,
    part_id: str,
    run_id: str,
    transform_id: str,
    part_path: str,
    part_kind: str,
    disposition: str,
    source_digest: str | None,
    output_digest: str | None,
    recorded_at_utc: str,
    disposition_reason: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "part.recorded_at_utc")
    pkind = _check_clean_id(part_kind, "part.part_kind")
    if pkind not in KNOWN_PART_KINDS:
        raise DocRoundtripFailure("invalid_part_kind", f"Invalid part_kind: {pkind!r}")
    disp = _check_clean_id(disposition, "part.disposition")
    if disp not in PART_DISPOSITIONS:
        raise DocRoundtripFailure("invalid_disposition", f"Invalid disposition: {disp!r}")
    rec: dict[str, Any] = {
        "schema": PART_SCHEMA,
        "part_id": _check_clean_id(part_id, "part.part_id"),
        "run_id": _check_clean_id(run_id, "part.run_id"),
        "transform_id": _check_clean_id(transform_id, "part.transform_id"),
        "part_path": _check_clean_part_path(part_path, "part.part_path"),
        "part_kind": pkind,
        "disposition": disp,
        "source_digest": _check_opt_sha256(source_digest, "part.source_digest"),
        "output_digest": _check_opt_sha256(output_digest, "part.output_digest"),
        "disposition_reason": _check_opt_text(disposition_reason, "part.disposition_reason", allow_empty=True),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "part.declared_label", max_len=128),
    }
    rec["part_seal"] = compute_part_seal(rec)
    return rec


def build_spot_check_record(
    *,
    spot_check_id: str,
    run_id: str,
    transform_id: str,
    cell_ref: str,
    expected_value: str | None,
    observed_value: str | None,
    evidence_digest: str | None,
    recorded_at_utc: str,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "spot_check.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SPOT_CHECK_SCHEMA,
        "spot_check_id": _check_clean_id(spot_check_id, "spot_check.spot_check_id"),
        "run_id": _check_clean_id(run_id, "spot_check.run_id"),
        "transform_id": _check_clean_id(transform_id, "spot_check.transform_id"),
        "cell_ref": _check_clean_cell_ref(cell_ref, "spot_check.cell_ref"),
        "expected_value": _check_opt_text(expected_value, "spot_check.expected_value", max_len=128, allow_empty=True),
        "observed_value": _check_opt_text(observed_value, "spot_check.observed_value", max_len=128, allow_empty=True),
        "evidence_digest": _check_opt_sha256(evidence_digest, "spot_check.evidence_digest"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "spot_check.declared_label", max_len=128),
    }
    rec["spot_check_seal"] = compute_spot_check_seal(rec)
    return rec


def _normalize_transforms(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DocRoundtripFailure("type_error", "transforms must be a sequence or null")
    if len(raw_list) > max_records:
        raise DocRoundtripFailure("out_of_bounds", f"transforms exceeds max_transforms={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DocRoundtripFailure("type_error", f"transforms[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TRANSFORM_KEYS)
        if unk:
            raise DocRoundtripFailure("unknown_key", f"Unknown key(s) in transforms[{idx}]: {unk}")
        miss = sorted(REQUIRED_TRANSFORM_KEYS - set(raw.keys()))
        if miss:
            raise DocRoundtripFailure("missing_field", f"Missing key(s) in transforms[{idx}]: {miss}")
        if raw["schema"] != TRANSFORM_SCHEMA:
            raise DocRoundtripFailure("invalid_schema", f"transforms[{idx}].schema must be {TRANSFORM_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"transforms[{idx}].recorded_at_utc")
        fmt = _check_clean_id(raw["artifact_format"], f"transforms[{idx}].artifact_format")
        if fmt not in ARTIFACT_FORMATS:
            raise DocRoundtripFailure("invalid_format", f"transforms[{idx}].artifact_format invalid: {fmt!r}")
        rstat = _check_clean_id(raw["rendered_inspect_status"], f"transforms[{idx}].rendered_inspect_status")
        if rstat not in RENDERED_INSPECT_STATUSES:
            raise DocRoundtripFailure(
                "invalid_inspect_status", f"transforms[{idx}].rendered_inspect_status invalid: {rstat!r}"
            )
        seal = raw["transform_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _TRANSFORM_SEAL_RX.match(seal):
                raise DocRoundtripFailure("invalid_transform_seal", f"transforms[{idx}].transform_seal malformed")
            if compute_transform_seal(raw) != seal:
                raise DocRoundtripFailure("forged_transform_seal", f"transforms[{idx}].transform_seal mismatch")
        out.append(
            {
                "transform_id": _check_clean_id(raw["transform_id"], f"transforms[{idx}].transform_id"),
                "run_id": _check_clean_id(raw["run_id"], f"transforms[{idx}].run_id"),
                "artifact_id": _check_clean_id(raw["artifact_id"], f"transforms[{idx}].artifact_id"),
                "artifact_format": fmt,
                "source_artifact_digest": _check_opt_sha256(
                    raw["source_artifact_digest"], f"transforms[{idx}].source_artifact_digest"
                ),
                "output_artifact_digest": _check_opt_sha256(
                    raw["output_artifact_digest"], f"transforms[{idx}].output_artifact_digest"
                ),
                "declared_source_part_count": _check_opt_int(
                    raw["declared_source_part_count"],
                    f"transforms[{idx}].declared_source_part_count",
                    lo=0,
                    hi=MAX_SECTION_CEILING,
                ),
                "declared_output_part_count": _check_opt_int(
                    raw["declared_output_part_count"],
                    f"transforms[{idx}].declared_output_part_count",
                    lo=0,
                    hi=MAX_SECTION_CEILING,
                ),
                "declared_dropped_part_count": _check_opt_int(
                    raw["declared_dropped_part_count"],
                    f"transforms[{idx}].declared_dropped_part_count",
                    lo=0,
                    hi=MAX_SECTION_CEILING,
                ),
                "has_formulas": _require_strict_bool(raw["has_formulas"], f"transforms[{idx}].has_formulas"),
                "recalc_claimed_clean": _require_strict_bool(
                    raw["recalc_claimed_clean"], f"transforms[{idx}].recalc_claimed_clean"
                ),
                "structural_valid": _check_opt_bool(raw["structural_valid"], f"transforms[{idx}].structural_valid"),
                "validator_repair_count": _require_strict_int(
                    raw["validator_repair_count"], f"transforms[{idx}].validator_repair_count", lo=0, hi=MAX_VALIDATOR_REPAIRS
                ),
                "post_repair_revalidated": _check_opt_bool(
                    raw["post_repair_revalidated"], f"transforms[{idx}].post_repair_revalidated"
                ),
                "rendered_inspect_status": rstat,
                "rendered_inspect_digest": _check_opt_sha256(
                    raw["rendered_inspect_digest"], f"transforms[{idx}].rendered_inspect_digest"
                ),
                "tracked_changes_in": _check_opt_int(
                    raw["tracked_changes_in"], f"transforms[{idx}].tracked_changes_in", lo=0, hi=100_000
                ),
                "tracked_changes_preserved": _check_opt_int(
                    raw["tracked_changes_preserved"], f"transforms[{idx}].tracked_changes_preserved", lo=0, hi=100_000
                ),
                "tracked_changes_dropped": _check_opt_int(
                    raw["tracked_changes_dropped"], f"transforms[{idx}].tracked_changes_dropped", lo=0, hi=100_000
                ),
                "comments_in": _check_opt_int(raw["comments_in"], f"transforms[{idx}].comments_in", lo=0, hi=100_000),
                "comments_preserved": _check_opt_int(
                    raw["comments_preserved"], f"transforms[{idx}].comments_preserved", lo=0, hi=100_000
                ),
                "comments_dropped": _check_opt_int(
                    raw["comments_dropped"], f"transforms[{idx}].comments_dropped", lo=0, hi=100_000
                ),
                "claimed_faithful": _check_opt_bool(raw["claimed_faithful"], f"transforms[{idx}].claimed_faithful"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(
                    raw.get("declared_label"), f"transforms[{idx}].declared_label", max_len=128
                ),
                "transform_seal": seal,
            }
        )
    out.sort(key=lambda t: (t["transform_id"], t["artifact_id"]))
    return out, unsealed


def _normalize_parts(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DocRoundtripFailure("type_error", "parts must be a sequence or null")
    if len(raw_list) > max_records:
        raise DocRoundtripFailure("out_of_bounds", f"parts exceeds max_parts={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DocRoundtripFailure("type_error", f"parts[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PART_KEYS)
        if unk:
            raise DocRoundtripFailure("unknown_key", f"Unknown key(s) in parts[{idx}]: {unk}")
        miss = sorted(REQUIRED_PART_KEYS - set(raw.keys()))
        if miss:
            raise DocRoundtripFailure("missing_field", f"Missing key(s) in parts[{idx}]: {miss}")
        if raw["schema"] != PART_SCHEMA:
            raise DocRoundtripFailure("invalid_schema", f"parts[{idx}].schema must be {PART_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"parts[{idx}].recorded_at_utc")
        pkind = _check_clean_id(raw["part_kind"], f"parts[{idx}].part_kind")
        if pkind not in KNOWN_PART_KINDS:
            raise DocRoundtripFailure("invalid_part_kind", f"parts[{idx}].part_kind invalid: {pkind!r}")
        disp = _check_clean_id(raw["disposition"], f"parts[{idx}].disposition")
        if disp not in PART_DISPOSITIONS:
            raise DocRoundtripFailure("invalid_disposition", f"parts[{idx}].disposition invalid: {disp!r}")
        seal = raw["part_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _PART_SEAL_RX.match(seal):
                raise DocRoundtripFailure("invalid_part_seal", f"parts[{idx}].part_seal malformed")
            if compute_part_seal(raw) != seal:
                raise DocRoundtripFailure("forged_part_seal", f"parts[{idx}].part_seal mismatch")
        out.append(
            {
                "part_id": _check_clean_id(raw["part_id"], f"parts[{idx}].part_id"),
                "run_id": _check_clean_id(raw["run_id"], f"parts[{idx}].run_id"),
                "transform_id": _check_clean_id(raw["transform_id"], f"parts[{idx}].transform_id"),
                "part_path": _check_clean_part_path(raw["part_path"], f"parts[{idx}].part_path"),
                "part_kind": pkind,
                "disposition": disp,
                "source_digest": _check_opt_sha256(raw["source_digest"], f"parts[{idx}].source_digest"),
                "output_digest": _check_opt_sha256(raw["output_digest"], f"parts[{idx}].output_digest"),
                "disposition_reason": _check_opt_text(
                    raw["disposition_reason"], f"parts[{idx}].disposition_reason", allow_empty=True
                ),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"parts[{idx}].declared_label", max_len=128),
                "part_seal": seal,
            }
        )
    out.sort(key=lambda p: (p["transform_id"], p["part_path"], p["part_id"]))
    return out, unsealed


def _normalize_spot_checks(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DocRoundtripFailure("type_error", "spot_checks must be a sequence or null")
    if len(raw_list) > max_records:
        raise DocRoundtripFailure("out_of_bounds", f"spot_checks exceeds max_spot_checks={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DocRoundtripFailure("type_error", f"spot_checks[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SPOT_CHECK_KEYS)
        if unk:
            raise DocRoundtripFailure("unknown_key", f"Unknown key(s) in spot_checks[{idx}]: {unk}")
        miss = sorted(REQUIRED_SPOT_CHECK_KEYS - set(raw.keys()))
        if miss:
            raise DocRoundtripFailure("missing_field", f"Missing key(s) in spot_checks[{idx}]: {miss}")
        if raw["schema"] != SPOT_CHECK_SCHEMA:
            raise DocRoundtripFailure("invalid_schema", f"spot_checks[{idx}].schema must be {SPOT_CHECK_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"spot_checks[{idx}].recorded_at_utc")
        seal = raw["spot_check_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SPOT_CHECK_SEAL_RX.match(seal):
                raise DocRoundtripFailure("invalid_spot_check_seal", f"spot_checks[{idx}].spot_check_seal malformed")
            if compute_spot_check_seal(raw) != seal:
                raise DocRoundtripFailure("forged_spot_check_seal", f"spot_checks[{idx}].spot_check_seal mismatch")
        out.append(
            {
                "spot_check_id": _check_clean_id(raw["spot_check_id"], f"spot_checks[{idx}].spot_check_id"),
                "run_id": _check_clean_id(raw["run_id"], f"spot_checks[{idx}].run_id"),
                "transform_id": _check_clean_id(raw["transform_id"], f"spot_checks[{idx}].transform_id"),
                "cell_ref": _check_clean_cell_ref(raw["cell_ref"], f"spot_checks[{idx}].cell_ref"),
                "expected_value": _check_opt_text(
                    raw["expected_value"], f"spot_checks[{idx}].expected_value", max_len=128, allow_empty=True
                ),
                "observed_value": _check_opt_text(
                    raw["observed_value"], f"spot_checks[{idx}].observed_value", max_len=128, allow_empty=True
                ),
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"spot_checks[{idx}].evidence_digest"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(
                    raw.get("declared_label"), f"spot_checks[{idx}].declared_label", max_len=128
                ),
                "spot_check_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["transform_id"], s["cell_ref"], s["spot_check_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for top_field, bare in (("run_id", False), ("node_id", False), ("declared_label", True), ("declared_scope", True)):
        val = report.get(top_field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val, include_bare_hostnames=bare)
            if hits:
                leaks.append(f"{top_field}:{','.join(hits)}")
    for ta in report.get("transform_audits") or ():
        if isinstance(ta, Mapping):
            for field in ("transform_id", "artifact_id"):
                val = ta.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"transform_audits.{field}:{','.join(hits)}")
    for pa in report.get("part_audits") or ():
        if isinstance(pa, Mapping):
            for field in ("part_id", "transform_id", "part_path"):
                val = pa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"part_audits.{field}:{','.join(hits)}")
    for sa in report.get("spot_check_audits") or ():
        if isinstance(sa, Mapping):
            for field in ("spot_check_id", "transform_id", "cell_ref"):
                val = sa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"spot_check_audits.{field}:{','.join(hits)}")
    for list_field in ("contradictions", "caveats"):
        for item in report.get(list_field) or ():
            if isinstance(item, str):
                _, hits = redact_identifiers(item, include_bare_hostnames=True)
                if hits:
                    leaks.append(f"{list_field}:{','.join(hits)}")
    return leaks


def evaluate_doc_roundtrip_fidelity(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    transforms: Sequence[Mapping[str, Any]] | None = None,
    parts: Sequence[Mapping[str, Any]] | None = None,
    spot_checks: Sequence[Mapping[str, Any]] | None = None,
    declared_total_transforms: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit offline document round-trip transform records, parts, spot-checks, visual inspection, repairs, and annotations."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = _check_opt_int(declared_total_transforms, "declared_total_transforms", lo=0, hi=MAX_SECTION_CEILING)

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None:
        eff_rid, rid_h = redact_identifiers(eff_rid, include_bare_hostnames=False)
        if rid_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_run_id:{eff_rid}")
    if eff_node is not None:
        eff_node, nh = redact_identifiers(eff_node, include_bare_hostnames=False)
        if nh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node_id:{eff_node}")
    if eff_lbl is not None:
        eff_lbl, lh = redact_identifiers(eff_lbl, include_bare_hostnames=True)
        if lh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_label:{eff_lbl}")
    if eff_scope is not None:
        eff_scope, sh = redact_identifiers(eff_scope, include_bare_hostnames=True)
        if sh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_scope:{eff_scope}")

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise DocRoundtripFailure(
                "unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)"
            )
        if s_clean not in VALID_SURFACES:
            raise DocRoundtripFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DocRoundtripFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_transforms, tr_unsealed = _normalize_transforms(transforms, max_records=eff_policy["max_transforms"])
    norm_parts, pt_unsealed = _normalize_parts(parts, max_records=eff_policy["max_parts"])
    norm_checks, sc_unsealed = _normalize_spot_checks(spot_checks, max_records=eff_policy["max_spot_checks"])

    unsealed_record_count = tr_unsealed + pt_unsealed + sc_unsealed
    if tr_unsealed:
        reasons.append("unsealed_transform_record")
    if pt_unsealed:
        reasons.append("unsealed_part_record")
    if sc_unsealed:
        reasons.append("unsealed_spot_check_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_transform_count = 0
    duplicate_part_count = 0
    duplicate_spot_check_count = 0
    is_stale = False

    def _check_freshness(ts_str: str | None, label: str) -> bool:
        nonlocal future_record_count, stale_record_count, is_stale, missing_gate_count
        if ts_str is None:
            missing_gate_count += 1
            reasons.append(f"missing_timestamp_{label}")
            return False
        dt = parse_iso_utc(ts_str, label)
        if as_of_dt is not None:
            if (dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_timestamp:{label}")
                return False
            if (as_of_dt - dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append(f"stale_record_{label}")
                return False
        return True

    # Collect unique transforms first so part/spot-check orphan bindings can be checked accurately.
    unique_transforms: list[dict[str, Any]] = []
    seen_transform_ids: set[str] = set()
    for t in norm_transforms:
        tid = t["transform_id"]
        red_tid, tid_h = redact_identifiers(tid, include_bare_hostnames=True)
        red_aid, aid_h = redact_identifiers(t["artifact_id"], include_bare_hostnames=True)
        _, dl_h = redact_identifiers(t["declared_label"] or "", include_bare_hostnames=True)
        if tid_h or aid_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_transform:{red_tid}")
        if tid in seen_transform_ids:
            duplicate_transform_count += 1
            refusals.append("duplicate_transform_refused")
            contradictions.append(f"duplicate_transform:{red_tid}")
            continue
        seen_transform_ids.add(tid)
        unique_transforms.append(t)

    # 1. Audit parts.
    seen_part_ids: set[str] = set()
    seen_part_paths: set[tuple[str, str]] = set()
    part_audits: list[dict[str, Any]] = []
    parts_by_transform: dict[str, list[dict[str, Any]]] = {}

    preserved_part_count = 0
    changed_part_count = 0
    dropped_part_count = 0
    added_part_count = 0
    unknown_part_preserved_count = 0
    unknown_part_dropped_count = 0
    unknown_part_unaccounted_count = 0

    for p in norm_parts:
        pid = p["part_id"]
        tid = p["transform_id"]
        red_pid, pid_h = redact_identifiers(pid, include_bare_hostnames=True)
        red_tid, tid_h = redact_identifiers(tid, include_bare_hostnames=True)
        red_path, path_h = redact_identifiers(p["part_path"], include_bare_hostnames=True)
        _, rsn_h = redact_identifiers(p["disposition_reason"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(p["declared_label"] or "", include_bare_hostnames=True)
        if pid_h or tid_h or path_h or rsn_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_part:{red_pid}")

        if pid in seen_part_ids or (tid, p["part_path"]) in seen_part_paths:
            duplicate_part_count += 1
            refusals.append("duplicate_part_refused")
            contradictions.append(f"duplicate_part:{red_pid}:{red_path}")
            continue
        seen_part_ids.add(pid)
        seen_part_paths.add((tid, p["part_path"]))

        _check_freshness(p["recorded_at_utc"], f"part.{pid}")
        if eff_rid is not None and p["run_id"] != eff_rid:
            refusals.append("cross_run_part_refused")
            contradictions.append(f"cross_run_part:{red_pid}")
        if tid not in seen_transform_ids:
            missing_gate_count += 1
            reasons.append("part_missing_transform_binding")
            contradictions.append(f"part_missing_transform:{red_pid}:{red_tid}")

        sd = p["source_digest"]
        od = p["output_digest"]
        sd_deg = sd is not None and _is_degenerate_sha256(sd)
        od_deg = od is not None and _is_degenerate_sha256(od)
        if sd_deg or od_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_part_digest:{red_pid}")

        sd_ok = sd is not None and not sd_deg
        od_ok = od is not None and not od_deg
        disp = p["disposition"]
        pkind = p["part_kind"]
        digest_shape_valid = False

        if disp == "preserved":
            preserved_part_count += 1
            if sd_ok and od_ok and sd == od:
                digest_shape_valid = True
            elif sd_ok and od_ok and sd != od:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"preserved_part_digest_mismatch:{red_pid}")
            else:
                missing_gate_count += 1
                reasons.append("missing_part_digest")
            if pkind == "unknown":
                unknown_part_preserved_count += 1
        elif disp == "changed":
            changed_part_count += 1
            if sd_ok and od_ok and sd != od:
                digest_shape_valid = True
            elif sd_ok and od_ok and sd == od:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"changed_part_digest_unchanged:{red_pid}")
            else:
                missing_gate_count += 1
                reasons.append("missing_part_digest")
            if pkind == "unknown":
                unknown_part_unaccounted_count += 1
                missing_gate_count += 1
                reasons.append("unknown_part_changed")
                contradictions.append(f"unknown_part_changed:{red_pid}:{red_path}")
        elif disp == "dropped":
            dropped_part_count += 1
            rsn_ok = _is_substantive_text(p["disposition_reason"], min_len=eff_policy["min_text_len"])
            if not rsn_ok:
                refusals.append("unnamed_dropped_part_refused")
                contradictions.append(f"unnamed_dropped_part:{red_pid}:{red_path}")
            if not sd_ok:
                missing_gate_count += 1
                reasons.append("missing_part_digest")
            elif od is not None:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"dropped_part_has_output_digest:{red_pid}")
            elif rsn_ok:
                digest_shape_valid = True
            if pkind == "unknown":
                unknown_part_dropped_count += 1
                caveats.append(f"unknown_part_named_dropped:{red_pid}:{red_path}")
        elif disp == "added":
            added_part_count += 1
            if od_ok and sd is None:
                digest_shape_valid = True
            elif sd is not None:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"added_part_has_source_digest:{red_pid}")
            else:
                missing_gate_count += 1
                reasons.append("missing_part_digest")
            if pkind == "unknown":
                unknown_part_unaccounted_count += 1
                missing_gate_count += 1
                reasons.append("unknown_part_added")
        else:
            unknown_part_unaccounted_count += 1
            missing_gate_count += 1
            reasons.append("unknown_part_disposition")
            contradictions.append(f"unknown_part_disposition:{red_pid}:{red_path}")

        parts_by_transform.setdefault(tid, []).append(
            {
                "part_id": pid,
                "part_kind": pkind,
                "disposition": disp,
                "source_digest_present": sd is not None,
                "output_digest_present": od is not None,
                "digest_shape_valid": digest_shape_valid,
                "part_seal_present": p["part_seal"] is not None,
            }
        )
        part_audits.append(
            {
                "part_id": red_pid,
                "transform_id": red_tid,
                "part_path": red_path,
                "part_kind": pkind,
                "disposition": disp,
                "digest_shape_valid": digest_shape_valid,
                "absence_claimable": False,
            }
        )

    # 2. Audit spot-checks (re-derive equality; never trust caller claims).
    seen_sc_ids: set[str] = set()
    seen_sc_cells: set[tuple[str, str]] = set()
    spot_check_audits: list[dict[str, Any]] = []
    checks_by_transform: dict[str, list[dict[str, Any]]] = {}

    spot_check_matched_count = 0
    spot_check_mismatch_count = 0
    spot_check_unknown_count = 0

    for s in norm_checks:
        scid = s["spot_check_id"]
        tid = s["transform_id"]
        cref = s["cell_ref"]
        red_scid, scid_h = redact_identifiers(scid, include_bare_hostnames=True)
        red_tid, tid_h = redact_identifiers(tid, include_bare_hostnames=True)
        red_cref, cref_h = redact_identifiers(cref, include_bare_hostnames=True)
        _, exp_h = redact_identifiers(s["expected_value"] or "", include_bare_hostnames=True)
        _, obs_h = redact_identifiers(s["observed_value"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(s["declared_label"] or "", include_bare_hostnames=True)
        if scid_h or tid_h or cref_h or exp_h or obs_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_spot_check:{red_scid}")

        if scid in seen_sc_ids or (tid, cref) in seen_sc_cells:
            duplicate_spot_check_count += 1
            refusals.append("duplicate_spot_check_refused")
            contradictions.append(f"duplicate_spot_check:{red_scid}:{red_cref}")
            continue
        seen_sc_ids.add(scid)
        seen_sc_cells.add((tid, cref))

        sc_fresh = _check_freshness(s["recorded_at_utc"], f"spot_check.{scid}")
        if eff_rid is not None and s["run_id"] != eff_rid:
            refusals.append("cross_run_spot_check_refused")
            contradictions.append(f"cross_run_spot_check:{red_scid}")
        if tid not in seen_transform_ids:
            missing_gate_count += 1
            reasons.append("spot_check_missing_transform_binding")
            contradictions.append(f"spot_check_missing_transform:{red_scid}:{red_tid}")

        dig = s["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_ok = dig is not None and not dig_deg
        if dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_spot_check_digest:{red_scid}")

        exp_v = s["expected_value"]
        obs_v = s["observed_value"]
        if (
            exp_v is None
            or obs_v is None
            or exp_v == ""
            or obs_v == ""
            or not dig_ok
            or not sc_fresh
            or s["spot_check_seal"] is None
        ):
            check_state = "unknown"
            spot_check_unknown_count += 1
            missing_gate_count += 1
            reasons.append("spot_check_incomplete")
        elif _is_placeholder_or_error_spot_value(exp_v) or _is_placeholder_or_error_spot_value(obs_v):
            check_state = "unknown"
            spot_check_unknown_count += 1
            missing_gate_count += 1
            reasons.append("spot_check_placeholder_or_error_value")
            contradictions.append(f"spot_check_placeholder_or_error_value:{red_scid}:{red_cref}")
        elif exp_v == obs_v:
            check_state = "matched"
            spot_check_matched_count += 1
        else:
            check_state = "mismatch"
            spot_check_mismatch_count += 1
            contradictions.append(f"spot_check_value_mismatch:{red_scid}:{red_cref}")

        checks_by_transform.setdefault(tid, []).append(
            {
                "spot_check_id": scid,
                "check_state": check_state,
                "evidence_digest_present": dig_ok,
            }
        )
        spot_check_audits.append(
            {
                "spot_check_id": red_scid,
                "transform_id": red_tid,
                "cell_ref": red_cref,
                "check_state": check_state,
                "evidence_digest_present": dig_ok,
                "absence_claimable": False,
            }
        )

    # 3. Audit transform records.
    transform_audits: list[dict[str, Any]] = []
    recalc_without_spot_check_count = 0
    rendered_inspect_passed_count = 0
    rendered_inspect_issues_count = 0
    rendered_inspect_missing_count = 0
    validator_repair_total = 0
    unverified_repair_count = 0
    tracked_changes_in_total = 0
    tracked_changes_preserved_total = 0
    tracked_changes_dropped_total = 0
    comments_in_total = 0
    comments_preserved_total = 0
    comments_dropped_total = 0
    annotation_unknown_transform_count = 0

    for t in unique_transforms:
        tid = t["transform_id"]
        red_tid, _ = redact_identifiers(tid, include_bare_hostnames=True)
        red_aid, _ = redact_identifiers(t["artifact_id"], include_bare_hostnames=True)

        tr_fresh = _check_freshness(t["recorded_at_utc"], f"transform.{tid}")
        cross_run = eff_rid is not None and t["run_id"] != eff_rid
        if cross_run:
            refusals.append("cross_run_transform_refused")
            contradictions.append(f"cross_run_transform:{red_tid}")

        src_dig = t["source_artifact_digest"]
        out_dig = t["output_artifact_digest"]
        src_deg = src_dig is not None and _is_degenerate_sha256(src_dig)
        out_deg = out_dig is not None and _is_degenerate_sha256(out_dig)
        if src_deg or out_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_transform_digest:{red_tid}")
        art_digs_ok = src_dig is not None and not src_deg and out_dig is not None and not out_deg
        if not art_digs_ok and not (src_deg or out_deg):
            missing_gate_count += 1
            reasons.append("missing_transform_artifact_digest")

        # Part denominator reconciliation for this transform.
        t_parts = parts_by_transform.get(tid, [])
        t_pres = sum(1 for x in t_parts if x["disposition"] == "preserved")
        t_chg = sum(1 for x in t_parts if x["disposition"] == "changed")
        t_drp = sum(1 for x in t_parts if x["disposition"] == "dropped")
        t_add = sum(1 for x in t_parts if x["disposition"] == "added")
        t_unk_unacc = sum(
            1
            for x in t_parts
            if (x["disposition"] == "unknown")
            or (x["part_kind"] == "unknown" and x["disposition"] in {"changed", "added"})
        )
        t_actual_src = t_pres + t_chg + t_drp + sum(
            1 for x in t_parts if x["disposition"] == "unknown" and x["source_digest_present"]
        )
        t_actual_out = t_pres + t_chg + t_add + sum(
            1 for x in t_parts if x["disposition"] == "unknown" and x["output_digest_present"]
        )
        t_all_parts_dig_ok = bool(t_parts) and all(x["digest_shape_valid"] and x["part_seal_present"] for x in t_parts)

        decl_src = t["declared_source_part_count"]
        decl_out = t["declared_output_part_count"]
        decl_drp = t["declared_dropped_part_count"]
        part_denom_ok = False
        if decl_src is None or decl_out is None or decl_drp is None:
            missing_gate_count += 1
            reasons.append("missing_part_denominator")
        elif decl_src == 0 or not t_parts:
            missing_gate_count += 1
            reasons.append("empty_parts_for_transform")
        elif decl_src != t_actual_src or decl_out != t_actual_out or decl_drp != t_drp:
            refusals.append("denominator_mismatch_refused")
            contradictions.append(
                f"part_denominator_mismatch:{red_tid}:src={decl_src}!={t_actual_src},out={decl_out}!={t_actual_out},drp={decl_drp}!={t_drp}"
            )
        else:
            part_denom_ok = True

        # Cross-check artifact digest equality against part dispositions in both directions.
        if art_digs_ok and t_parts:
            has_mutated_part = t_chg > 0 or t_drp > 0 or t_add > 0
            if has_mutated_part and src_dig == out_dig:
                refusals.append("artifact_digest_contradicts_parts_refused")
                contradictions.append(f"artifact_digest_unchanged_with_mutated_parts:{red_tid}")
            elif (not has_mutated_part) and t_pres > 0 and t_unk_unacc == 0 and src_dig != out_dig:
                refusals.append("artifact_digest_contradicts_parts_refused")
                contradictions.append(f"artifact_digest_changed_with_all_parts_preserved:{red_tid}")

        # Formula recalc vs spot-check separation (derive formula gate from part shape too).
        has_formula_parts = any(x["part_kind"] == "formula_sheet" for x in t_parts)
        effective_has_formulas = t["has_formulas"] or has_formula_parts
        if has_formula_parts and not t["has_formulas"]:
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"formula_flag_contradicts_part_shape:{red_tid}")

        t_checks = checks_by_transform.get(tid, [])
        t_sc_m = sum(1 for x in t_checks if x["check_state"] == "matched")
        t_sc_mm = sum(1 for x in t_checks if x["check_state"] == "mismatch")
        t_sc_u = sum(1 for x in t_checks if x["check_state"] == "unknown")
        needs_sc = effective_has_formulas or t["recalc_claimed_clean"]
        recalc_verified = not needs_sc
        dirty_recalc = effective_has_formulas and not t["recalc_claimed_clean"]
        if needs_sc:
            if t_sc_m + t_sc_mm < eff_policy["min_spot_checks_per_formula_transform"]:
                recalc_without_spot_check_count += 1
                missing_gate_count += 1
                reasons.append("recalc_claim_without_spot_checks")
                caveats.append(f"recalc_proves_eval_not_correctness:{red_tid}")
            elif t_sc_mm > 0:
                if t["recalc_claimed_clean"]:
                    refusals.append("recalc_clean_contradicts_spot_check_refused")
                    contradictions.append(f"recalc_clean_with_spot_check_mismatch:{red_tid}:{t_sc_mm}")
            elif t_sc_u > 0:
                missing_gate_count += 1
                reasons.append("spot_check_incomplete")
            elif dirty_recalc:
                recalc_verified = False
                contradictions.append(f"formula_recalc_not_clean:{red_tid}")
            else:
                recalc_verified = True
        elif t_sc_mm > 0:
            contradictions.append(f"spot_check_mismatch:{red_tid}:{t_sc_mm}")

        # Structural vs rendered inspection separation.
        rstat = t["rendered_inspect_status"]
        rdig = t["rendered_inspect_digest"]
        rdig_deg = rdig is not None and _is_degenerate_sha256(rdig)
        if rdig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_rendered_inspect_digest:{red_tid}")
        rdig_ok = rdig is not None and not rdig_deg
        if rstat == "passed":
            if rdig_ok:
                rendered_inspect_passed_count += 1
            else:
                rendered_inspect_missing_count += 1
                missing_gate_count += 1
                reasons.append("missing_rendered_inspect_digest")
        elif rstat == "issues_found":
            rendered_inspect_issues_count += 1
            contradictions.append(f"rendered_inspect_issues_found:{red_tid}")
        else:
            rendered_inspect_missing_count += 1
            missing_gate_count += 1
            reasons.append("rendered_inspect_not_run_or_unknown")

        if t["structural_valid"] is None:
            missing_gate_count += 1
            reasons.append("structural_valid_unknown")
        elif t["structural_valid"] is False:
            contradictions.append(f"structural_validation_failed:{red_tid}")

        # Validator repair tracking.
        rep_cnt = t["validator_repair_count"]
        validator_repair_total += rep_cnt
        repair_ok = True
        high_repair = rep_cnt > HIGH_VALIDATOR_REPAIR_THRESHOLD
        if rep_cnt > 0:
            caveats.append(f"validator_repairs_applied:{red_tid}:{rep_cnt}")
            if t["post_repair_revalidated"] is not True or rstat != "passed" or not rdig_ok:
                unverified_repair_count += 1
                repair_ok = False
                refusals.append("repair_unverified_refused")
                contradictions.append(f"unverified_validator_repair:{red_tid}:{rep_cnt}")
            elif high_repair:
                contradictions.append(f"high_validator_repair_count:{red_tid}:{rep_cnt}")

        # Tracked-change & comment preservation counts.
        tc_in, tc_pr, tc_dr = t["tracked_changes_in"], t["tracked_changes_preserved"], t["tracked_changes_dropped"]
        cm_in, cm_pr, cm_dr = t["comments_in"], t["comments_preserved"], t["comments_dropped"]
        ann_reconciled = True
        if None in (tc_in, tc_pr, tc_dr, cm_in, cm_pr, cm_dr):
            ann_reconciled = False
            annotation_unknown_transform_count += 1
            missing_gate_count += 1
            reasons.append("missing_annotation_counts")
        else:
            assert tc_in is not None and tc_pr is not None and tc_dr is not None
            assert cm_in is not None and cm_pr is not None and cm_dr is not None
            tracked_changes_in_total += tc_in
            tracked_changes_preserved_total += tc_pr
            tracked_changes_dropped_total += tc_dr
            comments_in_total += cm_in
            comments_preserved_total += cm_pr
            comments_dropped_total += cm_dr
            if tc_in != tc_pr + tc_dr or cm_in != cm_pr + cm_dr:
                ann_reconciled = False
                refusals.append("denominator_mismatch_refused")
                contradictions.append(
                    f"annotation_count_mismatch:{red_tid}:tc={tc_in}!={tc_pr}+{tc_dr},cm={cm_in}!={cm_pr}+{cm_dr}"
                )
            elif tc_dr > 0 or cm_dr > 0:
                contradictions.append(f"annotations_dropped:{red_tid}:tc={tc_dr},cm={cm_dr}")

        # Label trust & dropped-part fidelity label block.
        fav_t_lbl = t["declared_label"] is not None and _norm_key(t["declared_label"]) in FAVOURABLE_LABELS
        fav_r_lbl = eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS
        claims_faithful = (t["claimed_faithful"] is True) or fav_t_lbl or fav_r_lbl

        if t_drp > 0 and claims_faithful:
            refusals.append("dropped_part_fidelity_label_refused")
            contradictions.append(f"faithful_label_with_dropped_parts:{red_tid}:dropped={t_drp}")
        if ((tc_dr is not None and tc_dr > 0) or (cm_dr is not None and cm_dr > 0)) and claims_faithful:
            refusals.append("dropped_annotation_refused")
            contradictions.append(f"faithful_label_with_dropped_annotations:{red_tid}")

        faithful_verified = (
            part_denom_ok
            and t_all_parts_dig_ok
            and art_digs_ok
            and t_drp == 0
            and t_unk_unacc == 0
            and recalc_verified
            and (not dirty_recalc)
            and t_sc_mm == 0
            and t_sc_u == 0
            and t["structural_valid"] is True
            and rstat == "passed"
            and rdig_ok
            and repair_ok
            and (not high_repair)
            and ann_reconciled
            and (tc_dr == 0)
            and (cm_dr == 0)
            and not cross_run
            and tr_fresh
            and t["transform_seal"] is not None
        )
        if t["claimed_faithful"] is True and not faithful_verified:
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"claimed_faithful_contradicts_shape:{red_tid}")
        elif fav_t_lbl and not faithful_verified:
            contradictions.append(f"transform_label_contradicts_shape:{red_tid}")

        transform_audits.append(
            {
                "transform_id": red_tid,
                "artifact_id": red_aid,
                "artifact_format": t["artifact_format"],
                "preserved_part_count": t_pres,
                "changed_part_count": t_chg,
                "dropped_part_count": t_drp,
                "added_part_count": t_add,
                "unknown_part_unaccounted_count": t_unk_unacc,
                "part_denominator_reconciled": part_denom_ok,
                "has_formulas": t["has_formulas"],
                "recalc_claimed_clean": t["recalc_claimed_clean"],
                "spot_check_count": len(t_checks),
                "spot_check_matched_count": t_sc_m,
                "spot_check_mismatch_count": t_sc_mm,
                "spot_check_unknown_count": t_sc_u,
                "recalc_verified_by_spot_checks": recalc_verified,
                "structural_valid": t["structural_valid"],
                "validator_repair_count": rep_cnt,
                "post_repair_revalidated": t["post_repair_revalidated"],
                "rendered_inspect_status": rstat,
                "rendered_inspect_digest_present": rdig_ok,
                "tracked_changes_dropped": tc_dr,
                "comments_dropped": cm_dr,
                "annotations_reconciled": ann_reconciled,
                "faithful_verified": faithful_verified,
                "absence_claimable": False,
            }
        )

    # 4. Run-level denominator & completeness checks.
    unique_transform_count = len(transform_audits)
    if not transform_audits:
        missing_gate_count += 1
        reasons.append("missing_transforms")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_transforms_zero")
            contradictions.append("declared_total_transforms_zero")
        elif decl_total != unique_transform_count:
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and unique_transform_count < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_transforms_mismatch:{decl_total}!={unique_transform_count}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_transforms")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_transforms_denominator")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None

    has_structural_failure = any(ta["structural_valid"] is False for ta in transform_audits)
    has_dirty_recalc = any(ta["has_formulas"] and ta["recalc_claimed_clean"] is False for ta in transform_audits)
    has_high_repair = any(ta["validator_repair_count"] > HIGH_VALIDATOR_REPAIR_THRESHOLD for ta in transform_audits)
    has_partial_gap = (
        dropped_part_count > 0
        or tracked_changes_dropped_total > 0
        or comments_dropped_total > 0
        or rendered_inspect_issues_count > 0
        or spot_check_mismatch_count > 0
        or has_structural_failure
        or has_dirty_recalc
        or has_high_repair
    )

    if refusals_sorted:
        verdict = "blocked_fidelity_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        for ta in transform_audits:
            ta["faithful_verified"] = False
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not transform_audits
        or unknown_part_unaccounted_count > 0
        or spot_check_unknown_count > 0
        or recalc_without_spot_check_count > 0
        or rendered_inspect_missing_count > 0
        or annotation_unknown_transform_count > 0
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_gap:
        verdict = "partial_fidelity_gaps"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_fidelity_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    faithful_verified_count = sum(1 for ta in transform_audits if ta["faithful_verified"])

    if eff_lbl is not None:
        nl = _norm_key(eff_lbl)
        if nl in FAVOURABLE_LABELS and verdict != "complete_fidelity_verified":
            contradictions.append(f"favourable_label_{nl}_contradicts_{verdict}")

    denom = {
        "transform_record_count": len(norm_transforms),
        "unique_transform_count": unique_transform_count,
        "duplicate_transform_count": duplicate_transform_count,
        "declared_total_transforms": decl_total if decl_total is not None else 0,
        "faithful_verified_transform_count": faithful_verified_count,
        "part_record_count": len(norm_parts),
        "unique_part_count": len(part_audits),
        "duplicate_part_count": duplicate_part_count,
        "preserved_part_count": preserved_part_count,
        "changed_part_count": changed_part_count,
        "dropped_part_count": dropped_part_count,
        "added_part_count": added_part_count,
        "unknown_part_preserved_count": unknown_part_preserved_count,
        "unknown_part_dropped_count": unknown_part_dropped_count,
        "unknown_part_unaccounted_count": unknown_part_unaccounted_count,
        "spot_check_record_count": len(norm_checks),
        "unique_spot_check_count": len(spot_check_audits),
        "duplicate_spot_check_count": duplicate_spot_check_count,
        "spot_check_matched_count": spot_check_matched_count,
        "spot_check_mismatch_count": spot_check_mismatch_count,
        "spot_check_unknown_count": spot_check_unknown_count,
        "recalc_without_spot_check_count": recalc_without_spot_check_count,
        "rendered_inspect_passed_count": rendered_inspect_passed_count,
        "rendered_inspect_issues_count": rendered_inspect_issues_count,
        "rendered_inspect_missing_count": rendered_inspect_missing_count,
        "validator_repair_total": validator_repair_total,
        "unverified_repair_count": unverified_repair_count,
        "tracked_changes_in_total": tracked_changes_in_total,
        "tracked_changes_preserved_total": tracked_changes_preserved_total,
        "tracked_changes_dropped_total": tracked_changes_dropped_total,
        "comments_in_total": comments_in_total,
        "comments_preserved_total": comments_preserved_total,
        "comments_dropped_total": comments_dropped_total,
        "annotation_unknown_transform_count": annotation_unknown_transform_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="doc_roundtrip_fidelity",
        candidate_verdict=verdict,
        records={"transforms": transforms, "parts": parts, "spot_checks": spot_checks},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        allowed_enum_values={"part_kind": KNOWN_PART_KINDS | {"unknown"}},
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "transform_audits": transform_audits,
        "part_audits": part_audits,
        "spot_check_audits": spot_check_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_transforms": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(FIDELITY_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_converter_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise DocRoundtripFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise DocRoundtripFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise DocRoundtripFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DocRoundtripFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_converter_executed"):
        if report[must_false] is not False:
            raise DocRoundtripFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise DocRoundtripFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise DocRoundtripFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise DocRoundtripFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise DocRoundtripFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise DocRoundtripFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise DocRoundtripFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise DocRoundtripFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise DocRoundtripFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise DocRoundtripFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise DocRoundtripFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise DocRoundtripFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise DocRoundtripFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise DocRoundtripFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DocRoundtripFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise DocRoundtripFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    ta_list = report["transform_audits"]
    pa_list = report["part_audits"]
    sa_list = report["spot_check_audits"]
    if not all(isinstance(x, list) for x in (ta_list, pa_list, sa_list)):
        raise DocRoundtripFailure("type_error", "audit collections must be lists")

    t_fv = t_rep = t_tc_dr = t_cm_dr = t_ri_pass = t_ri_iss = t_ri_miss = 0
    for ta in ta_list:
        if not isinstance(ta, Mapping) or set(ta.keys()) != REQUIRED_TRANSFORM_AUDIT_KEYS:
            raise DocRoundtripFailure("missing_report_fields", "transform_audit missing/unknown keys")
        if ta["absence_claimable"] is not False:
            raise DocRoundtripFailure("invariant_violation", "transform_audit.absence_claimable must be false")
        if ta["faithful_verified"] is True:
            t_fv += 1
        t_rep += ta["validator_repair_count"]
        if ta["tracked_changes_dropped"] is not None:
            t_tc_dr += ta["tracked_changes_dropped"]
        if ta["comments_dropped"] is not None:
            t_cm_dr += ta["comments_dropped"]
        if ta["rendered_inspect_status"] == "passed":
            if ta["rendered_inspect_digest_present"] is True:
                t_ri_pass += 1
            else:
                t_ri_miss += 1
        elif ta["rendered_inspect_status"] == "issues_found":
            t_ri_iss += 1
        else:
            t_ri_miss += 1

    p_pres = p_chg = p_drp = p_add = p_up = p_ud = p_uu = 0
    for pa in pa_list:
        if not isinstance(pa, Mapping) or set(pa.keys()) != REQUIRED_PART_AUDIT_KEYS:
            raise DocRoundtripFailure("missing_report_fields", "part_audit missing/unknown keys")
        if pa["absence_claimable"] is not False:
            raise DocRoundtripFailure("invariant_violation", "part_audit.absence_claimable must be false")
        disp = pa["disposition"]
        pk = pa["part_kind"]
        if disp == "preserved":
            p_pres += 1
            if pk == "unknown":
                p_up += 1
        elif disp == "changed":
            p_chg += 1
            if pk == "unknown":
                p_uu += 1
        elif disp == "dropped":
            p_drp += 1
            if pk == "unknown":
                p_ud += 1
        elif disp == "added":
            p_add += 1
            if pk == "unknown":
                p_uu += 1
        elif disp == "unknown":
            p_uu += 1
        else:
            raise DocRoundtripFailure("invalid_disposition", f"Invalid disposition in audit: {disp!r}")

    s_mat = s_mis = s_unk = 0
    for sa in sa_list:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_SPOT_CHECK_AUDIT_KEYS:
            raise DocRoundtripFailure("missing_report_fields", "spot_check_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise DocRoundtripFailure("invariant_violation", "spot_check_audit.absence_claimable must be false")
        cs = sa["check_state"]
        if cs == "matched":
            s_mat += 1
        elif cs == "mismatch":
            s_mis += 1
        elif cs == "unknown":
            s_unk += 1
        else:
            raise DocRoundtripFailure("invalid_state", f"Invalid check_state: {cs!r}")

    if len(ta_list) != denom["unique_transform_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "transform_audits disagrees with unique_transform_count")
    if denom["unique_transform_count"] + denom["duplicate_transform_count"] != denom["transform_record_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "transform_record_count mismatch")
    if len(pa_list) != denom["unique_part_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "part_audits disagrees with unique_part_count")
    if denom["unique_part_count"] + denom["duplicate_part_count"] != denom["part_record_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "part_record_count mismatch")
    if len(sa_list) != denom["unique_spot_check_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "spot_check_audits disagrees with unique_spot_check_count")
    if denom["unique_spot_check_count"] + denom["duplicate_spot_check_count"] != denom["spot_check_record_count"]:
        raise DocRoundtripFailure("rederivation_mismatch", "spot_check_record_count mismatch")

    if (t_fv, t_rep, t_tc_dr, t_cm_dr, t_ri_pass, t_ri_iss, t_ri_miss) != (
        denom["faithful_verified_transform_count"],
        denom["validator_repair_total"],
        denom["tracked_changes_dropped_total"],
        denom["comments_dropped_total"],
        denom["rendered_inspect_passed_count"],
        denom["rendered_inspect_issues_count"],
        denom["rendered_inspect_missing_count"],
    ):
        raise DocRoundtripFailure("rederivation_mismatch", "transform summary counts disagree with transform_audits")
    if (p_pres, p_chg, p_drp, p_add, p_up, p_ud, p_uu) != (
        denom["preserved_part_count"],
        denom["changed_part_count"],
        denom["dropped_part_count"],
        denom["added_part_count"],
        denom["unknown_part_preserved_count"],
        denom["unknown_part_dropped_count"],
        denom["unknown_part_unaccounted_count"],
    ):
        raise DocRoundtripFailure("rederivation_mismatch", "part summary counts disagree with part_audits")
    if (s_mat, s_mis, s_unk) != (
        denom["spot_check_matched_count"],
        denom["spot_check_mismatch_count"],
        denom["spot_check_unknown_count"],
    ):
        raise DocRoundtripFailure("rederivation_mismatch", "spot_check summary counts disagree with spot_check_audits")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise DocRoundtripFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise DocRoundtripFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "complete_fidelity_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_transforms"] is None
            or report["declared_total_transforms"] <= 0
            or report["declared_total_transforms"] != denom["unique_transform_count"]
            or denom["faithful_verified_transform_count"] != denom["unique_transform_count"]
            or denom["dropped_part_count"] > 0
            or denom["unknown_part_unaccounted_count"] > 0
            or denom["spot_check_mismatch_count"] > 0
            or denom["spot_check_unknown_count"] > 0
            or denom["recalc_without_spot_check_count"] > 0
            or denom["rendered_inspect_issues_count"] > 0
            or denom["rendered_inspect_missing_count"] > 0
            or denom["unverified_repair_count"] > 0
            or denom["tracked_changes_dropped_total"] > 0
            or denom["comments_dropped_total"] > 0
            or denom["annotation_unknown_transform_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or any(ta["has_formulas"] and ta["recalc_claimed_clean"] is False for ta in ta_list)
            or any(ta["validator_repair_count"] > HIGH_VALIDATOR_REPAIR_THRESHOLD for ta in ta_list)
            or not ta_list
        ):
            raise DocRoundtripFailure("rederivation_mismatch", "complete_fidelity_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise DocRoundtripFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_fidelity_gaps":
            if (
                denom["dropped_part_count"]
                + denom["tracked_changes_dropped_total"]
                + denom["comments_dropped_total"]
                + denom["rendered_inspect_issues_count"]
                + denom["spot_check_mismatch_count"]
                + sum(1 for ta in ta_list if ta["structural_valid"] is False)
                + sum(1 for ta in ta_list if ta["has_formulas"] and ta["recalc_claimed_clean"] is False)
                + sum(1 for ta in ta_list if ta["validator_repair_count"] > HIGH_VALIDATOR_REPAIR_THRESHOLD)
                <= 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["missing_gate_count"] > 0
                or denom["unknown_part_unaccounted_count"] > 0
                or denom["spot_check_unknown_count"] > 0
                or denom["recalc_without_spot_check_count"] > 0
                or denom["rendered_inspect_missing_count"] > 0
                or denom["annotation_unknown_transform_count"] > 0
            ):
                raise DocRoundtripFailure("rederivation_mismatch", "partial_fidelity_gaps invariants violated")
        if verdict == "blocked_fidelity_violation":
            if denom["faithful_verified_transform_count"] != 0 or any(ta["faithful_verified"] is True for ta in ta_list):
                raise DocRoundtripFailure(
                    "rederivation_mismatch", "blocked_fidelity_violation cannot retain faithful_verified transforms"
                )


def verify_doc_roundtrip_fidelity(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    transforms: Sequence[Mapping[str, Any]] | None = None,
    parts: Sequence[Mapping[str, Any]] | None = None,
    spot_checks: Sequence[Mapping[str, Any]] | None = None,
    declared_total_transforms: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if transforms is None and parts is None and spot_checks is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise DocRoundtripFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }
    expected = evaluate_doc_roundtrip_fidelity(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        transforms=transforms,
        parts=parts,
        spot_checks=spot_checks,
        declared_total_transforms=(
            declared_total_transforms if declared_total_transforms is not None else report["declared_total_transforms"]
        ),
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise DocRoundtripFailure(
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
            raise DocRoundtripFailure("type_error", "verify_source must be a mapping")
        v = verify_doc_roundtrip_fidelity(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_doc_roundtrip_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"doc_roundtrip:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "drf_run_id", str(report["run_id"]))
    _add(subj, "drf_surface", str(report["surface"]))
    _add(subj, "drf_verdict", str(report["verdict"]))
    _add(subj, "drf_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "drf_partial", str(bool(report["partial"])).lower())
    _add(subj, "drf_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "drf_live_converter_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"drf_{k}", str(d[k]))
    for ta in report["transform_audits"]:
        tsj = f"{subj}:transform:{ta['transform_id']}"
        _add(tsj, "drf_artifact_format", str(ta["artifact_format"]))
        _add(tsj, "drf_dropped_part_count", str(ta["dropped_part_count"]))
        _add(tsj, "drf_rendered_inspect_status", str(ta["rendered_inspect_status"]))
        _add(tsj, "drf_recalc_verified_by_spot_checks", str(bool(ta["recalc_verified_by_spot_checks"])).lower())
        _add(tsj, "drf_validator_repair_count", str(ta["validator_repair_count"]))
        _add(tsj, "drf_faithful_verified", str(bool(ta["faithful_verified"])).lower())
        _add(tsj, "drf_transform_absence_claimable", "false")
    for pa in report["part_audits"]:
        psj = f"{subj}:part:{pa['part_id']}"
        _add(psj, "drf_part_kind", str(pa["part_kind"]))
        _add(psj, "drf_disposition", str(pa["disposition"]))
        _add(psj, "drf_digest_shape_valid", str(bool(pa["digest_shape_valid"])).lower())
        _add(psj, "drf_part_absence_claimable", "false")
    for sa in report["spot_check_audits"]:
        ssj = f"{subj}:spot_check:{sa['spot_check_id']}"
        _add(ssj, "drf_check_state", str(sa["check_state"]))
        _add(ssj, "drf_spot_check_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "drf_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "drf_contradiction", str(c))
    _add(subj, "drf_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "drf_export_verification", export_verification)
    _add(subj, "drf_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _base_projection(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "promotion_eligible": report["promotion_eligible"],
        "is_stale": report["is_stale"],
        "transform_audits": list(report["transform_audits"]),
        "part_audits": list(report["part_audits"]),
        "spot_check_audits": list(report["spot_check_audits"]),
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_converter_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["promotion_gate_passed"] = report["verdict"] == "complete_fidelity_verified" and report["promotion_eligible"]
    proj["has_fidelity_block"] = report["verdict"] == "blocked_fidelity_violation"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_faithful"] = report["verdict"] == "complete_fidelity_verified" and not report["claim_blocked"]
    proj["must_disclose_repairs_or_gaps"] = (
        report["denominator"]["validator_repair_total"] > 0
        or report["denominator"]["dropped_part_count"] > 0
        or report["denominator"]["tracked_changes_dropped_total"] > 0
        or report["denominator"]["comments_dropped_total"] > 0
        or report["denominator"]["spot_check_mismatch_count"] > 0
        or report["denominator"]["rendered_inspect_issues_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["dropped_part_count"] = report["denominator"]["dropped_part_count"]
    proj["recalc_without_spot_check_count"] = report["denominator"]["recalc_without_spot_check_count"]
    proj["spot_check_mismatch_count"] = report["denominator"]["spot_check_mismatch_count"]
    proj["rendered_inspect_missing_count"] = report["denominator"]["rendered_inspect_missing_count"]
    proj["unverified_repair_count"] = report["denominator"]["unverified_repair_count"]
    proj["tracked_changes_dropped_total"] = report["denominator"]["tracked_changes_dropped_total"]
    proj["comments_dropped_total"] = report["denominator"]["comments_dropped_total"]
    return proj
