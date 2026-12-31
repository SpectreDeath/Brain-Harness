"""Pure-stdlib finding accuracy ledger & contradicting-evidence verifier (Trend3 #4).

Concept mined from PacketTriage (devzeroo/PacketTriage, AGPL-3.0, beta) —
invoke-pattern only, no code or text copied, product not adopted: each finding
carries certainty, supporting AND contradicting evidence, packet spans that
prove it, a re-check filter/handle, and per-signature false-alarm/miss rates,
framed as a lead rather than forensic proof. Offline records/fixtures only —
live packet capture / network / shell / process surfaces are parked pending a
bounds decision and explicitly de-scoped.

Key invariants (an accurate finding is a denominator claim):
- **Signature denominator**: run / not_run / unknown enumerated and reconciled
  both directions against per-signature records. Absent signature result is
  never clean. Empty capture = unknown, never no-findings. Subset of signatures
  presented as whole-capture/fleet verdict blocked (scope synonyms incl.
  concatenated forms). Zero signatures under any scope label = unknown, never
  vacuously-clean-complete.
- **Finding denominator**: findings verified / contradiction_capped /
  unadjudicated / false_alarm / unknown enumerated from per-finding records.
  Every finding binds supporting evidence ids (ghost/alias evidence = unknown
  named) plus a contradicting-evidence searched denominator (what was searched,
  over what scope). Contradiction present caps certainty by shape (never
  label-only); absent/zero-scope contradiction search = unknown cell, never
  contradiction-free-by-absence.
- **Adjudication denominator**: per-finding outcomes (true_positive /
  false_positive / known_miss / unadjudicated / unknown) reconciled from
  per-adjudication records, never supplied counts. Contradictory adjudications
  for the same finding/probe identity = unknown/blocked symmetrically, never
  cherry-picked. Adjudication dropped to shrink denominator blocked.
- **Accuracy ledger**: per-signature false-alarm and miss rates computed with
  exact rational/integer arithmetic over adjudicated findings + known-miss
  probes reconciled. Zero/absent denominator = unknown rate, never 0%. Rate
  re-derived from adjudication records, never supplied rate trusted. Small/weak
  sample floors cannot manufacture high certainty — gated on an integer-only
  conservative 95% Wilson lower bound with declared floor. No adjudicated
  history = unknown accuracy, never accurate-by-absence.
- **Re-check handle**: filter/query/span handle re-derived from the finding's
  bound supporting evidence records. Garbage/placeholder/encoded/ghost/
  label-only handles block verified findings.
- **Policy floors & strict types**: unknown keys block at every level; null
  policy = bounded defaults; weakest caller policy cannot manufacture a
  favourable verdict; no floats, bool-as-int, NaN/Infinity, or huge integers.
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 seals (declared
  tamper-evident only, NOT keyed signatures). Every export and projection
  surface routes through ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` (and ``forensic_proof_claimable``
  is strictly ``False``) on every verdict, record, projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import unquote

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import _check_declared_label_strict
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .verdict_shape_guard import (
    DenominatorSpec,
    VerdictShapeViolation,
    check_verdict_shape,
)

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.fal_policy/1"
INVENTORY_SCHEMA = "compose_core.fal_inventory/1"
CAPTURE_SCHEMA = "compose_core.fal_capture/1"
SIGNATURE_SCHEMA = "compose_core.fal_signature/1"
EVIDENCE_SCHEMA = "compose_core.fal_evidence/1"
FINDING_SCHEMA = "compose_core.fal_finding/1"
ADJUDICATION_SCHEMA = "compose_core.fal_adjudication/1"
ACCURACY_SCHEMA = "compose_core.fal_accuracy/1"
REPORT_SCHEMA = "compose_core.fal_report/1"
KG_SCHEMA = "compose_core.fal_kg_triples/1"

POLICY_SEAL_PREFIX = "falpl:"
INVENTORY_SEAL_PREFIX = "falinv:"
CAPTURE_SEAL_PREFIX = "falcap:"
SIGNATURE_SEAL_PREFIX = "falsig:"
EVIDENCE_SEAL_PREFIX = "falev:"
FINDING_SEAL_PREFIX = "falfnd:"
ADJUDICATION_SEAL_PREFIX = "faladj:"
ACCURACY_SEAL_PREFIX = "falacc:"
REPORT_SEAL_PREFIX = "falrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_packet_capture",
    "live_network_probe",
    "live_shell_runner",
    "live_process_inspector",
)

VERDICT_COMPLETE = "complete_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
        VERDICT_BLOCKED,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_COMPLETE})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_COMPLETE: frozenset({"reconciled"}),
}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "filtered_view",
        "partial_view",
        "whole_capture",
        "whole_fleet",
        "all_signatures",
        "all_findings",
        "all_surfaces",
    }
)
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "bounded": "bounded_scope",
    "bounded_case": "bounded_case",
    "bounded_scope": "bounded_scope",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "filtered": "filtered_view",
    "filtered_view": "filtered_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "subset": "scoped_view",
    "signature_subset": "scoped_view",
    "finding_subset": "scoped_view",
    "whole_capture": "whole_capture",
    "full_capture": "whole_capture",
    "entire_capture": "whole_capture",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "all_signatures": "all_signatures",
    "whole_signatures": "all_signatures",
    "entire_signatures": "all_signatures",
    "full_signatures": "all_signatures",
    "all_findings": "all_findings",
    "whole_findings": "all_findings",
    "entire_findings": "all_findings",
    "full_findings": "all_findings",
    "all_surfaces": "all_surfaces",
    "whole_surfaces": "all_surfaces",
    "entire_surfaces": "all_surfaces",
}
_WHOLE_SCOPES: frozenset[str] = frozenset(
    {"whole_capture", "whole_fleet", "all_signatures", "all_findings", "all_surfaces"}
)

SIGNATURE_KINDS: frozenset[str] = frozenset(
    {
        "protocol_anomaly",
        "credential_exposure",
        "beaconing",
        "exfiltration",
        "lateral_movement",
        "dns_anomaly",
        "tls_anomaly",
        "policy_rule",
        "unknown",
    }
)
_SIGNATURE_KIND_ALIASES: dict[str, str] = {
    "protocol_anomaly": "protocol_anomaly",
    "proto_anomaly": "protocol_anomaly",
    "credential_exposure": "credential_exposure",
    "cred_exposure": "credential_exposure",
    "beaconing": "beaconing",
    "beacon": "beaconing",
    "exfiltration": "exfiltration",
    "exfil": "exfiltration",
    "lateral_movement": "lateral_movement",
    "lateral": "lateral_movement",
    "dns_anomaly": "dns_anomaly",
    "dns": "dns_anomaly",
    "tls_anomaly": "tls_anomaly",
    "tls": "tls_anomaly",
    "policy_rule": "policy_rule",
    "policy": "policy_rule",
    "unknown": "unknown",
}

SIGNATURE_RUN_STATES: frozenset[str] = frozenset({"run", "not_run", "unknown"})
_SIGNATURE_RUN_STATE_ALIASES: dict[str, str] = {
    "run": "run",
    "ran": "run",
    "executed": "run",
    "completed": "run",
    "not_run": "not_run",
    "skipped": "not_run",
    "pending": "not_run",
    "omitted": "not_run",
    "unknown": "unknown",
    "timeout": "unknown",
    "inconclusive": "unknown",
}

EVIDENCE_KINDS: frozenset[str] = frozenset(
    {
        "packet_span",
        "flow_record",
        "dns_record",
        "tls_handshake",
        "payload_digest",
        "header_record",
        "timing_record",
        "counter_evidence",
        "unknown",
    }
)
_EVIDENCE_KIND_ALIASES: dict[str, str] = {
    "packet_span": "packet_span",
    "packet": "packet_span",
    "pkt_span": "packet_span",
    "flow_record": "flow_record",
    "flow": "flow_record",
    "dns_record": "dns_record",
    "dns": "dns_record",
    "tls_handshake": "tls_handshake",
    "tls": "tls_handshake",
    "payload_digest": "payload_digest",
    "payload": "payload_digest",
    "header_record": "header_record",
    "header": "header_record",
    "timing_record": "timing_record",
    "timing": "timing_record",
    "counter_evidence": "counter_evidence",
    "counter": "counter_evidence",
    "contradicting": "counter_evidence",
    "unknown": "unknown",
}

FINDING_CERTAINTIES: frozenset[str] = frozenset({"lead", "low", "medium", "high", "unknown"})
_FINDING_CERTAINTY_ALIASES: dict[str, str] = {
    "lead": "lead",
    "low": "low",
    "weak": "low",
    "medium": "medium",
    "moderate": "medium",
    "high": "high",
    "strong": "high",
    "unknown": "unknown",
}
_FORBIDDEN_CERTAINTY_CLAIMS: frozenset[str] = frozenset(
    {"forensic_proof", "forensic", "certain", "definitive", "absolute", "proven", "guaranteed", "100pct"}
)
_CERTAINTY_RANK: dict[str, int] = {"unknown": 0, "lead": 1, "low": 2, "medium": 3, "high": 4}

ADJUDICATION_OUTCOMES: frozenset[str] = frozenset(
    {"true_positive", "false_positive", "known_miss", "unadjudicated", "unknown"}
)
_ADJUDICATION_OUTCOME_ALIASES: dict[str, str] = {
    "true_positive": "true_positive",
    "true": "true_positive",
    "tp": "true_positive",
    "confirmed": "true_positive",
    "valid_finding": "true_positive",
    "false_positive": "false_positive",
    "false": "false_positive",
    "fp": "false_positive",
    "false_alarm": "false_positive",
    "spurious": "false_positive",
    "known_miss": "known_miss",
    "miss": "known_miss",
    "fn": "known_miss",
    "false_negative": "known_miss",
    "unadjudicated": "unadjudicated",
    "pending": "unadjudicated",
    "open": "unadjudicated",
    "unknown": "unknown",
    "inconclusive": "unknown",
}

ACCURACY_CLAIMS: frozenset[str] = frozenset({"accurate", "degraded", "weak_history", "unknown"})
_ACCURACY_CLAIM_ALIASES: dict[str, str] = {
    "accurate": "accurate",
    "reliable": "accurate",
    "verified_accurate": "accurate",
    "degraded": "degraded",
    "inaccurate": "degraded",
    "unreliable": "degraded",
    "weak_history": "weak_history",
    "insufficient_history": "weak_history",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)"
    r"(?:capture|captures|pcap|finding|findings|signature|signatures|sig|sigs|fleet|surface|surfaces|scope|universe|dataset|tenant|org|workspace|inv|inventory|ledger|suite)?"
    r"(?:view|scope|set|list|inv|inventory|verdict|accuracy)?$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_VER_PREFIX_RE = re.compile(r"^(?:version|ver|rev|v|r)[=:\-\s]*", re.IGNORECASE)
_SPAN_RE = re.compile(r"^(\d+)\s*(?:-|\.\.)\s*(\d+)$")
_HANDLE_SPAN_RE = re.compile(r"^span:([a-z0-9_\-.]+)@(\d+)\s*(?:-|\.\.)\s*(\d+)$", re.IGNORECASE)
_HANDLE_FILTER_RE = re.compile(r"^filter:evidence_id=([a-z0-9_\-.]+)$", re.IGNORECASE)
_HANDLE_QUERY_RE = re.compile(
    r"^query:evidence_id=([a-z0-9_\-.]+);span=(\d+)\s*(?:-|\.\.)\s*(\d+)$", re.IGNORECASE
)
_HANDLE_PKT_RE = re.compile(r"^pkt:(\d+)\s*(?:-|\.\.)\s*(\d+)$", re.IGNORECASE)

_RATE_PCT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*%$")
_RATE_BPS_RE = re.compile(r"^(\d+)\s*(?:bps|bp)$", re.IGNORECASE)
_RATE_FRAC_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
_RATE_DEC_RE = re.compile(r"^(\d+(?:\.\d+)?)$")

_PLACEHOLDER_TOKENS: frozenset[str] = frozenset(
    {"", "none", "null", "n/a", "na", "todo", "tbd", "skip", "skipped", "any", "*", "unknown", "placeholder", "banana", "declared_done", "done"}
)

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18
_MIN_ADJUDICATION_FLOOR_HARD = 1
_MIN_CONFIDENCE_LB_BPS_HARD = 5000
_MAX_FALSE_ALARM_BPS_HARD = 2000
_MAX_MISS_BPS_HARD = 2000

_FAL_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "finding",
        "findings",
        "accuracy",
        "accurate",
        "ledger",
        "signature",
        "signatures",
        "evidence",
        "supporting",
        "contradicting",
        "adjudication",
        "adjudicated",
        "recheck",
        "handle",
        "capture",
        "lead",
        "verified",
        "reconciled",
        "complete",
        "complete_verified",
        "honest",
        "bound",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "partial",
        "surface",
        "scope",
        "scoped",
        "bounded",
        "whole",
        "offline",
        "fixture",
        "recorded",
        "isolated",
        "true_positive",
        "false_positive",
        "confirmed",
    }
)
_FAL_FAVOURABLE_TOKENS: frozenset[str] = frozenset(
    {
        "accurate",
        "verified",
        "reconciled",
        "complete",
        "complete_verified",
        "honest",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "confirmed",
        "reliable",
        "forensic",
        "certain",
        "definitive",
        "safe",
    }
)
_FAL_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:accurate|verified|reconciled|complete_verified|complete|honest|clean|valid|ok|pass|passed|confirmed|bound|lead)(?:_(?:accurate|verified|reconciled|complete|honest|clean|valid|ok|pass|passed|confirmed|bound|lead|finding|findings|signature|signatures|evidence|adjudication|accuracy|ledger|capture|surface|scope|bounded|offline|fixture))*$"
)
_FAL_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "maybe",
        "likely",
        "unlikely",
        "probably",
        "possibly",
        "roughly",
        "mostly",
        "partially",
        "almost",
        "nearly",
        "near",
        "effectively",
        "essentially",
        "apparently",
        "seemingly",
        "allegedly",
        "todo",
        "tbd",
        "skip",
        "skipped",
        "pending",
        "assumed",
        "declared",
        "done",
        "unverified",
        "approx",
        "approximately",
        "inaccurate",
        "unreliable",
        "contradicted",
    }
)

_FULL_CS_SCOPE_LABELS: frozenset[str] = frozenset(
    {
        "full_capture_window",
        "full_capture",
        "entire_capture",
        "entire_capture_window",
        "whole_capture",
        "whole_capture_window",
        "full_window",
        "all_packets",
        "complete_capture",
        "complete_capture_window",
    }
)
_PARTIAL_CS_SCOPE_LABELS: frozenset[str] = frozenset(
    {
        "partial_window",
        "partial_capture",
        "partial_capture_window",
        "subset_window",
        "sampled_window",
        "sample_window",
        "limited_window",
        "window_subset",
        "bounded_window",
        "sub_window",
    }
)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 4096,
    "min_adjudication_floor": 5,
    "min_confidence_lower_bound_bps": 5000,
    "max_false_alarm_bps": 2000,
    "max_miss_bps": 2000,
    "require_contradiction_search": True,
    "require_recheck_handle": True,
    "require_adjudication_reconciled": True,
    "require_accuracy_history": True,
    "allow_empty_capture_clean": False,
    "allow_contradiction_ignored": False,
    "allow_supplied_rate_override": False,
    "allow_unadjudicated_as_clean": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_contradiction_search",
    "require_recheck_handle",
    "require_adjudication_reconciled",
    "require_accuracy_history",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_empty_capture_clean",
    "allow_contradiction_ignored",
    "allow_supplied_rate_override",
    "allow_unadjudicated_as_clean",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_signature_ids",
        "declared_signature_count",
        "declared_evidence_ids",
        "declared_evidence_count",
        "declared_finding_ids",
        "declared_finding_count",
        "declared_adjudication_ids",
        "declared_adjudication_count",
        "declared_accuracy_ids",
        "declared_accuracy_count",
        "claimed_findings_count",
        "claimed_adjudicated_count",
        "claimed_false_alarm_count",
        "claimed_miss_count",
        "claimed_accuracy_complete",
        "inventory_seal",
    }
)
ALLOWED_CAPTURE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "capture_id",
        "packet_count",
        "capture_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "capture_seal",
    }
)
ALLOWED_SIGNATURE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "signature_id",
        "signature_kind",
        "signature_version",
        "signature_digest",
        "run_state",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "signature_seal",
    }
)
ALLOWED_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "evidence_id",
        "evidence_kind",
        "capture_id",
        "packet_span",
        "evidence_digest",
        "is_contradicting",
        "finding_id",
        "summary",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "evidence_seal",
    }
)
ALLOWED_FINDING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "finding_id",
        "signature_id",
        "signature_version",
        "signature_digest",
        "capture_id",
        "supporting_evidence_ids",
        "contradicting_evidence_ids",
        "contradiction_search_performed",
        "contradiction_search_sources",
        "contradiction_search_scope_packets",
        "contradiction_search_scope_label",
        "claimed_contradiction_free",
        "claimed_certainty",
        "claimed_forensic_proof",
        "recheck_handle",
        "summary",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "finding_seal",
    }
)
ALLOWED_ADJUDICATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "adjudication_id",
        "finding_id",
        "signature_id",
        "signature_version",
        "signature_digest",
        "outcome",
        "claimed_outcome",
        "is_known_miss_probe",
        "probe_id",
        "notes",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "adjudication_seal",
    }
)
ALLOWED_ACCURACY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "accuracy_id",
        "signature_id",
        "signature_version",
        "signature_digest",
        "claimed_false_alarm_count",
        "claimed_miss_count",
        "claimed_adjudicated_count",
        "claimed_false_alarm_rate",
        "claimed_miss_rate",
        "claimed_accuracy_state",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "accuracy_seal",
    }
)
ALLOWED_REFERENCE_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "signature_ids",
        "evidence_ids",
        "finding_ids",
        "adjudication_ids",
        "accuracy_ids",
        "unadjudicated_finding_ids",
        "false_alarm_ids",
        "miss_ids",
        "contradicting_evidence_ids",
    }
)


class FindingAccuracyLedgerFailure(ValueError):
    """Typed failure raised on invalid inputs, policy violations, seals, or verdict mismatches."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonicalization, hashing, and unkeyed tamper-evident seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return f"{prefix}{_sha256_hex(_canonical_json(payload))}"


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise FindingAccuracyLedgerFailure("type_error", "digest label must be str")
    return f"sha256:{_sha256_hex(label)}"


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_capture_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CAPTURE_SEAL_PREFIX, obj, "capture_seal")


def compute_signature_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(SIGNATURE_SEAL_PREFIX, obj, "signature_seal")


def compute_evidence_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(EVIDENCE_SEAL_PREFIX, obj, "evidence_seal")


def compute_finding_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(FINDING_SEAL_PREFIX, obj, "finding_seal")


def compute_adjudication_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(ADJUDICATION_SEAL_PREFIX, obj, "adjudication_seal")


def compute_accuracy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(ACCURACY_SEAL_PREFIX, obj, "accuracy_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    got = obj.get(seal_key)
    if got is None:
        raise FindingAccuracyLedgerFailure("missing_seal", f"{loc}.{seal_key} is required")
    if type(got) is not str or not got:
        raise FindingAccuracyLedgerFailure("invalid_seal", f"{loc}.{seal_key} must be non-empty str")
    exp = fn(obj)
    if got != exp:
        raise FindingAccuracyLedgerFailure("seal_mismatch", f"{loc}.{seal_key} does not match canonical payload")
    return got


# ---------------------------------------------------------------------------
# Strict validation, rational rate math & integer Wilson lower bound
# ---------------------------------------------------------------------------


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise FindingAccuracyLedgerFailure("invalid_number", f"{path} contains NaN/Infinity")
        raise FindingAccuracyLedgerFailure("type_error", f"{path} must not be float")
    if isinstance(obj, int):
        if abs(obj) > _MAX_SAFE_INT:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{path} integer exceeds safe bound")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise FindingAccuracyLedgerFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
        return
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise FindingAccuracyLedgerFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int:
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise FindingAccuracyLedgerFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC timestamp")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise FindingAccuracyLedgerFailure("invalid_timestamp", f"{field} invalid timestamp") from exc
    if dt.tzinfo is None:
        raise FindingAccuracyLedgerFailure("invalid_timestamp", f"{field} missing UTC tzinfo")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise FindingAccuracyLedgerFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    s_low = s.lower()
    if s_low.startswith("sha-256:"):
        rest = s_low[len("sha-256:") :]
        if _HEX64_RE.match(rest):
            return f"sha256:{rest}"
    if s_low.startswith("0x") and _HEX64_RE.match(s_low[2:]):
        return f"sha256:{s_low[2:]}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s_low.startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise FindingAccuracyLedgerFailure("invalid_digest", f"{field} invalid b64 digest") from exc
        if len(decoded) != 32:
            raise FindingAccuracyLedgerFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise FindingAccuracyLedgerFailure("invalid_digest", f"{field} must be sha256:<64hex> or equivalent")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


def _canon_version(raw: str, field: str) -> str:
    s = _require_strict_str(raw, field)
    s = _VER_PREFIX_RE.sub("", s).strip().lower()
    s = re.sub(r"\s+", "", s)
    if not s:
        raise FindingAccuracyLedgerFailure("empty_field", f"{field} version empty after normalization")
    return s


def _parse_span(raw: Any, field: str) -> tuple[int, int] | None:
    if raw is None:
        return None
    s = _require_strict_str(raw, field).strip()
    m = _SPAN_RE.match(s)
    if not m:
        raise FindingAccuracyLedgerFailure("invalid_span", f"{field} must be '<lo>-<hi>' or '<lo>..<hi>'")
    lo, hi = int(m.group(1)), int(m.group(2))
    if lo < 0 or hi < lo or hi > _MAX_SAFE_INT:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} span out of bounds")
    return lo, hi


def _parse_rate_to_fraction(val: Any, field: str) -> Fraction | None:
    """Parse supplied rate spelling (int bps or str %, bps, decimal, fraction) into exact Fraction [0, 1]."""
    if val is None:
        return None
    if type(val) is bool:
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must not be bool")
    if type(val) is int:
        if val < 0 or val > 10000:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} bps must be in [0, 10000]")
        return Fraction(val, 10000)
    s = _require_strict_str(val, field).strip()
    if not s:
        raise FindingAccuracyLedgerFailure("empty_field", f"{field} rate string must be non-empty")
    m = _RATE_PCT_RE.match(s)
    if m:
        f = Fraction(m.group(1)) / 100
        if f < 0 or f > 1:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} percentage outside [0, 100]")
        return f
    m = _RATE_BPS_RE.match(s)
    if m:
        bps = int(m.group(1))
        if bps < 0 or bps > 10000:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} bps outside [0, 10000]")
        return Fraction(bps, 10000)
    m = _RATE_FRAC_RE.match(s)
    if m:
        num, den = int(m.group(1)), int(m.group(2))
        if den <= 0 or num < 0 or num > den:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} fraction invalid or outside [0, 1]")
        return Fraction(num, den)
    m = _RATE_DEC_RE.match(s)
    if m:
        f = Fraction(m.group(1))
        if f < 0 or f > 1:
            raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} decimal rate outside [0, 1]")
        return f
    raise FindingAccuracyLedgerFailure("invalid_rate", f"{field} unrecognized rate spelling")


def _fraction_to_bps(f: Fraction | None) -> int | None:
    if f is None:
        return None
    return (f.numerator * 10000) // f.denominator


def _wilson_lower_bound_bps(successes: int, total: int) -> int | None:
    """Conservative 95% Wilson score lower bound in basis points (0..10000), integer-only."""
    if total <= 0:
        return None
    if successes <= 0 or successes > total:
        return 0
    # z = 1.96 -> z^2 = 3.8416 = 38416 / 10000
    z2_num, z2_den = 38416, 10000
    k, n = successes, total
    denom = z2_den * n + z2_num
    center_scaled = 10000 * (2 * z2_den * k + z2_num)
    inner = 100000000 * z2_num * (4 * z2_den * k * (n - k) + z2_num * n) // n
    r = math.isqrt(inner)
    if r * r < inner:
        r += 1
    num = center_scaled - r
    if num <= 0:
        return 0
    return min(10000, num // (2 * denom))


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if aliases is not None and tok in aliases:
        mapped = aliases[tok]
        return mapped, mapped == "unknown"
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if aliases is not None:
        for ak, av in aliases.items():
            if re.sub(r"[^a-z0-9]", "", ak) == compact:
                return av, av == "unknown"
    if tok in allowed:
        return tok, tok == "unknown"
    return "unknown", True


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in _WHOLE_SCOPES:
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=True)
    secret_hits = _shared_scan_secret_shapes(s)
    ident_hit = contains_identifier_label(s)
    unquoted = unquote(s)
    if unquoted != s:
        secret_hits = sorted(set(secret_hits) | set(_shared_scan_secret_shapes(unquoted)))
        ident_hit = ident_hit or contains_identifier_label(unquoted)
    if secret_hits or ident_hit:
        if ident_hit and not secret_hits:
            safe_val, _ = _shared_redact_identifier_label(s)
            safe = safe_val if type(safe_val) is str and safe_val != s else REDACTED_IDENTIFIER_LABEL
        else:
            safe = REDACTED_IDENTIFIER_LABEL
        classes = sorted(set(secret_hits + (["identifier_or_path"] if ident_hit else [])))
        redactions.append({"field": field, "classes": ",".join(classes)})
        return safe, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    raw = _require_strict_str(val, field)
    safe, redacted = _sanitize_text_field(raw, field, redactions)
    if redacted or safe is None:
        return REDACTED_IDENTIFIER_LABEL
    return safe


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _HARD_MAX_ITEMS,
) -> list[str] | None:
    if val is None:
        if allow_null:
            return None
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


def _check_label_binding(
    raw_lbl: str | None,
    was_redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    if raw_lbl is None:
        return
    if was_redacted:
        binding_violations.append(f"secret_or_path_in_declared_label:{field}")
        return
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_FAL_DOMAIN_TOKENS)
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"label_binding_violation:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"unknown_polarity_label:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(raw_lbl):
        polarity_unknown_reasons.append(f"degenerate_declared_label:{field}")
        return
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(raw_lbl)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != raw_lbl.strip().lower()):
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    if _FAL_AFFIRMED_LABEL_RE.match(tok):
        return
    words = {w for w in re.split(r"[^a-z0-9]+", tok) if w}
    if words & _FAL_HEDGE_OR_NEG_TOKENS:
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    polarity_unknown_reasons.append(f"non_closed_polarity_label:{field}")


def _is_favourable_label(label: str | None) -> bool:
    if not label or type(label) is not str:
        return False
    toks = re.findall(r"[a-z0-9_]+", label.lower())
    return any(t in _FAL_FAVOURABLE_TOKENS for t in toks)


def _validate_recheck_handle(
    raw_handle: str | None,
    was_redacted: bool,
    bound_supporting_ev: Mapping[str, Mapping[str, Any]],
    finding_label: str | None,
) -> tuple[bool, str | None, str | None]:
    """Validate and canonicalize a finding's re-check handle against bound supporting evidence.

    Returns ``(ok, canon_handle, error_code)``.
    """
    if was_redacted:
        return False, None, "recheck_handle_secret_or_path"
    if raw_handle is None:
        return False, None, "missing_recheck_handle"
    s = raw_handle.strip()
    if not s or _norm_token(s) in _PLACEHOLDER_TOKENS:
        return False, None, "placeholder_recheck_handle"
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(s)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != s.lower()):
        return False, None, "encoded_recheck_handle"
    if finding_label and _canon_id(s) == _canon_id(finding_label):
        return False, None, "label_only_recheck_handle"

    m = _HANDLE_SPAN_RE.match(s)
    if m:
        ev_cid = _canon_id(m.group(1))
        lo, hi = int(m.group(2)), int(m.group(3))
        if hi < lo:
            return False, None, "invalid_recheck_handle_span"
        ev = bound_supporting_ev.get(ev_cid)
        if ev is None:
            return False, None, "ghost_or_unbound_recheck_handle"
        if ev["packet_span"] != (lo, hi):
            return False, None, "recheck_handle_span_mismatch"
        return True, f"span:{ev_cid}@{lo}-{hi}", None

    m = _HANDLE_QUERY_RE.match(s)
    if m:
        ev_cid = _canon_id(m.group(1))
        lo, hi = int(m.group(2)), int(m.group(3))
        if hi < lo:
            return False, None, "invalid_recheck_handle_span"
        ev = bound_supporting_ev.get(ev_cid)
        if ev is None:
            return False, None, "ghost_or_unbound_recheck_handle"
        if ev["packet_span"] != (lo, hi):
            return False, None, "recheck_handle_span_mismatch"
        return True, f"query:evidence_id={ev_cid};span={lo}-{hi}", None

    m = _HANDLE_FILTER_RE.match(s)
    if m:
        ev_cid = _canon_id(m.group(1))
        if ev_cid not in bound_supporting_ev:
            return False, None, "ghost_or_unbound_recheck_handle"
        return True, f"filter:evidence_id={ev_cid}", None

    m = _HANDLE_PKT_RE.match(s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if hi < lo:
            return False, None, "invalid_recheck_handle_span"
        if any(ev["packet_span"] == (lo, hi) for ev in bound_supporting_ev.values()):
            return True, f"pkt:{lo}-{hi}", None
        return False, None, "ghost_or_unbound_recheck_handle"

    return False, None, "invalid_recheck_handle_syntax"


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise FindingAccuracyLedgerFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise FindingAccuracyLedgerFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    min_adj = _require_strict_int(
        raw_policy.get("min_adjudication_floor", DEFAULT_POLICY["min_adjudication_floor"]),
        "policy.min_adjudication_floor",
        min_val=_MIN_ADJUDICATION_FLOOR_HARD,
        max_val=_HARD_MAX_ITEMS,
    )
    min_lb = _require_strict_int(
        raw_policy.get("min_confidence_lower_bound_bps", DEFAULT_POLICY["min_confidence_lower_bound_bps"]),
        "policy.min_confidence_lower_bound_bps",
        min_val=_MIN_CONFIDENCE_LB_BPS_HARD,
        max_val=10000,
    )
    max_fa = _require_strict_int(
        raw_policy.get("max_false_alarm_bps", DEFAULT_POLICY["max_false_alarm_bps"]),
        "policy.max_false_alarm_bps",
        min_val=0,
        max_val=_MAX_FALSE_ALARM_BPS_HARD,
    )
    max_miss = _require_strict_int(
        raw_policy.get("max_miss_bps", DEFAULT_POLICY["max_miss_bps"]),
        "policy.max_miss_bps",
        min_val=0,
        max_val=_MAX_MISS_BPS_HARD,
    )
    pol: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "min_adjudication_floor": min_adj,
        "min_confidence_lower_bound_bps": min_lb,
        "max_false_alarm_bps": max_fa,
        "max_miss_bps": max_miss,
    }
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise FindingAccuracyLedgerFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise FindingAccuracyLedgerFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise FindingAccuracyLedgerFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise FindingAccuracyLedgerFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")

    def _opt_int(key: str) -> int | None:
        v = raw.get(key)
        return _require_strict_int(v, f"inventory.{key}", min_val=0, max_val=_HARD_MAX_ITEMS) if v is not None else None

    cl_acc = (
        _require_strict_bool(raw.get("claimed_accuracy_complete"), "inventory.claimed_accuracy_complete")
        if raw.get("claimed_accuracy_complete") is not None
        else None
    )
    return {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
        "declared_signature_ids": _validate_id_list(raw.get("declared_signature_ids"), "inventory.declared_signature_ids", redactions),
        "declared_signature_count": _opt_int("declared_signature_count"),
        "declared_evidence_ids": _validate_id_list(raw.get("declared_evidence_ids"), "inventory.declared_evidence_ids", redactions),
        "declared_evidence_count": _opt_int("declared_evidence_count"),
        "declared_finding_ids": _validate_id_list(raw.get("declared_finding_ids"), "inventory.declared_finding_ids", redactions),
        "declared_finding_count": _opt_int("declared_finding_count"),
        "declared_adjudication_ids": _validate_id_list(raw.get("declared_adjudication_ids"), "inventory.declared_adjudication_ids", redactions),
        "declared_adjudication_count": _opt_int("declared_adjudication_count"),
        "declared_accuracy_ids": _validate_id_list(raw.get("declared_accuracy_ids"), "inventory.declared_accuracy_ids", redactions),
        "declared_accuracy_count": _opt_int("declared_accuracy_count"),
        "claimed_findings_count": _opt_int("claimed_findings_count"),
        "claimed_adjudicated_count": _opt_int("claimed_adjudicated_count"),
        "claimed_false_alarm_count": _opt_int("claimed_false_alarm_count"),
        "claimed_miss_count": _opt_int("claimed_miss_count"),
        "claimed_accuracy_complete": cl_acc,
    }


def _normalize_capture(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise FindingAccuracyLedgerFailure("type_error", "capture must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_CAPTURE_KEYS)
    if unk:
        raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in capture: {unk}")
    if raw.get("schema") != CAPTURE_SCHEMA:
        raise FindingAccuracyLedgerFailure("schema_mismatch", f"capture.schema must be {CAPTURE_SCHEMA}")
    _check_seal(raw, "capture_seal", compute_capture_seal, "capture")
    cap_id = _validate_id(raw.get("capture_id"), "capture.capture_id", redactions)
    pkt_cnt = _require_strict_int(raw.get("packet_count"), "capture.packet_count", min_val=0, max_val=_MAX_SAFE_INT)
    cap_dig = _normalize_digest(raw.get("capture_digest"), "capture.capture_digest", allow_null=True)
    fleet_id = _validate_id(raw.get("fleet_id"), "capture.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    surf = _require_strict_str(raw.get("surface"), "capture.surface")
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), "capture.recorded_at_utc")
    current = _require_strict_bool(raw.get("declared_current", True), "capture.declared_current")
    safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), "capture.declared_label", redactions)
    return {
        "capture_id": cap_id,
        "canon_id": _canon_id(cap_id),
        "packet_count": pkt_cnt,
        "capture_digest": cap_dig,
        "fleet_id": fleet_id,
        "surface": surf,
        "recorded_at_utc": rec_dt,
        "declared_current": current,
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_signatures(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", "signatures must be sequence or null")
    if len(raw_list) > max_items:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"signatures exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", f"signatures[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SIGNATURE_KEYS)
        if unk:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in signatures[{idx}]: {unk}")
        if raw.get("schema") != SIGNATURE_SCHEMA:
            raise FindingAccuracyLedgerFailure("schema_mismatch", f"signatures[{idx}].schema must be {SIGNATURE_SCHEMA}")
        _check_seal(raw, "signature_seal", compute_signature_seal, "signatures", idx)
        sid = _validate_id(raw.get("signature_id"), f"signatures[{idx}].signature_id", redactions)
        skind, skind_unk = _normalize_enum_closed(
            raw.get("signature_kind"), f"signatures[{idx}].signature_kind", SIGNATURE_KINDS, _SIGNATURE_KIND_ALIASES
        )
        sver = _canon_version(raw.get("signature_version"), f"signatures[{idx}].signature_version")
        sdig = _normalize_digest(raw.get("signature_digest"), f"signatures[{idx}].signature_digest", allow_null=True)
        rstate, rstate_unk = _normalize_enum_closed(
            raw.get("run_state"), f"signatures[{idx}].run_state", SIGNATURE_RUN_STATES, _SIGNATURE_RUN_STATE_ALIASES
        )
        fleet_id = _validate_id(raw.get("fleet_id"), f"signatures[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"signatures[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"signatures[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"signatures[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"signatures[{idx}].declared_label", redactions)
        csid = _canon_id(sid)
        sig = (skind, sver, sdig, rstate)
        if csid in seen_sigs:
            if seen_sigs[csid] != sig:
                contra_dups.append(f"contradictory_duplicate_signature:{sid}")
            else:
                dups.append(f"duplicate_signature:{sid}")
            continue
        seen_sigs[csid] = sig
        out.append(
            {
                "signature_id": sid,
                "canon_id": csid,
                "signature_kind": skind,
                "signature_kind_unknown": skind_unk or skind == "unknown",
                "signature_version": sver,
                "signature_digest": sdig,
                "run_state": rstate,
                "run_state_unknown": rstate_unk or rstate == "unknown",
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups, contra_dups


def _normalize_evidence(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", "evidence must be sequence or null")
    if len(raw_list) > max_items:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"evidence exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", f"evidence[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_EVIDENCE_KEYS)
        if unk:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in evidence[{idx}]: {unk}")
        if raw.get("schema") != EVIDENCE_SCHEMA:
            raise FindingAccuracyLedgerFailure("schema_mismatch", f"evidence[{idx}].schema must be {EVIDENCE_SCHEMA}")
        _check_seal(raw, "evidence_seal", compute_evidence_seal, "evidence", idx)
        eid = _validate_id(raw.get("evidence_id"), f"evidence[{idx}].evidence_id", redactions)
        ekind, ekind_unk = _normalize_enum_closed(
            raw.get("evidence_kind"), f"evidence[{idx}].evidence_kind", EVIDENCE_KINDS, _EVIDENCE_KIND_ALIASES
        )
        cap_id = _validate_id(raw.get("capture_id"), f"evidence[{idx}].capture_id", redactions)
        span = _parse_span(raw.get("packet_span"), f"evidence[{idx}].packet_span")
        edig = _normalize_digest(raw.get("evidence_digest"), f"evidence[{idx}].evidence_digest", allow_null=True)
        is_contra = _require_strict_bool(raw.get("is_contradicting", False), f"evidence[{idx}].is_contradicting")
        fid = _validate_id(raw.get("finding_id"), f"evidence[{idx}].finding_id", redactions) if raw.get("finding_id") is not None else None
        summary, _ = _sanitize_text_field(raw.get("summary"), f"evidence[{idx}].summary", redactions)
        fleet_id = _validate_id(raw.get("fleet_id"), f"evidence[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"evidence[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"evidence[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"evidence[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"evidence[{idx}].declared_label", redactions)
        ceid = _canon_id(eid)
        sig = (ekind, _canon_id(cap_id), span, edig, is_contra, _canon_id(fid) if fid else None)
        if ceid in seen_sigs:
            if seen_sigs[ceid] != sig:
                contra_dups.append(f"contradictory_duplicate_evidence:{eid}")
            else:
                dups.append(f"duplicate_evidence:{eid}")
            continue
        seen_sigs[ceid] = sig
        out.append(
            {
                "evidence_id": eid,
                "canon_id": ceid,
                "evidence_kind": ekind,
                "evidence_kind_unknown": ekind_unk or ekind == "unknown",
                "capture_id": cap_id,
                "capture_canon_id": _canon_id(cap_id),
                "packet_span": span,
                "evidence_digest": edig,
                "is_contradicting": is_contra,
                "finding_id": fid,
                "finding_canon_id": _canon_id(fid) if fid is not None else None,
                "summary": summary,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups, contra_dups


def _normalize_findings(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", "findings must be sequence or null")
    if len(raw_list) > max_items:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"findings exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", f"findings[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FINDING_KEYS)
        if unk:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in findings[{idx}]: {unk}")
        if raw.get("schema") != FINDING_SCHEMA:
            raise FindingAccuracyLedgerFailure("schema_mismatch", f"findings[{idx}].schema must be {FINDING_SCHEMA}")
        _check_seal(raw, "finding_seal", compute_finding_seal, "findings", idx)
        fid = _validate_id(raw.get("finding_id"), f"findings[{idx}].finding_id", redactions)
        sid = _validate_id(raw.get("signature_id"), f"findings[{idx}].signature_id", redactions)
        sver = _canon_version(raw.get("signature_version"), f"findings[{idx}].signature_version")
        sdig = _normalize_digest(raw.get("signature_digest"), f"findings[{idx}].signature_digest", allow_null=True)
        cap_id = _validate_id(raw.get("capture_id"), f"findings[{idx}].capture_id", redactions)
        supp_ids = _validate_id_list(raw.get("supporting_evidence_ids"), f"findings[{idx}].supporting_evidence_ids", redactions)
        contra_ids = _validate_id_list(raw.get("contradicting_evidence_ids"), f"findings[{idx}].contradicting_evidence_ids", redactions)
        cs_perf = _require_strict_bool(raw.get("contradiction_search_performed", False), f"findings[{idx}].contradiction_search_performed")
        cs_srcs = _validate_id_list(raw.get("contradiction_search_sources"), f"findings[{idx}].contradiction_search_sources", redactions)
        cs_pkts = _require_strict_int(raw.get("contradiction_search_scope_packets", 0), f"findings[{idx}].contradiction_search_scope_packets", min_val=0, max_val=_MAX_SAFE_INT)
        cs_lbl, _ = _sanitize_text_field(raw.get("contradiction_search_scope_label"), f"findings[{idx}].contradiction_search_scope_label", redactions)
        cl_cf = _require_strict_bool(raw.get("claimed_contradiction_free", False), f"findings[{idx}].claimed_contradiction_free")
        raw_cert = raw.get("claimed_certainty")
        cert_forbidden = False
        if raw_cert is None:
            cl_cert, cl_cert_unk = "unknown", True
        else:
            cert_s = _require_strict_str(raw_cert, f"findings[{idx}].claimed_certainty")
            cert_tok = _norm_token(cert_s)
            if cert_tok in _FORBIDDEN_CERTAINTY_CLAIMS:
                cl_cert, cl_cert_unk, cert_forbidden = "high", False, True
            else:
                cl_cert, cl_cert_unk = _normalize_enum_closed(cert_s, f"findings[{idx}].claimed_certainty", FINDING_CERTAINTIES, _FINDING_CERTAINTY_ALIASES)
        cl_fp = _require_strict_bool(raw.get("claimed_forensic_proof", False), f"findings[{idx}].claimed_forensic_proof")
        handle_safe, handle_red = _sanitize_text_field(raw.get("recheck_handle"), f"findings[{idx}].recheck_handle", redactions)
        summary, _ = _sanitize_text_field(raw.get("summary"), f"findings[{idx}].summary", redactions)
        fleet_id = _validate_id(raw.get("fleet_id"), f"findings[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"findings[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"findings[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"findings[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"findings[{idx}].declared_label", redactions)
        cfid = _canon_id(fid)
        supp_canon = tuple(sorted(_canon_id(x) for x in (supp_ids or [])))
        contra_canon = tuple(sorted(_canon_id(x) for x in (contra_ids or [])))
        sig = (_canon_id(sid), sver, sdig, _canon_id(cap_id), supp_canon, contra_canon, cs_perf, cs_pkts)
        if cfid in seen_sigs:
            if seen_sigs[cfid] != sig:
                contra_dups.append(f"contradictory_duplicate_finding:{fid}")
            else:
                dups.append(f"duplicate_finding:{fid}")
            continue
        seen_sigs[cfid] = sig
        out.append(
            {
                "finding_id": fid,
                "canon_id": cfid,
                "signature_id": sid,
                "signature_canon_id": _canon_id(sid),
                "signature_version": sver,
                "signature_digest": sdig,
                "capture_id": cap_id,
                "capture_canon_id": _canon_id(cap_id),
                "supporting_evidence_ids": supp_ids,
                "supporting_evidence_canon": [_canon_id(x) for x in (supp_ids or [])],
                "contradicting_evidence_ids": contra_ids,
                "contradicting_evidence_canon": [_canon_id(x) for x in (contra_ids or [])],
                "contradiction_search_performed": cs_perf,
                "contradiction_search_sources": cs_srcs,
                "contradiction_search_scope_packets": cs_pkts,
                "contradiction_search_scope_label": cs_lbl,
                "claimed_contradiction_free": cl_cf,
                "claimed_certainty": cl_cert,
                "claimed_certainty_unknown": cl_cert_unk,
                "cert_forbidden": cert_forbidden or cl_fp,
                "claimed_forensic_proof": cl_fp,
                "recheck_handle": handle_safe,
                "recheck_handle_redacted": handle_red,
                "summary": summary,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups, contra_dups


def _normalize_adjudications(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", "adjudications must be sequence or null")
    if len(raw_list) > max_items:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"adjudications exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", f"adjudications[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ADJUDICATION_KEYS)
        if unk:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in adjudications[{idx}]: {unk}")
        if raw.get("schema") != ADJUDICATION_SCHEMA:
            raise FindingAccuracyLedgerFailure("schema_mismatch", f"adjudications[{idx}].schema must be {ADJUDICATION_SCHEMA}")
        _check_seal(raw, "adjudication_seal", compute_adjudication_seal, "adjudications", idx)
        aid = _validate_id(raw.get("adjudication_id"), f"adjudications[{idx}].adjudication_id", redactions)
        fid = _validate_id(raw.get("finding_id"), f"adjudications[{idx}].finding_id", redactions) if raw.get("finding_id") is not None else None
        sid = _validate_id(raw.get("signature_id"), f"adjudications[{idx}].signature_id", redactions)
        sver = _canon_version(raw.get("signature_version"), f"adjudications[{idx}].signature_version")
        sdig = _normalize_digest(raw.get("signature_digest"), f"adjudications[{idx}].signature_digest", allow_null=True)
        out_val, out_unk = _normalize_enum_closed(
            raw.get("outcome"), f"adjudications[{idx}].outcome", ADJUDICATION_OUTCOMES, _ADJUDICATION_OUTCOME_ALIASES
        )
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"adjudications[{idx}].claimed_outcome", ADJUDICATION_OUTCOMES, _ADJUDICATION_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        is_miss_probe = _require_strict_bool(raw.get("is_known_miss_probe", False), f"adjudications[{idx}].is_known_miss_probe")
        probe_id = _validate_id(raw.get("probe_id"), f"adjudications[{idx}].probe_id", redactions) if raw.get("probe_id") is not None else None
        notes, _ = _sanitize_text_field(raw.get("notes"), f"adjudications[{idx}].notes", redactions)
        fleet_id = _validate_id(raw.get("fleet_id"), f"adjudications[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"adjudications[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"adjudications[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"adjudications[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"adjudications[{idx}].declared_label", redactions)
        caid = _canon_id(aid)
        sig = (_canon_id(fid) if fid else None, _canon_id(sid), sver, sdig, out_val, is_miss_probe, _canon_id(probe_id) if probe_id else None)
        if caid in seen_sigs:
            if seen_sigs[caid] != sig:
                contra_dups.append(f"contradictory_duplicate_adjudication:{aid}")
            continue
        seen_sigs[caid] = sig
        out.append(
            {
                "adjudication_id": aid,
                "canon_id": caid,
                "finding_id": fid,
                "finding_canon_id": _canon_id(fid) if fid is not None else None,
                "signature_id": sid,
                "signature_canon_id": _canon_id(sid),
                "signature_version": sver,
                "signature_digest": sdig,
                "outcome": out_val,
                "outcome_unknown": out_unk or out_val == "unknown",
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                "is_known_miss_probe": is_miss_probe,
                "probe_id": probe_id,
                "probe_canon_id": _canon_id(probe_id) if probe_id is not None else None,
                "notes": notes,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, contra_dups


def _normalize_accuracy_records(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise FindingAccuracyLedgerFailure("type_error", "accuracy_records must be sequence or null")
    if len(raw_list) > max_items:
        raise FindingAccuracyLedgerFailure("out_of_bounds", f"accuracy_records exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", f"accuracy_records[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ACCURACY_KEYS)
        if unk:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in accuracy_records[{idx}]: {unk}")
        if raw.get("schema") != ACCURACY_SCHEMA:
            raise FindingAccuracyLedgerFailure("schema_mismatch", f"accuracy_records[{idx}].schema must be {ACCURACY_SCHEMA}")
        _check_seal(raw, "accuracy_seal", compute_accuracy_seal, "accuracy_records", idx)
        acid = _validate_id(raw.get("accuracy_id"), f"accuracy_records[{idx}].accuracy_id", redactions)
        sid = _validate_id(raw.get("signature_id"), f"accuracy_records[{idx}].signature_id", redactions)
        sver = _canon_version(raw.get("signature_version"), f"accuracy_records[{idx}].signature_version")
        sdig = _normalize_digest(raw.get("signature_digest"), f"accuracy_records[{idx}].signature_digest", allow_null=True)

        def _opt_cnt(key: str, _raw: Mapping[str, Any] = raw, _idx: int = idx) -> int | None:
            v = _raw.get(key)
            return _require_strict_int(v, f"accuracy_records[{_idx}].{key}", min_val=0, max_val=_HARD_MAX_ITEMS) if v is not None else None

        cl_fa_rate = _parse_rate_to_fraction(raw.get("claimed_false_alarm_rate"), f"accuracy_records[{idx}].claimed_false_alarm_rate")
        cl_miss_rate = _parse_rate_to_fraction(raw.get("claimed_miss_rate"), f"accuracy_records[{idx}].claimed_miss_rate")
        cl_state_raw = raw.get("claimed_accuracy_state")
        cl_state, cl_state_unk = (
            _normalize_enum_closed(cl_state_raw, f"accuracy_records[{idx}].claimed_accuracy_state", ACCURACY_CLAIMS, _ACCURACY_CLAIM_ALIASES)
            if cl_state_raw is not None
            else (None, False)
        )
        fleet_id = _validate_id(raw.get("fleet_id"), f"accuracy_records[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"accuracy_records[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"accuracy_records[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"accuracy_records[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"accuracy_records[{idx}].declared_label", redactions)
        cacid = _canon_id(acid)
        if cacid in seen_ids:
            dups.append(f"duplicate_accuracy_record:{acid}")
            continue
        seen_ids.add(cacid)
        out.append(
            {
                "accuracy_id": acid,
                "canon_id": cacid,
                "signature_id": sid,
                "signature_canon_id": _canon_id(sid),
                "signature_version": sver,
                "signature_digest": sdig,
                "claimed_false_alarm_count": _opt_cnt("claimed_false_alarm_count"),
                "claimed_miss_count": _opt_cnt("claimed_miss_count"),
                "claimed_adjudicated_count": _opt_cnt("claimed_adjudicated_count"),
                "claimed_false_alarm_rate": cl_fa_rate,
                "claimed_miss_rate": cl_miss_rate,
                "claimed_accuracy_state": cl_state,
                "claimed_accuracy_state_unknown": cl_state_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_finding_accuracy_ledger(
    *,
    ledger_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "fal-hub-a",
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    capture: Mapping[str, Any] | None = None,
    signatures: Sequence[Mapping[str, Any]] | None = None,
    evidence: Sequence[Mapping[str, Any]] | None = None,
    findings: Sequence[Mapping[str, Any]] | None = None,
    adjudications: Sequence[Mapping[str, Any]] | None = None,
    accuracy_records: Sequence[Mapping[str, Any]] | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Evaluate finding accuracy ledger, contradicting evidence, adjudications, and per-signature rates."""
    _reject_float_nan_anywhere(
        {
            "policy": policy,
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "capture": capture,
            "signatures": signatures,
            "evidence": evidence,
            "findings": findings,
            "adjudications": adjudications,
            "accuracy_records": accuracy_records,
        }
    )
    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]

    run_id = _validate_id(ledger_run_id, "ledger_run_id", redactions) if ledger_run_id is not None else "unnamed-run"
    surf = _require_strict_str(surface, "surface")
    if surf in DE_SCOPED_SURFACES or surf not in VALID_SURFACES:
        raise FindingAccuracyLedgerFailure("invalid_surface", f"Surface not permitted or de-scoped: {surf}")
    fl_id = _validate_id(fleet_id, "fleet_id", redactions)
    nd_id = _validate_id(node_id, "node_id", redactions)
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    inv_dict = _normalize_inventory(inventory, redactions)
    ref_inv: dict[str, frozenset[str]] | None = None
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", "reference_inventory must be mapping or null")
        unk_r = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INVENTORY_KEYS)
        if unk_r:
            raise FindingAccuracyLedgerFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_r}")
        ref_inv = {}
        for rk in ALLOWED_REFERENCE_INVENTORY_KEYS:
            if rk in reference_inventory and reference_inventory[rk] is not None:
                vals = _validate_id_list(reference_inventory[rk], f"reference_inventory.{rk}", redactions, allow_null=False)
                ref_inv[rk] = frozenset(_canon_id(x) for x in (vals or []))

    top_scope_raw, top_scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(top_scope_raw, top_scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    cap_dict = _normalize_capture(capture, redactions)
    norm_sigs, dup_sigs, contra_dup_sigs = _normalize_signatures(signatures, max_items=max_items, redactions=redactions)
    norm_ev, dup_ev, contra_dup_ev = _normalize_evidence(evidence, max_items=max_items, redactions=redactions)
    norm_fnds, dup_fnds, contra_dup_fnds = _normalize_findings(findings, max_items=max_items, redactions=redactions)
    norm_adjs, contra_dup_adjs = _normalize_adjudications(adjudications, max_items=max_items, redactions=redactions)
    norm_accs, dup_accs = _normalize_accuracy_records(accuracy_records, max_items=max_items, redactions=redactions)

    # Accumulators
    signature_violations: list[str] = []
    finding_violations: list[str] = []
    adjudication_violations: list[str] = []
    accuracy_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(contra_dup_sigs + contra_dup_ev + contra_dup_fnds + contra_dup_adjs)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_sigs + dup_ev + dup_fnds + dup_accs)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    # Label binding checks at top level AND every record
    _check_label_binding(safe_lbl, lbl_red, "declared_label", polarity_unknown_reasons=polarity_unknown_reasons, binding_violations=binding_violations)
    if cap_dict is not None:
        _check_label_binding(
            cap_dict["declared_label"],
            cap_dict["declared_label_redacted"],
            f"capture[{cap_dict['capture_id']}].declared_label",
            polarity_unknown_reasons=polarity_unknown_reasons,
            binding_violations=binding_violations,
        )
    for coll_name, coll, id_key in (
        ("signatures", norm_sigs, "signature_id"),
        ("evidence", norm_ev, "evidence_id"),
        ("findings", norm_fnds, "finding_id"),
        ("adjudications", norm_adjs, "adjudication_id"),
        ("accuracy_records", norm_accs, "accuracy_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Cross-fleet / cross-surface / freshness checks
    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")

    if cap_dict is not None:
        _check_rec_binding(cap_dict, "capture", cap_dict["capture_id"])
    for s in norm_sigs:
        _check_rec_binding(s, "signature", s["signature_id"])
    for ev in norm_ev:
        _check_rec_binding(ev, "evidence", ev["evidence_id"])
    for fnd in norm_fnds:
        _check_rec_binding(fnd, "finding", fnd["finding_id"])
    for adj in norm_adjs:
        _check_rec_binding(adj, "adjudication", adj["adjudication_id"])
    for acc in norm_accs:
        _check_rec_binding(acc, "accuracy", acc["accuracy_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk:
        if top_scope != inv_scope:
            contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    sig_by_canon = {s["canon_id"]: s for s in norm_sigs}
    ev_by_canon = {e["canon_id"]: e for e in norm_ev}
    fnd_by_canon = {f["canon_id"]: f for f in norm_fnds}
    adj_by_canon = {a["canon_id"]: a for a in norm_adjs}
    acc_by_canon = {a["canon_id"]: a for a in norm_accs}

    # Capture emptiness check
    if cap_dict is None:
        unknown_reasons.append("missing_capture_record")
    elif cap_dict["packet_count"] == 0:
        unknown_reasons.append("empty_capture_zero_packets")

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening checks
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            signature_violations.append("whole_scope_without_inventory")
    else:
        checks = (
            ("signature_ids", "declared_signature_ids", "declared_signature_count", set(sig_by_canon.keys())),
            ("evidence_ids", "declared_evidence_ids", "declared_evidence_count", set(ev_by_canon.keys())),
            ("finding_ids", "declared_finding_ids", "declared_finding_count", set(fnd_by_canon.keys())),
            ("adjudication_ids", "declared_adjudication_ids", "declared_adjudication_count", set(adj_by_canon.keys())),
            ("accuracy_ids", "declared_accuracy_ids", "declared_accuracy_count", set(acc_by_canon.keys())),
        )
        for ref_key, ids_key, cnt_key, present_set in checks:
            decl_ids = inv_dict[ids_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{ids_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{ids_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for _mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}")
                unknown_reasons.append(f"missing_declared:{ref_key}")
            for _eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}")
            if ref_inv is not None and ref_key in ref_inv:
                for _dr in sorted(ref_inv[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}")
        if ref_inv is not None:
            for rk, present_set, reason in (
                ("unadjudicated_finding_ids", set(fnd_by_canon.keys()), "dropped_unadjudicated_finding"),
                ("false_alarm_ids", set(adj_by_canon.keys()), "dropped_false_alarm_history"),
                ("miss_ids", set(adj_by_canon.keys()), "dropped_known_miss_history"),
                ("contradicting_evidence_ids", set(ev_by_canon.keys()), "dropped_contradicting_evidence"),
            ):
                if rk in ref_inv:
                    for _dr in sorted(ref_inv[rk] - present_set):
                        inventory_weakening.append(reason)
        if whole_scope_claimed:
            if ref_inv is not None:
                for ref_key, _ids_key, _cnt_key, present_set in checks:
                    if ref_key in ref_inv and not ref_inv[ref_key].issubset(present_set):
                        signature_violations.append(f"subset_presented_as_whole_capture:{ref_key}")
            if out_of_inventory_items or duplicate_items:
                signature_violations.append("subset_or_mismatch_with_whole_capture_label")

    # ------------------------------------------------------------------
    # 2) Signature denominator
    # ------------------------------------------------------------------
    sig_run = sig_not_run = sig_unk = 0
    for s in sorted(norm_sigs, key=lambda x: x["canon_id"]):
        if s["signature_kind_unknown"]:
            unknown_kinds.append("unknown_signature_kind")
            sig_unk += 1
            continue
        if s["run_state_unknown"]:
            unknown_kinds.append("unknown_signature_run_state")
            sig_unk += 1
            continue
        if s["run_state"] == "run":
            sig_run += 1
        elif s["run_state"] == "not_run":
            sig_not_run += 1
            partial_reasons.append(f"signature_not_run:{s['signature_id']}")
        else:
            sig_unk += 1

    sig_total = len(norm_sigs)
    if sig_total == 0:
        unknown_reasons.append("zero_signature_denominator")
    if whole_scope_claimed and (sig_not_run > 0 or sig_unk > 0):
        signature_violations.append("subset_of_signatures_presented_as_whole_capture")

    signature_denominator = {
        "signatures_total": sig_total,
        "run": sig_run,
        "not_run": sig_not_run,
        "unknown": sig_unk,
        "reconciled": (sig_run + sig_not_run + sig_unk) == sig_total,
    }

    # Check evidence records uniformly regardless of polarity:
    # unknown kinds, capture binding, packet span bounds, and finding binding.
    referenced_ev_cids: set[str] = set()
    for fnd in norm_fnds:
        referenced_ev_cids.update(fnd["supporting_evidence_canon"])
        referenced_ev_cids.update(fnd["contradicting_evidence_canon"])
    oob_ev_cids: set[str] = set()
    for ev in sorted(norm_ev, key=lambda x: x["canon_id"]):
        if ev["evidence_kind_unknown"]:
            unknown_kinds.append("unknown_evidence_kind")
        if cap_dict is not None and ev["capture_canon_id"] != cap_dict["canon_id"]:
            stale_records.append(f"evidence_capture_mismatch:{ev['evidence_id']}")
        if ev["packet_span"] is not None:
            if cap_dict is None:
                unknown_reasons.append(f"evidence_span_missing_capture:{ev['evidence_id']}")
            elif cap_dict["packet_count"] == 0:
                unknown_reasons.append(f"evidence_span_empty_capture:{ev['evidence_id']}")
            else:
                _lo, _hi = ev["packet_span"]
                if _hi > cap_dict["packet_count"]:
                    finding_violations.append(f"evidence_span_out_of_capture_bounds:{ev['evidence_id']}")
                    oob_ev_cids.add(ev["canon_id"])
        if ev["finding_canon_id"] is None:
            if ev["canon_id"] not in referenced_ev_cids:
                ghost_records.append(f"unbound_evidence_finding:{ev['evidence_id']}")
                if ev["is_contradicting"]:
                    finding_violations.append(f"unbound_contradicting_evidence:{ev['evidence_id']}")
        elif ev["finding_canon_id"] not in fnd_by_canon:
            ghost_records.append(f"ghost_evidence_finding:{ev['evidence_id']}")
            if ev["is_contradicting"]:
                finding_violations.append(f"ghost_contradicting_evidence:{ev['evidence_id']}")

    # ------------------------------------------------------------------
    # 3) Adjudication denominator (symmetric contradiction reconciliation!)
    # ------------------------------------------------------------------
    adj_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    raw_adjs: list[dict[str, Any]] = []
    for adj in sorted(norm_adjs, key=lambda x: x["canon_id"]):
        aid = adj["adjudication_id"]
        scid = adj["signature_canon_id"]
        sig_rec = sig_by_canon.get(scid)
        if sig_rec is None:
            ghost_records.append(f"ghost_adjudication_signature:{aid}")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        if sig_rec["signature_digest"] is None or adj["signature_digest"] is None:
            unknown_reasons.append(f"adjudication_missing_signature_digest:{aid}")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        if adj["signature_version"] != sig_rec["signature_version"] or adj["signature_digest"] != sig_rec["signature_digest"]:
            stale_records.append(f"stale_adjudication_signature_version_or_digest:{aid}")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        if adj["outcome_unknown"]:
            unknown_kinds.append("unknown_adjudication_outcome")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        out_val = adj["outcome"]
        if adj["is_known_miss_probe"] or out_val == "known_miss":
            if out_val != "known_miss":
                contradictions.append(f"known_miss_probe_outcome_mismatch:{aid}")
                raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
                continue
            pkey = adj["probe_canon_id"] or adj["canon_id"]
            item = {**adj, "_derived": "known_miss", "_bound": True}
            raw_adjs.append(item)
            adj_groups.setdefault(("miss_probe", pkey), []).append(item)
            continue
        fcid = adj["finding_canon_id"]
        if fcid is None or fcid not in fnd_by_canon:
            ghost_records.append(f"ghost_adjudication_finding:{aid}")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        fnd_rec = fnd_by_canon[fcid]
        if fnd_rec["signature_canon_id"] != scid:
            adjudication_violations.append(f"adjudication_signature_finding_mismatch:{aid}")
            raw_adjs.append({**adj, "_derived": "unknown", "_bound": False})
            continue
        if adj["claimed_outcome"] is not None:
            if adj["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_adjudication_claimed_outcome")
            elif adj["claimed_outcome"] != out_val:
                contradictions.append(f"adjudication_claimed_{adj['claimed_outcome']}_actual_{out_val}:{aid}")
        item = {**adj, "_derived": out_val, "_bound": True}
        raw_adjs.append(item)
        adj_groups.setdefault(("finding", fcid), []).append(item)

    # Reconcile duplicates per (kind, id); contradictory adjudications -> unknown + blocked (never cherry-picked!)
    reconciled_adjs: list[dict[str, Any]] = []
    seen_adj_keys: set[tuple[str, str]] = set()
    adj_outcome_by_finding: dict[str, str] = {}
    for ra in raw_adjs:
        if ra["_bound"]:
            gkey = ("miss_probe", ra["probe_canon_id"] or ra["canon_id"]) if ra["_derived"] == "known_miss" else ("finding", ra["finding_canon_id"])
            if gkey in seen_adj_keys:
                continue
            seen_adj_keys.add(gkey)
            grp = adj_groups[gkey]
            outs = {x["_derived"] for x in grp}
            rep_a = dict(grp[0])
            if len(outs) > 1:
                contradictions.append(f"contradictory_adjudications:{gkey[0]}:{gkey[1]}")
                rep_a["_derived"] = "unknown"
                rep_a["_bound"] = False
            if gkey[0] == "finding":
                adj_outcome_by_finding[gkey[1]] = rep_a["_derived"]
            reconciled_adjs.append(rep_a)
        else:
            reconciled_adjs.append(ra)

    adj_tp = adj_fp = adj_fn = adj_unadj = adj_unk = 0
    sig_stats: dict[str, dict[str, int]] = {
        s["canon_id"]: {"tp": 0, "fp": 0, "fn": 0, "unadj": 0, "unk": 0} for s in norm_sigs
    }
    for ra in reconciled_adjs:
        d = ra["_derived"]
        scid = ra["signature_canon_id"]
        if d == "true_positive":
            adj_tp += 1
            if scid in sig_stats:
                sig_stats[scid]["tp"] += 1
        elif d == "false_positive":
            adj_fp += 1
            if scid in sig_stats:
                sig_stats[scid]["fp"] += 1
        elif d == "known_miss":
            adj_fn += 1
            if scid in sig_stats:
                sig_stats[scid]["fn"] += 1
        elif d == "unadjudicated":
            adj_unadj += 1
            partial_reasons.append(f"adjudication_unadjudicated:{ra['adjudication_id']}")
            if scid in sig_stats:
                sig_stats[scid]["unadj"] += 1
        else:
            adj_unk += 1
            if scid in sig_stats:
                sig_stats[scid]["unk"] += 1

    adj_total = len(reconciled_adjs)
    adjudication_denominator = {
        "adjudications_total": adj_total,
        "true_positive": adj_tp,
        "false_positive": adj_fp,
        "known_miss": adj_fn,
        "unadjudicated": adj_unadj,
        "unknown": adj_unk,
        "reconciled": (adj_tp + adj_fp + adj_fn + adj_unadj + adj_unk) == adj_total,
    }

    # ------------------------------------------------------------------
    # 4) Per-signature accuracy ledger (integer-only rates + Wilson LB)
    # ------------------------------------------------------------------
    per_sig_accuracy: dict[str, dict[str, Any]] = {}
    acc_verified = acc_weak = acc_degraded = acc_unk = 0
    acc_records_by_sig: dict[str, list[dict[str, Any]]] = {}
    for acc in norm_accs:
        acc_records_by_sig.setdefault(acc["signature_canon_id"], []).append(acc)

    for s in sorted(norm_sigs, key=lambda x: x["canon_id"]):
        scid = s["canon_id"]
        sid = s["signature_id"]
        st = sig_stats[scid]
        tp, fp, fn = st["tp"], st["fp"], st["fn"]
        adj_fnd_den = tp + fp
        miss_den = tp + fn
        total_den = tp + fp + fn

        fa_bps = (fp * 10000) // adj_fnd_den if adj_fnd_den > 0 else None
        miss_bps = (fn * 10000) // miss_den if miss_den > 0 else None
        lb_bps = _wilson_lower_bound_bps(tp, total_den) if total_den > 0 else None

        # Cross-check any supplied accuracy records for this signature
        for acc in acc_records_by_sig.get(scid, []):
            aid = acc["accuracy_id"]
            if s["signature_digest"] is None or acc["signature_digest"] is None:
                unknown_reasons.append(f"accuracy_missing_signature_digest:{aid}")
            elif acc["signature_version"] != s["signature_version"] or acc["signature_digest"] != s["signature_digest"]:
                stale_records.append(f"stale_accuracy_signature_version_or_digest:{aid}")
            if acc["claimed_false_alarm_count"] is not None and acc["claimed_false_alarm_count"] != fp:
                contradictions.append(f"accuracy_claimed_false_alarm_count_mismatch:{aid}")
            if acc["claimed_miss_count"] is not None and acc["claimed_miss_count"] != fn:
                contradictions.append(f"accuracy_claimed_miss_count_mismatch:{aid}")
            if acc["claimed_adjudicated_count"] is not None and acc["claimed_adjudicated_count"] != adj_fnd_den:
                contradictions.append(f"accuracy_claimed_adjudicated_count_mismatch:{aid}")
            if acc["claimed_false_alarm_rate"] is not None:
                if adj_fnd_den == 0:
                    contradictions.append(f"accuracy_claimed_false_alarm_rate_with_zero_denominator:{aid}")
                elif acc["claimed_false_alarm_rate"] != Fraction(fp, adj_fnd_den):
                    contradictions.append(f"accuracy_claimed_false_alarm_rate_mismatch:{aid}")
            if acc["claimed_miss_rate"] is not None:
                if miss_den == 0:
                    contradictions.append(f"accuracy_claimed_miss_rate_with_zero_denominator:{aid}")
                elif acc["claimed_miss_rate"] != Fraction(fn, miss_den):
                    contradictions.append(f"accuracy_claimed_miss_rate_mismatch:{aid}")

        if total_den == 0 or st["unk"] > 0 or s["run_state_unknown"] or s["signature_kind_unknown"]:
            state = "unknown"
            acc_unk += 1
            unknown_reasons.append(f"signature_missing_accuracy_denominator:{sid}")
        elif total_den < eff_policy["min_adjudication_floor"] or (lb_bps is not None and lb_bps < eff_policy["min_confidence_lower_bound_bps"]):
            state = "weak_history"
            acc_weak += 1
            partial_reasons.append(f"signature_accuracy_below_floor:{sid}")
        elif (fa_bps is not None and fa_bps > eff_policy["max_false_alarm_bps"]) or (miss_bps is not None and miss_bps > eff_policy["max_miss_bps"]):
            state = "degraded"
            acc_degraded += 1
            accuracy_violations.append(f"signature_accuracy_degraded:{sid}")
        else:
            state = "accurate"
            acc_verified += 1

        # Cross-check supplied accuracy state claims
        for acc in acc_records_by_sig.get(scid, []):
            cl_st = acc["claimed_accuracy_state"]
            if acc["claimed_accuracy_state_unknown"]:
                unknown_kinds.append("unknown_claimed_accuracy_state")
            elif cl_st is not None and cl_st != state:
                contradictions.append(f"accuracy_claimed_{cl_st}_actual_{state}:{acc['accuracy_id']}")

        per_sig_accuracy[sid] = {
            "signature_id": sid,
            "state": state,
            "true_positive": tp,
            "false_positive": fp,
            "known_miss": fn,
            "adjudicated_findings_denominator": adj_fnd_den,
            "miss_denominator": miss_den,
            "total_denominator": total_den,
            "false_alarm_bps": fa_bps,
            "miss_bps": miss_bps,
            "confidence_lower_bound_bps": lb_bps,
        }

    # Ghost accuracy records referencing unknown signature ids
    for acc in norm_accs:
        if acc["signature_canon_id"] not in sig_by_canon:
            ghost_records.append(f"ghost_accuracy_signature:{acc['accuracy_id']}")

    accuracy_denominator = {
        "signatures_total": sig_total,
        "accurate_verified": acc_verified,
        "weak_history": acc_weak,
        "degraded": acc_degraded,
        "unknown": acc_unk,
        "reconciled": (acc_verified + acc_weak + acc_degraded + acc_unk) == sig_total,
    }

    # ------------------------------------------------------------------
    # 5) Finding denominator (evidence binding, contradiction search, re-check handle)
    # ------------------------------------------------------------------
    fnd_verified = fnd_capped = fnd_unadj = fnd_fa = fnd_unk = 0
    for fnd in sorted(norm_fnds, key=lambda x: x["canon_id"]):
        fid = fnd["finding_id"]
        fcid = fnd["canon_id"]
        scid = fnd["signature_canon_id"]
        sig_rec = sig_by_canon.get(scid)

        if fnd["cert_forbidden"]:
            finding_violations.append(f"forensic_proof_or_certain_claim_forbidden:{fid}")
        if fnd["claimed_certainty_unknown"]:
            unknown_kinds.append("unknown_finding_certainty")

        if sig_rec is None:
            ghost_records.append(f"ghost_finding_signature:{fid}")
            fnd_unk += 1
            continue
        if sig_rec["run_state"] != "run":
            finding_violations.append(f"finding_from_non_run_signature:{fid}")
            fnd_unk += 1
            continue
        if sig_rec["signature_digest"] is None or fnd["signature_digest"] is None:
            unknown_reasons.append(f"finding_missing_signature_digest:{fid}")
            fnd_unk += 1
            continue
        if fnd["signature_version"] != sig_rec["signature_version"] or fnd["signature_digest"] != sig_rec["signature_digest"]:
            stale_records.append(f"stale_finding_signature_version_or_digest:{fid}")
            fnd_unk += 1
            continue
        if cap_dict is not None and fnd["capture_canon_id"] != cap_dict["canon_id"]:
            stale_records.append(f"finding_capture_mismatch:{fid}")
            fnd_unk += 1
            continue

        # Bind supporting evidence ids
        supp_canon_list = fnd["supporting_evidence_canon"]
        contra_canon_list = fnd["contradicting_evidence_canon"]
        ev_binding_err = False
        bound_supp: dict[str, dict[str, Any]] = {}
        if not supp_canon_list:
            unknown_reasons.append(f"finding_missing_supporting_evidence:{fid}")
            ev_binding_err = True
        for ecid in supp_canon_list:
            ev_rec = ev_by_canon.get(ecid)
            if ev_rec is None:
                ghost_records.append(f"ghost_supporting_evidence:{fid}:{ecid}")
                ev_binding_err = True
            elif ecid in oob_ev_cids:
                ev_binding_err = True
            elif ev_rec["evidence_kind_unknown"]:
                ev_binding_err = True
            elif ev_rec["is_contradicting"]:
                contradictions.append(f"contradicting_evidence_listed_as_supporting:{fid}:{ecid}")
                ev_binding_err = True
            else:
                bound_supp[ecid] = ev_rec

        has_contradiction = False
        for ecid in contra_canon_list:
            ev_rec = ev_by_canon.get(ecid)
            if ev_rec is None:
                ghost_records.append(f"ghost_contradicting_evidence:{fid}:{ecid}")
                ev_binding_err = True
            else:
                if ecid in oob_ev_cids:
                    ev_binding_err = True
                has_contradiction = True
        # Also detect any evidence record linked directly to this finding marked is_contradicting
        for ev_rec in norm_ev:
            if ev_rec["finding_canon_id"] == fcid and ev_rec["is_contradicting"]:
                if ev_rec["canon_id"] in oob_ev_cids:
                    ev_binding_err = True
                has_contradiction = True

        # Supporting & contradicting overlap
        if set(supp_canon_list) & set(contra_canon_list):
            contradictions.append(f"evidence_both_supporting_and_contradicting:{fid}")
            ev_binding_err = True

        # Contradicting-evidence search denominator reconciled against capture packet count by value
        cs_pkts = fnd["contradiction_search_scope_packets"]
        cap_pkts = cap_dict["packet_count"] if cap_dict is not None else None
        cs_lbl = fnd["contradiction_search_scope_label"]
        cs_lbl_norm = _norm_token(cs_lbl) if cs_lbl is not None else None
        cs_claims_full = bool(
            cs_lbl is not None and (_is_whole_scope_claim(cs_lbl) or cs_lbl_norm in _FULL_CS_SCOPE_LABELS)
        )
        cs_claims_partial = bool(
            cs_lbl_norm is not None
            and (
                cs_lbl_norm in _PARTIAL_CS_SCOPE_LABELS
                or "partial" in cs_lbl_norm
                or "subset" in cs_lbl_norm
                or "sample" in cs_lbl_norm
            )
        )
        cs_partial = False
        if not fnd["contradiction_search_performed"] or not fnd["contradiction_search_sources"] or cs_pkts == 0:
            cs_ok = False
            unknown_reasons.append(f"contradiction_search_absent_or_zero_scope:{fid}")
            if fnd["claimed_contradiction_free"]:
                contradictions.append(f"claimed_contradiction_free_without_search:{fid}")
        elif cap_pkts is None or cap_pkts == 0:
            cs_ok = False
            unknown_reasons.append(f"contradiction_search_unbound_to_capture:{fid}")
        elif cs_pkts > cap_pkts:
            cs_ok = False
            finding_violations.append(f"contradiction_search_scope_exceeds_capture:{fid}")
            if fnd["claimed_contradiction_free"]:
                contradictions.append(f"claimed_contradiction_free_with_invalid_scope:{fid}")
        elif cs_pkts < cap_pkts:
            cs_ok = False
            cs_partial = True
            partial_reasons.append(f"contradiction_search_partial_scope:{fid}")
            if cs_claims_full:
                contradictions.append(f"contradiction_search_scope_label_mismatch_partial_value:{fid}")
            elif cs_lbl is not None and not cs_claims_partial:
                unknown_kinds.append("unknown_contradiction_search_scope_label")
                cs_partial = False
            if fnd["claimed_contradiction_free"]:
                contradictions.append(f"claimed_contradiction_free_with_partial_search:{fid}")
        else:
            if cs_claims_partial:
                cs_ok = False
                contradictions.append(f"contradiction_search_scope_label_mismatch_full_value:{fid}")
            elif cs_lbl is not None and not cs_claims_full:
                cs_ok = False
                unknown_kinds.append("unknown_contradiction_search_scope_label")
            else:
                cs_ok = True

        if has_contradiction:
            if fnd["claimed_contradiction_free"]:
                contradictions.append(f"claimed_contradiction_free_with_contradiction:{fid}")
            if _CERTAINTY_RANK.get(fnd["claimed_certainty"], 0) > _CERTAINTY_RANK["low"]:
                contradictions.append(f"contradiction_present_certainty_inflated:{fid}")

        # Re-check handle bound to finding's supporting evidence identity
        handle_ev_map = dict(bound_supp)
        for ecid in supp_canon_list:
            ev_rec = ev_by_canon.get(ecid)
            if ev_rec is not None and ev_rec["evidence_kind_unknown"] and not ev_rec["is_contradicting"]:
                handle_ev_map[ecid] = ev_rec
        h_ok, _h_canon, h_err = _validate_recheck_handle(
            fnd["recheck_handle"],
            fnd["recheck_handle_redacted"],
            handle_ev_map,
            fnd["declared_label"],
        )
        if not h_ok and not fnd["recheck_handle_redacted"]:
            finding_violations.append(f"invalid_recheck_handle:{fid}:{h_err}")

        # Outcome derived from adjudication record
        adj_out = adj_outcome_by_finding.get(fcid)
        if ev_binding_err or (not cs_ok and not cs_partial) or not h_ok:
            fnd_unk += 1
        elif adj_out is None or adj_out == "unadjudicated":
            fnd_unadj += 1
            partial_reasons.append(f"finding_unadjudicated:{fid}")
        elif adj_out == "unknown":
            fnd_unk += 1
        elif adj_out == "false_positive":
            fnd_fa += 1
            partial_reasons.append(f"finding_false_alarm:{fid}")
        elif has_contradiction or cs_partial:
            fnd_capped += 1
            if has_contradiction:
                partial_reasons.append(f"finding_contradiction_capped:{fid}")
            else:
                partial_reasons.append(f"finding_partial_contradiction_search_capped:{fid}")
        else:
            # High certainty requires signature accuracy floor not degraded/weak/unknown
            sig_acc_state = per_sig_accuracy[sig_rec["signature_id"]]["state"]
            if fnd["claimed_certainty"] == "high" and sig_acc_state != "accurate":
                contradictions.append(f"high_certainty_without_accurate_signature_history:{fid}")
                fnd_unk += 1
            elif sig_acc_state == "accurate":
                fnd_verified += 1
            elif sig_acc_state in ("weak_history", "degraded"):
                fnd_capped += 1
                partial_reasons.append(f"finding_capped_by_signature_history:{fid}")
            else:
                fnd_unk += 1

    fnd_total = len(norm_fnds)
    finding_denominator = {
        "findings_total": fnd_total,
        "verified": fnd_verified,
        "contradiction_capped": fnd_capped,
        "unadjudicated": fnd_unadj,
        "false_alarm": fnd_fa,
        "unknown": fnd_unk,
        "reconciled": (fnd_verified + fnd_capped + fnd_unadj + fnd_fa + fnd_unk) == fnd_total,
    }

    # Check supplied inventory counts against derived counts
    if inv_dict is not None:
        if inv_dict["claimed_findings_count"] is not None and inv_dict["claimed_findings_count"] != fnd_total:
            contradictions.append("claimed_findings_count_mismatch_derived")
        if inv_dict["claimed_adjudicated_count"] is not None and inv_dict["claimed_adjudicated_count"] != (adj_tp + adj_fp):
            contradictions.append("claimed_adjudicated_count_mismatch_derived")
        if inv_dict["claimed_false_alarm_count"] is not None and inv_dict["claimed_false_alarm_count"] != adj_fp:
            contradictions.append("claimed_false_alarm_count_mismatch_derived")
        if inv_dict["claimed_miss_count"] is not None and inv_dict["claimed_miss_count"] != adj_fn:
            contradictions.append("claimed_miss_count_mismatch_derived")
        if inv_dict["claimed_accuracy_complete"] is True and (
            sig_total == 0
            or sig_not_run > 0
            or sig_unk > 0
            or acc_degraded > 0
            or acc_weak > 0
            or acc_unk > 0
            or adj_unadj > 0
            or adj_unk > 0
            or fnd_unadj > 0
            or fnd_capped > 0
            or fnd_unk > 0
        ):
            contradictions.append("claimed_accuracy_complete_contradicts_shape")

    # Secret/identifier redactions anywhere in records demote verdict (redaction alone never passes).
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    signature_violations = sorted(set(signature_violations))
    finding_violations = sorted(set(finding_violations))
    adjudication_violations = sorted(set(adjudication_violations))
    accuracy_violations = sorted(set(accuracy_violations))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))
    unknown_reasons = sorted(set(unknown_reasons))
    polarity_unknown_reasons = sorted(set(polarity_unknown_reasons))
    partial_reasons = sorted(set(partial_reasons))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            signature_violations
            or finding_violations
            or adjudication_violations
            or accuracy_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or sig_unk > 0
            or sig_not_run > 0
            or fnd_unk > 0
            or fnd_unadj > 0
            or fnd_capped > 0
            or adj_unk > 0
            or adj_unadj > 0
            or acc_unk > 0
            or acc_weak > 0
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_complete_state"]))

    has_block = bool(
        signature_violations
        or finding_violations
        or adjudication_violations
        or accuracy_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or sig_total == 0
        or sig_unk > 0
        or fnd_unk > 0
        or adj_unk > 0
        or acc_unk > 0
        or not signature_denominator["reconciled"]
        or not finding_denominator["reconciled"]
        or not adjudication_denominator["reconciled"]
        or not accuracy_denominator["reconciled"]
    )
    has_partial = bool(
        partial_reasons
        or sig_not_run > 0
        or fnd_capped > 0
        or fnd_unadj > 0
        or fnd_fa > 0
        or adj_unadj > 0
        or acc_weak > 0
    )

    reasons = sorted(
        set(
            signature_violations
            + finding_violations
            + adjudication_violations
            + accuracy_violations
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + polarity_unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown_reasons:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        phase = "reconciled"

    counts = {
        "signatures_total": sig_total,
        "signatures_run": sig_run,
        "signatures_not_run": sig_not_run,
        "signatures_unknown": sig_unk,
        "findings_total": fnd_total,
        "findings_verified": fnd_verified,
        "findings_contradiction_capped": fnd_capped,
        "findings_unadjudicated": fnd_unadj,
        "findings_false_alarm": fnd_fa,
        "findings_unknown": fnd_unk,
        "adjudications_total": adj_total,
        "adjudications_true_positive": adj_tp,
        "adjudications_false_positive": adj_fp,
        "adjudications_known_miss": adj_fn,
        "adjudications_unadjudicated": adj_unadj,
        "adjudications_unknown": adj_unk,
        "accuracy_verified": acc_verified,
        "accuracy_weak_history": acc_weak,
        "accuracy_degraded": acc_degraded,
        "accuracy_unknown": acc_unk,
        "signature_violations_count": len(signature_violations),
        "finding_violations_count": len(finding_violations),
        "adjudication_violations_count": len(adjudication_violations),
        "accuracy_violations_count": len(accuracy_violations),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "ghost_records_count": len(ghost_records),
        "unknown_kinds_count": len(unknown_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "ledger_run_id": run_id,
        "ledger_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "verdict": verdict,
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "policy_floors": {
            "min_adjudication_floor": eff_policy["min_adjudication_floor"],
            "min_confidence_lower_bound_bps": eff_policy["min_confidence_lower_bound_bps"],
            "max_false_alarm_bps": eff_policy["max_false_alarm_bps"],
            "max_miss_bps": eff_policy["max_miss_bps"],
        },
        "signature_denominator": signature_denominator,
        "finding_denominator": finding_denominator,
        "adjudication_denominator": adjudication_denominator,
        "accuracy_denominator": accuracy_denominator,
        "per_signature_accuracy": per_sig_accuracy,
        "counts": counts,
        "signature_violations": signature_violations,
        "finding_violations": finding_violations,
        "adjudication_violations": adjudication_violations,
        "accuracy_violations": accuracy_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "secret_redactions": redactions,
        "reasons": reasons,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape cross-check (NO module-local weaker cross-check!)
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "signatures_total",
        "signatures_run",
        "signatures_not_run",
        "signatures_unknown",
        "findings_total",
        "findings_verified",
        "findings_contradiction_capped",
        "findings_unadjudicated",
        "findings_false_alarm",
        "findings_unknown",
        "adjudications_total",
        "adjudications_true_positive",
        "adjudications_false_positive",
        "adjudications_known_miss",
        "adjudications_unadjudicated",
        "adjudications_unknown",
        "accuracy_verified",
        "accuracy_weak_history",
        "accuracy_degraded",
        "accuracy_unknown",
        "signature_violations_count",
        "finding_violations_count",
        "adjudication_violations_count",
        "accuracy_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "ghost_records_count",
        "unknown_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="signature_denominator",
        total_key="signatures_total",
        component_keys=("run", "not_run", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("not_run", "unknown"),
    ),
    DenominatorSpec(
        section="finding_denominator",
        total_key="findings_total",
        component_keys=("verified", "contradiction_capped", "unadjudicated", "false_alarm", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("contradiction_capped", "unadjudicated", "unknown"),
    ),
    DenominatorSpec(
        section="adjudication_denominator",
        total_key="adjudications_total",
        component_keys=("true_positive", "false_positive", "known_miss", "unadjudicated", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unadjudicated", "unknown"),
    ),
    DenominatorSpec(
        section="accuracy_denominator",
        total_key="signatures_total",
        component_keys=("accurate_verified", "weak_history", "degraded", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("weak_history", "degraded", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("signatures_total", "signature_denominator", "signatures_total"),
    ("signatures_run", "signature_denominator", "run"),
    ("signatures_not_run", "signature_denominator", "not_run"),
    ("signatures_unknown", "signature_denominator", "unknown"),
    ("findings_total", "finding_denominator", "findings_total"),
    ("findings_verified", "finding_denominator", "verified"),
    ("findings_contradiction_capped", "finding_denominator", "contradiction_capped"),
    ("findings_unadjudicated", "finding_denominator", "unadjudicated"),
    ("findings_false_alarm", "finding_denominator", "false_alarm"),
    ("findings_unknown", "finding_denominator", "unknown"),
    ("adjudications_total", "adjudication_denominator", "adjudications_total"),
    ("adjudications_true_positive", "adjudication_denominator", "true_positive"),
    ("adjudications_false_positive", "adjudication_denominator", "false_positive"),
    ("adjudications_known_miss", "adjudication_denominator", "known_miss"),
    ("adjudications_unadjudicated", "adjudication_denominator", "unadjudicated"),
    ("adjudications_unknown", "adjudication_denominator", "unknown"),
    ("accuracy_verified", "accuracy_denominator", "accurate_verified"),
    ("accuracy_weak_history", "accuracy_denominator", "weak_history"),
    ("accuracy_degraded", "accuracy_denominator", "degraded"),
    ("accuracy_unknown", "accuracy_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("signature_violations_count", "signature_violations"),
    ("finding_violations_count", "finding_violations"),
    ("adjudication_violations_count", "adjudication_violations"),
    ("accuracy_violations_count", "accuracy_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("ghost_records_count", "ghost_records"),
    ("unknown_kinds_count", "unknown_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, cross-check via shared verdict_shape_guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise FindingAccuracyLedgerFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise FindingAccuracyLedgerFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise FindingAccuracyLedgerFailure("verdict_contradiction", "report.absence_claimable must be False")
    if report.get("forensic_proof_claimable") is not False:
        raise FindingAccuracyLedgerFailure("verdict_contradiction", "report.forensic_proof_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="ledger_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"signatures_total", "adjudications_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "signatures_not_run",
                    "signatures_unknown",
                    "findings_contradiction_capped",
                    "findings_unadjudicated",
                    "findings_unknown",
                    "adjudications_unadjudicated",
                    "adjudications_unknown",
                    "accuracy_weak_history",
                    "accuracy_degraded",
                    "accuracy_unknown",
                    "signature_violations_count",
                    "finding_violations_count",
                    "adjudication_violations_count",
                    "accuracy_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "ghost_records_count",
                    "unknown_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "signature_violations",
                    "finding_violations",
                    "adjudication_violations",
                    "accuracy_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                    "reasons",
                }
            ),
        )
    except VerdictShapeViolation as exc:
        raise FindingAccuracyLedgerFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise FindingAccuracyLedgerFailure("type_error", "source must be a mapping")
        rederived = evaluate_finding_accuracy_ledger(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise FindingAccuracyLedgerFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise FindingAccuracyLedgerFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_fal_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal/shape (and re-derive if source provided), then emit typed KG triples."""
    vinfo = verify_report_seal_and_rederive(report, source=source)
    run_id = report["ledger_run_id"]
    subj = f"fal_run:{run_id}"
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "fal:verdict", "object": report["verdict"], "absence_claimable": False},
        {"subject": subj, "predicate": "fal:ledger_phase", "object": report["ledger_phase"], "absence_claimable": False},
        {"subject": subj, "predicate": "fal:report_seal", "object": vinfo["report_seal"], "absence_claimable": False},
        {"subject": subj, "predicate": "fal:verification_mode", "object": vinfo["verification_mode"], "absence_claimable": False},
        {"subject": subj, "predicate": "fal:absence_claimable", "object": False, "absence_claimable": False},
        {"subject": subj, "predicate": "fal:forensic_proof_claimable", "object": False, "absence_claimable": False},
    ]
    for ck, cv in sorted(report["counts"].items()):
        triples.append({"subject": subj, "predicate": f"fal:count_{ck}", "object": cv, "absence_claimable": False})
    return {
        "schema": KG_SCHEMA,
        "ledger_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "ledger_phase": report["ledger_phase"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "report_seal": vinfo["report_seal"],
        "counts": dict(report["counts"]),
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "report_seal": vinfo["report_seal"],
        "findings_verified": report["counts"]["findings_verified"],
        "findings_contradiction_capped": report["counts"]["findings_contradiction_capped"],
        "adjudications_false_positive": report["counts"]["adjudications_false_positive"],
        "adjudications_known_miss": report["counts"]["adjudications_known_miss"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "policy_compile",
        "ledger_run_id": report["ledger_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "forensic_proof_claimable": False,
        "report_seal": vinfo["report_seal"],
        "policy_seal": report["policy_seal"],
        "accuracy_degraded": report["counts"]["accuracy_degraded"],
        "accuracy_weak_history": report["counts"]["accuracy_weak_history"],
        "findings_unadjudicated": report["counts"]["findings_unadjudicated"],
    }
