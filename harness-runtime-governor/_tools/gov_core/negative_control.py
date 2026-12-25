"""Pure-stdlib negative-control evidence core (Principle 8: certification must be able to fail).

Original stdlib implementation (no new dependencies, zero live network):
- No evidence claim is verified unless a paired negative control — a case that
  should fail for a declared failure class — actually fails for that exact reason
  under the same checker (id + version) and target binding.
- Verdict is always re-derived from sealed fields, never trusted from caller-supplied
  ``verified`` / ``complete`` / ``verdict`` fields.
- Any passing control blocks the claim outright (no majority vote across controls).
- Wrong failure class, crash, timeout, infra error, non-discriminating control
  (identical content/hash to positive, empty/malformed, mismatched binding, stale/
  future/pre-checker-change timestamp, reused across claims), truncated output, or
  binary/non-UTF-8 output yields ``inconclusive`` (never ``verified``).
- Missing/empty/null controls yield ``incomplete`` (never ``verified``/``complete``).
  Confidence 1.0, exit status 0, or a model verdict ``"pass"`` never substitutes.
- There is no waiver path to ``verified``: an explicit strict-bool waiver with
  recorded reason may only downgrade a non-blocked claim to ``declared_unverified``.
- Policy knobs are floored/bounded and unknown keys fail closed; no policy flip or
  caller-moved timestamp may turn an uncontrolled or wrong-reason bundle verified.
- Manifests and captured outputs are parsed strictly as inert data (never executed).
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
import hmac
import json
import math
from pathlib import Path
import re
from typing import Any

from .budget_ledger import _HEX64_RX, _reject_json_constant, _strict_json_canonical
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_text, utc_now_iso

NEGATIVE_CONTROL_SCHEMA = "gov_core.negative_control_bundle/1"
NEGATIVE_CONTROL_MANIFEST_SCHEMA = "gov_core.negative_control_manifest/1"
NEGATIVE_CONTROL_REPORT_SCHEMA = "gov_core.negative_control_pipeline_report/1"
NEGATIVE_CONTROL_FACET_SCHEMA = "gov_core.negative_control/1"

MIN_CONTROLS_FLOOR = 1
MAX_CONTROLS_LIMIT = 100
MIN_FRESHNESS_TTL_SECONDS = 1
DEFAULT_FRESHNESS_TTL_SECONDS = 86_400
MAX_FRESHNESS_TTL_SECONDS = 30 * 86_400
DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024
MAX_OUTPUT_BYTES_LIMIT = 16 * 1024 * 1024
MAX_CLAIMS = 1_000
MAX_TEXT_BYTES = 2_048

VALID_VERDICTS = frozenset({"verified", "blocked", "not_verified", "inconclusive", "incomplete", "declared_unverified"})
VALID_OUTCOMES = frozenset({"pass", "fail", "crash", "timeout", "infra_error", "error", "unknown"})
INFRA_ERROR_OUTCOMES = frozenset({"crash", "timeout", "infra_error", "error"})
VALID_TRUST_CLASSES = frozenset({"trusted_declared", "untrusted", "unknown"})
VALID_MUTATION_KINDS = frozenset({"declared_mutation", "known_bad_variant", "boundary_violation", "injected_defect"})
NON_DISCRIMINATING_MUTATION_KINDS = frozenset({"malformed", "empty", "unrelated", "nop"})

TRUST_RANK: dict[str, int] = {
    "unknown": 0,
    "untrusted": 1,
    "trusted_declared": 2,
}

NEGATIVE_CONTROL_LIMITATIONS: tuple[str, ...] = (
    "Control quality is declared (mutation dimension and distinct input/output hashes), not judged semantically.",
    "Unkeyed SHA-256 seals (ncb:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation against forged outputs.",
    "A discriminating negative control proves the checker can fail on that declared failure class, not that the claim is universally true (absence_claimable is always false).",
    "Manifests and captured outputs are parsed strictly as inert data and never executed; manifests may never name, load, or execute code.",
    "Policy floors (min_controls >= 1, require_control=true, match_failure_class='exact', bounded TTL, unknown policy keys blocked) and the waiver ceiling (declared_unverified max, never verified) cannot be weakened.",
)

_SEAL_RX = re.compile(r"^ncb:[0-9a-f]{64}$")
_ISO_UTC_RX = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

_ALLOWED_MANIFEST_KEYS = frozenset({"schema", "case_id", "label", "policy", "claims"})
_ALLOWED_POLICY_KEYS = frozenset({
    "min_controls",
    "require_control",
    "match_failure_class",
    "freshness_ttl_seconds",
    "max_output_bytes",
    "require_provenance",
})
_ALLOWED_CLAIM_BUNDLE_KEYS = frozenset({
    "schema",
    "claim_id",
    "subject_label",
    "assertion",
    "checker",
    "target_binding",
    "positive",
    "negative_controls",
    "confidence",
    "exit_status",
    "model_verdict",
    "waiver",
    "policy",
    "verified",
    "complete",
    "verdict",
    "bundle_seal",
})
_ALLOWED_CHECKER_KEYS = frozenset({"checker_id", "checker_version", "updated_at_utc"})
_ALLOWED_TARGET_BINDING_KEYS = frozenset({"target_id", "target_sha256", "target_kind"})
_ALLOWED_POSITIVE_KEYS = frozenset({
    "case_id",
    "input_data",
    "input_sha256",
    "input_summary",
    "expected_outcome",
    "observed_outcome",
    "output",
    "output_bytes_b64",
    "output_sha256",
    "captured_at_utc",
    "provenance",
    "checker_id",
    "checker_version",
    "subject_label",
    "target_sha256",
    "truncated",
    "exit_status",
})
_ALLOWED_CONTROL_KEYS = frozenset({
    "control_id",
    "claim_id",
    "subject_label",
    "target_sha256",
    "checker_id",
    "checker_version",
    "mutation_dimension",
    "mutation_kind",
    "malformed_input",
    "input_data",
    "input_sha256",
    "input_summary",
    "expected_outcome",
    "declared_failure_class",
    "observed_outcome",
    "observed_failure_class",
    "output",
    "output_bytes_b64",
    "output_sha256",
    "captured_at_utc",
    "provenance",
    "truncated",
    "exit_status",
})
_ALLOWED_PROVENANCE_KEYS = frozenset({"source_id", "source_kind", "receipt_id", "capture_id", "trust_class"})
_ALLOWED_WAIVER_KEYS = frozenset({"waived", "reason", "approved_by"})

DEFAULT_POLICY: dict[str, Any] = {
    "min_controls": MIN_CONTROLS_FLOOR,
    "require_control": True,
    "match_failure_class": "exact",
    "freshness_ttl_seconds": DEFAULT_FRESHNESS_TTL_SECONDS,
    "max_output_bytes": DEFAULT_MAX_OUTPUT_BYTES,
    "require_provenance": True,
}


def _fail(kind: str, reason: str, *, operation: str = "negative_control", check: str | None = None) -> TargetFailure:
    return TargetFailure(kind, reason, operation=operation, format="negative_control", integrity_check=check)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _fail("conflict", f"Duplicate JSON key {key!r} rejected (fail closed)", operation="strict_read_negative_control_json")
        out[key] = value
    return out


def strict_read_negative_control_json(path: str | Path, max_bytes: int, *, operation: str = "strict_read_negative_control_json") -> Any:
    """Read bounded JSON strictly refusing NaN/Infinity/-Infinity and duplicate keys."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_duplicate_json_keys)
    except json.JSONDecodeError as exc:
        raise _fail("malformed", f"Invalid JSON in {Path(path).name}: {exc}", operation=operation) from exc


def _reject_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise _fail("malformed", f"Unknown key(s) in {context}: {unknown}")


def _require_strict_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise _fail("malformed", f"Field {field_name!r} must be an exact boolean (true/false), got {type(value).__name__}: {value!r}")
    return value


def _require_bounded_int(value: Any, *, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail("malformed", f"Field {field_name!r} must be an exact integer, got {type(value).__name__}: {value!r}")
    if value < minimum or value > maximum:
        raise _fail("malformed", f"Field {field_name!r} must be in [{minimum}, {maximum}], got {value}")
    return value


def _validate_confidence(value: Any, *, field_name: str = "confidence") -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail("malformed", f"Field {field_name!r} must be a finite number in [0.0, 1.0], got {type(value).__name__}: {value!r}")
    fval = float(value)
    if not math.isfinite(fval) or fval < 0.0 or fval > 1.0:
        raise _fail("malformed", f"Field {field_name!r} must be finite and in [0.0, 1.0], got {value!r}")
    return fval


def _validate_id(value: Any, *, field_name: str) -> str | None:
    """Validate optional/required ID; reject non-strings and leading/trailing whitespace."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string, got {type(value).__name__}")
    if not value:
        return None
    if value != value.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {value!r}")
    if len(value.encode("utf-8")) > 256:
        raise _fail("malformed", f"Field {field_name!r} exceeds maximum length")
    return value


def _canonical_id(ident: str) -> str:
    return re.sub(r"\s+", " ", ident).casefold()


def _validate_non_empty_text(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string, got {type(value).__name__}")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned.encode("utf-8")) > MAX_TEXT_BYTES:
        raise _fail("truncated", f"Field {field_name!r} exceeds {MAX_TEXT_BYTES} bytes")
    return cleaned


def _validate_hex64(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a 64-hex sha256 string or null")
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _HEX64_RX.match(cleaned):
        raise _fail("malformed", f"Field {field_name!r} must be a 64-hex sha256 digest, got {value!r}")
    return cleaned


def _parse_iso_utc(raw: Any, *, field_name: str) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 UTC string or null, got {type(raw).__name__}")
    text = raw.strip()
    if not text:
        return None
    if not _ISO_UTC_RX.match(text):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 timestamp with timezone, got {raw!r}")
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise _fail("malformed", f"Invalid calendar date/time in {field_name!r}: {raw!r}") from exc
    if dt.tzinfo is None:
        raise _fail("malformed", f"Field {field_name!r} requires explicit timezone")
    return dt.astimezone(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_policy(raw_policy: Any, *, field_name: str = "policy") -> dict[str, Any]:
    """Validate and floor/bound policy knobs; unknown keys and weakening flips fail closed."""
    if raw_policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw_policy, Mapping):
        raise _fail("malformed", f"Field {field_name!r} must be an object")
    _reject_unknown_keys(raw_policy, _ALLOWED_POLICY_KEYS, context=field_name)

    min_controls = DEFAULT_POLICY["min_controls"]
    if "min_controls" in raw_policy:
        min_controls = _require_bounded_int(
            raw_policy["min_controls"],
            field_name=f"{field_name}.min_controls",
            minimum=MIN_CONTROLS_FLOOR,
            maximum=MAX_CONTROLS_LIMIT,
        )

    require_control = DEFAULT_POLICY["require_control"]
    if "require_control" in raw_policy:
        req_val = _require_strict_bool(raw_policy["require_control"], field_name=f"{field_name}.require_control")
        if not req_val:
            raise _fail("malformed", f"Policy floor violation: {field_name}.require_control cannot be false")
        require_control = True

    match_mode = DEFAULT_POLICY["match_failure_class"]
    if "match_failure_class" in raw_policy:
        raw_mode = raw_policy["match_failure_class"]
        if not isinstance(raw_mode, str) or raw_mode != "exact":
            raise _fail(
                "malformed",
                f"Policy floor violation: {field_name}.match_failure_class must be 'exact', got {raw_mode!r}",
            )
        match_mode = "exact"

    freshness_ttl = DEFAULT_POLICY["freshness_ttl_seconds"]
    if "freshness_ttl_seconds" in raw_policy:
        freshness_ttl = _require_bounded_int(
            raw_policy["freshness_ttl_seconds"],
            field_name=f"{field_name}.freshness_ttl_seconds",
            minimum=MIN_FRESHNESS_TTL_SECONDS,
            maximum=MAX_FRESHNESS_TTL_SECONDS,
        )

    max_output_bytes = DEFAULT_POLICY["max_output_bytes"]
    if "max_output_bytes" in raw_policy:
        max_output_bytes = _require_bounded_int(
            raw_policy["max_output_bytes"],
            field_name=f"{field_name}.max_output_bytes",
            minimum=1,
            maximum=MAX_OUTPUT_BYTES_LIMIT,
        )

    require_provenance = DEFAULT_POLICY["require_provenance"]
    if "require_provenance" in raw_policy:
        prov_val = _require_strict_bool(raw_policy["require_provenance"], field_name=f"{field_name}.require_provenance")
        if not prov_val:
            raise _fail("malformed", f"Policy floor violation: {field_name}.require_provenance cannot be false")
        require_provenance = True

    return {
        "min_controls": min_controls,
        "require_control": require_control,
        "match_failure_class": match_mode,
        "freshness_ttl_seconds": freshness_ttl,
        "max_output_bytes": max_output_bytes,
        "require_provenance": require_provenance,
    }


def _merge_stricter_policy(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "min_controls": max(int(base["min_controls"]), int(override["min_controls"])),
        "require_control": True,
        "match_failure_class": "exact",
        "freshness_ttl_seconds": min(int(base["freshness_ttl_seconds"]), int(override["freshness_ttl_seconds"])),
        "max_output_bytes": min(int(base["max_output_bytes"]), int(override["max_output_bytes"])),
        "require_provenance": True,
    }


def _validate_waiver(raw_waiver: Any) -> dict[str, Any]:
    if raw_waiver is None:
        return {"waived": False, "reason": None, "approved_by": None}
    if not isinstance(raw_waiver, Mapping):
        raise _fail("malformed", "Field 'waiver' must be an object or null")
    _reject_unknown_keys(raw_waiver, _ALLOWED_WAIVER_KEYS, context="waiver")
    if "waived" not in raw_waiver:
        raise _fail("malformed", "Field 'waiver.waived' is required when waiver object is present")
    waived = _require_strict_bool(raw_waiver["waived"], field_name="waiver.waived")
    reason = _validate_non_empty_text(raw_waiver.get("reason"), field_name="waiver.reason")
    approved_by = _validate_non_empty_text(raw_waiver.get("approved_by"), field_name="waiver.approved_by")
    if waived and not reason:
        raise _fail("malformed", "Waiver with waived=true requires a non-empty 'reason'")
    return {"waived": waived, "reason": reason, "approved_by": approved_by}


def _validate_provenance(raw_prov: Any, *, context: str) -> dict[str, Any] | None:
    if raw_prov is None:
        return None
    if not isinstance(raw_prov, Mapping):
        raise _fail("malformed", f"Field '{context}.provenance' must be an object or null")
    _reject_unknown_keys(raw_prov, _ALLOWED_PROVENANCE_KEYS, context=f"{context}.provenance")
    source_id = _validate_non_empty_text(raw_prov.get("source_id"), field_name=f"{context}.provenance.source_id")
    source_kind = _validate_non_empty_text(raw_prov.get("source_kind"), field_name=f"{context}.provenance.source_kind")
    receipt_id = _validate_non_empty_text(raw_prov.get("receipt_id"), field_name=f"{context}.provenance.receipt_id")
    capture_id = _validate_non_empty_text(raw_prov.get("capture_id"), field_name=f"{context}.provenance.capture_id")
    raw_trust = raw_prov.get("trust_class")
    if raw_trust is None:
        trust_class = "unknown"
    elif isinstance(raw_trust, str) and raw_trust in VALID_TRUST_CLASSES:
        trust_class = raw_trust
    else:
        raise _fail("malformed", f"Invalid trust_class at {context}.provenance.trust_class: {raw_trust!r}")
    return {
        "source_id": source_id,
        "source_kind": source_kind,
        "receipt_id": receipt_id,
        "capture_id": capture_id,
        "trust_class": trust_class,
    }


def _inspect_input_digest(case: Mapping[str, Any], *, context: str) -> tuple[str | None, bool]:
    has_data = "input_data" in case and case["input_data"] is not None
    declared_sha = _validate_hex64(case.get("input_sha256"), field_name=f"{context}.input_sha256")
    is_empty = False
    computed_sha: str | None = None
    if has_data:
        val = case["input_data"]
        if isinstance(val, str) and not val.strip():
            is_empty = True
        elif isinstance(val, (list, dict)) and len(val) == 0:
            is_empty = True
        computed_sha = sha256_hex(_strict_json_canonical(val))
        if declared_sha is not None and not hmac.compare_digest(declared_sha, computed_sha):
            raise _fail("integrity", f"{context}.input_sha256 does not match input_data digest", check="input_sha256")
        return computed_sha, is_empty
    return declared_sha, False


def _inspect_capture_output(
    case: Mapping[str, Any],
    *,
    max_output_bytes: int,
    context: str,
) -> dict[str, Any]:
    has_text = "output" in case and case["output"] is not None
    has_b64 = "output_bytes_b64" in case and case["output_bytes_b64"] is not None
    if has_text and has_b64:
        raise _fail("malformed", f"{context} must not specify both 'output' and 'output_bytes_b64'")

    declared_sha = _validate_hex64(case.get("output_sha256"), field_name=f"{context}.output_sha256")
    declared_truncated = False
    if "truncated" in case and case["truncated"] is not None:
        declared_truncated = _require_strict_bool(case["truncated"], field_name=f"{context}.truncated")

    raw_bytes: bytes | None = None
    is_binary_or_non_utf8 = False
    if has_text:
        out_text = case["output"]
        if not isinstance(out_text, str):
            raise _fail("malformed", f"Field '{context}.output' must be a string or null, got {type(out_text).__name__}")
        raw_bytes = out_text.encode("utf-8")
        if "\x00" in out_text:
            is_binary_or_non_utf8 = True
    elif has_b64:
        b64_val = case["output_bytes_b64"]
        if not isinstance(b64_val, str):
            raise _fail("malformed", f"Field '{context}.output_bytes_b64' must be a base64 string")
        try:
            raw_bytes = base64.b64decode(b64_val.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
            raise _fail("malformed", f"Invalid base64 in {context}.output_bytes_b64: {exc}") from exc
        if b"\x00" in raw_bytes:
            is_binary_or_non_utf8 = True
        else:
            try:
                raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                is_binary_or_non_utf8 = True

    actual_sha: str | None = None
    byte_len: int | None = None
    is_truncated = declared_truncated
    is_empty = False
    if raw_bytes is not None:
        byte_len = len(raw_bytes)
        actual_sha = sha256_hex(raw_bytes)
        if declared_sha is not None and not hmac.compare_digest(declared_sha, actual_sha):
            raise _fail("integrity", f"{context}.output_sha256 does not match captured output bytes", check="output_sha256")
        if byte_len > max_output_bytes:
            is_truncated = True
        if byte_len == 0:
            is_empty = True
        elif not is_binary_or_non_utf8 and not raw_bytes.decode("utf-8").strip():
            is_empty = True

    effective_sha = actual_sha if actual_sha is not None else declared_sha
    return {
        "has_content": raw_bytes is not None,
        "output_sha256": effective_sha,
        "byte_length": byte_len,
        "is_truncated": is_truncated,
        "is_binary_or_non_utf8": is_binary_or_non_utf8,
        "is_empty": is_empty,
    }


def _seal_payload(bundle: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in bundle.items() if k != "bundle_seal"}


def compute_claim_bundle_seal(bundle: Mapping[str, Any]) -> str:
    """Compute canonical unkeyed SHA-256 ``ncb:`` seal over all claim bundle fields."""
    if not isinstance(bundle, Mapping):
        raise _fail("malformed", "Claim bundle must be a JSON object")
    _reject_unknown_keys(bundle, _ALLOWED_CLAIM_BUNDLE_KEYS, context="claim_bundle")
    return "ncb:" + sha256_hex(_strict_json_canonical(_seal_payload(bundle)))


def _control_fingerprint(ctrl_res: Mapping[str, Any]) -> str | None:
    out_sha = ctrl_res.get("output_sha256")
    in_sha = ctrl_res.get("input_sha256")
    fc = ctrl_res.get("declared_failure_class")
    if not out_sha and not in_sha:
        return None
    return sha256_hex(_strict_json_canonical({"o": out_sha, "i": in_sha, "f": fc}))


def _validate_outcome(raw: Any, *, field_name: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string or null, got {type(raw).__name__}")
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_OUTCOMES:
        raise _fail("malformed", f"Field {field_name!r} must be one of {sorted(VALID_OUTCOMES)}, got {raw!r}")
    return cleaned


def _validate_exit_status(raw: Any, *, field_name: str) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise _fail("malformed", f"Field {field_name!r} must be an exact integer or null, got {type(raw).__name__}: {raw!r}")
    return raw


def evaluate_claim_bundle(
    bundle: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    now_utc: str | None = None,
    require_seal: bool = False,
    expected_claim_id: str | None = None,
    expected_target_sha256: str | None = None,
) -> dict[str, Any]:
    """Evaluate a claim bundle and re-derive its verdict strictly from sealed fields."""
    req_seal = _require_strict_bool(require_seal, field_name="require_seal")
    if not isinstance(bundle, Mapping):
        raise _fail("malformed", "Claim bundle must be a JSON object")
    _reject_unknown_keys(bundle, _ALLOWED_CLAIM_BUNDLE_KEYS, context="claim_bundle")

    raw_schema = bundle.get("schema")
    if raw_schema is not None and raw_schema != NEGATIVE_CONTROL_SCHEMA:
        raise _fail("malformed", f"Claim bundle schema must be {NEGATIVE_CONTROL_SCHEMA!r}, got {raw_schema!r}")

    eff_policy = validate_policy(policy, field_name="policy")
    if "policy" in bundle and bundle["policy"] is not None:
        bundle_policy = validate_policy(bundle["policy"], field_name="claim_bundle.policy")
        eff_policy = _merge_stricter_policy(eff_policy, bundle_policy)
    ttl_s = int(eff_policy["freshness_ttl_seconds"])
    max_out_bytes = int(eff_policy["max_output_bytes"])
    min_controls = int(eff_policy["min_controls"])

    eval_dt = _parse_iso_utc(now_utc, field_name="now_utc") if now_utc is not None else _parse_iso_utc(utc_now_iso(), field_name="now_utc")
    assert eval_dt is not None

    # Seal verification (when required or supplied)
    declared_seal = bundle.get("bundle_seal")
    computed_seal = compute_claim_bundle_seal(bundle)
    if declared_seal is None:
        if req_seal:
            raise _fail("integrity", "Missing required bundle_seal (ncb:...)", check="bundle_seal_missing")
        seal_verified = False
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise _fail("malformed", "Field 'bundle_seal' must match 'ncb:<64 hex>'")
        if not hmac.compare_digest(declared_seal.strip().lower(), computed_seal):
            raise _fail("integrity", "Claim bundle seal mismatch (post-seal edit or forged seal)", check="bundle_seal")
        seal_verified = True

    # Validate caller-supplied claim verdict flags (type check now, equality check after re-derivation)
    supplied_verified: bool | None = None
    if "verified" in bundle and bundle["verified"] is not None:
        supplied_verified = _require_strict_bool(bundle["verified"], field_name="verified")
    supplied_complete: bool | None = None
    if "complete" in bundle and bundle["complete"] is not None:
        supplied_complete = _require_strict_bool(bundle["complete"], field_name="complete")
    supplied_verdict: str | None = None
    if "verdict" in bundle and bundle["verdict"] is not None:
        rv = bundle["verdict"]
        if not isinstance(rv, str) or rv not in VALID_VERDICTS:
            raise _fail("malformed", f"Field 'verdict' must be one of {sorted(VALID_VERDICTS)}, got {rv!r}")
        supplied_verdict = rv

    # Validate top-level claim metadata & non-substitutable hints
    claim_id = _validate_id(bundle.get("claim_id"), field_name="claim_id")
    subject_label = _validate_non_empty_text(bundle.get("subject_label"), field_name="subject_label")
    assertion = _validate_non_empty_text(bundle.get("assertion"), field_name="assertion")
    confidence = _validate_confidence(bundle.get("confidence"), field_name="confidence")
    exit_status = _validate_exit_status(bundle.get("exit_status"), field_name="exit_status")
    model_verdict = _validate_non_empty_text(bundle.get("model_verdict"), field_name="model_verdict")
    waiver = _validate_waiver(bundle.get("waiver"))

    # Validate checker
    raw_checker = bundle.get("checker")
    checker_id: str | None = None
    checker_version: str | None = None
    checker_updated_dt: datetime | None = None
    if raw_checker is not None:
        if not isinstance(raw_checker, Mapping):
            raise _fail("malformed", "Field 'checker' must be an object or null")
        _reject_unknown_keys(raw_checker, _ALLOWED_CHECKER_KEYS, context="checker")
        checker_id = _validate_id(raw_checker.get("checker_id"), field_name="checker.checker_id")
        checker_version = _validate_id(raw_checker.get("checker_version"), field_name="checker.checker_version")
        checker_updated_dt = _parse_iso_utc(raw_checker.get("updated_at_utc"), field_name="checker.updated_at_utc")

    # Validate target binding
    raw_target = bundle.get("target_binding")
    target_id: str | None = None
    target_sha256: str | None = None
    target_kind: str | None = None
    if raw_target is not None:
        if not isinstance(raw_target, Mapping):
            raise _fail("malformed", "Field 'target_binding' must be an object or null")
        _reject_unknown_keys(raw_target, _ALLOWED_TARGET_BINDING_KEYS, context="target_binding")
        target_id = _validate_id(raw_target.get("target_id"), field_name="target_binding.target_id")
        target_sha256 = _validate_hex64(raw_target.get("target_sha256"), field_name="target_binding.target_sha256")
        target_kind = _validate_non_empty_text(raw_target.get("target_kind"), field_name="target_binding.target_kind")

    # Replay checks against caller expectations
    if expected_claim_id is not None and claim_id != expected_claim_id:
        raise _fail("integrity", f"Claim bundle claim_id {claim_id!r} does not match expected {expected_claim_id!r}", check="claim_replay")
    if expected_target_sha256 is not None and target_sha256 != expected_target_sha256.strip().lower():
        raise _fail("integrity", "Claim bundle target_sha256 does not match expected target binding", check="target_replay")

    incomplete_reasons: list[str] = []
    inconclusive_reasons: list[str] = []
    blocked_reasons: list[str] = []
    not_verified_reasons: list[str] = []
    truncated_any = False
    binary_or_non_utf8_count = 0
    captures_for_provenance: list[dict[str, Any]] = []

    if not claim_id:
        incomplete_reasons.append("missing_claim_id")
    if not subject_label:
        incomplete_reasons.append("missing_subject_label")
    if not assertion:
        incomplete_reasons.append("missing_assertion")
    if not checker_id:
        incomplete_reasons.append("missing_checker_id")
    if not checker_version:
        incomplete_reasons.append("missing_checker_version")
    if not target_sha256:
        incomplete_reasons.append("missing_target_sha256")

    # Evaluate positive case
    pos_summary: dict[str, Any] = {
        "case_id": None,
        "expected_outcome": None,
        "observed_outcome": None,
        "input_sha256": None,
        "output_sha256": None,
        "captured_at_utc": None,
        "provenance": None,
        "truncated": False,
        "binary_or_non_utf8": False,
    }
    pos_dt: datetime | None = None
    raw_pos = bundle.get("positive")
    if raw_pos is None:
        incomplete_reasons.append("missing_positive")
    else:
        if not isinstance(raw_pos, Mapping):
            raise _fail("malformed", "Field 'positive' must be an object or null")
        _reject_unknown_keys(raw_pos, _ALLOWED_POSITIVE_KEYS, context="positive")
        pos_case_id = _validate_id(raw_pos.get("case_id"), field_name="positive.case_id")
        pos_expected = _validate_outcome(raw_pos.get("expected_outcome"), field_name="positive.expected_outcome")
        pos_observed = _validate_outcome(raw_pos.get("observed_outcome"), field_name="positive.observed_outcome")
        pos_in_sha, _pos_in_empty = _inspect_input_digest(raw_pos, context="positive")
        pos_out = _inspect_capture_output(raw_pos, max_output_bytes=max_out_bytes, context="positive")
        pos_dt = _parse_iso_utc(raw_pos.get("captured_at_utc"), field_name="positive.captured_at_utc")
        pos_prov = _validate_provenance(raw_pos.get("provenance"), context="positive")
        _validate_exit_status(raw_pos.get("exit_status"), field_name="positive.exit_status")

        pos_checker_id = _validate_id(raw_pos.get("checker_id"), field_name="positive.checker_id")
        pos_checker_ver = _validate_id(raw_pos.get("checker_version"), field_name="positive.checker_version")
        pos_subject = _validate_non_empty_text(raw_pos.get("subject_label"), field_name="positive.subject_label")
        pos_target = _validate_hex64(raw_pos.get("target_sha256"), field_name="positive.target_sha256")

        if pos_expected is None:
            incomplete_reasons.append("positive_missing_expected_outcome")
        elif pos_expected != "pass":
            inconclusive_reasons.append("positive_expected_outcome_not_pass")

        if pos_observed is None:
            incomplete_reasons.append("positive_missing_observed_outcome")
        elif pos_observed == "fail":
            not_verified_reasons.append("positive_failed")
        elif pos_observed in INFRA_ERROR_OUTCOMES or pos_observed == "unknown":
            inconclusive_reasons.append(f"positive_{pos_observed}")

        if not pos_out["output_sha256"]:
            incomplete_reasons.append("positive_missing_output_sha256")
        elif pos_out["is_empty"]:
            inconclusive_reasons.append("positive_empty_output")
        if pos_out["is_truncated"]:
            truncated_any = True
            inconclusive_reasons.append("positive_truncated_output")
        if pos_out["is_binary_or_non_utf8"]:
            binary_or_non_utf8_count += 1
            inconclusive_reasons.append("positive_binary_or_non_utf8_output")

        if pos_dt is None:
            incomplete_reasons.append("positive_missing_captured_at_utc")
        else:
            if checker_updated_dt is not None and pos_dt < checker_updated_dt:
                inconclusive_reasons.append("positive_captured_before_checker_change")
            if pos_dt > eval_dt:
                inconclusive_reasons.append("positive_future_timestamp")
            elif (eval_dt - pos_dt).total_seconds() > ttl_s:
                inconclusive_reasons.append("stale_positive")

        if pos_prov is None or not pos_prov["source_id"]:
            incomplete_reasons.append("positive_missing_provenance")

        if pos_checker_id is not None and checker_id is not None and pos_checker_id != checker_id:
            inconclusive_reasons.append("positive_checker_id_mismatch")
        if pos_checker_ver is not None and checker_version is not None and pos_checker_ver != checker_version:
            inconclusive_reasons.append("positive_checker_version_mismatch")
        if pos_subject is not None and subject_label is not None and pos_subject != subject_label:
            inconclusive_reasons.append("positive_subject_mismatch")
        if pos_target is not None and target_sha256 is not None and pos_target != target_sha256:
            inconclusive_reasons.append("positive_target_mismatch")

        pos_summary = {
            "case_id": pos_case_id,
            "expected_outcome": pos_expected,
            "observed_outcome": pos_observed,
            "input_sha256": pos_in_sha,
            "output_sha256": pos_out["output_sha256"],
            "captured_at_utc": _format_iso_utc(pos_dt) if pos_dt is not None else None,
            "provenance": pos_prov,
            "truncated": pos_out["is_truncated"],
            "binary_or_non_utf8": pos_out["is_binary_or_non_utf8"],
        }
        if pos_out["output_sha256"] and pos_prov is not None:
            captures_for_provenance.append({
                "claim_id": claim_id,
                "role": "positive",
                "case_id": pos_case_id or "positive",
                "output_sha256": pos_out["output_sha256"],
                "source_id": pos_prov["source_id"],
                "trust_class": pos_prov["trust_class"],
            })

    # Evaluate negative controls
    raw_controls = bundle.get("negative_controls")
    control_results: list[dict[str, Any]] = []
    if raw_controls is None:
        incomplete_reasons.append("missing_negative_controls")
    elif not isinstance(raw_controls, list):
        raise _fail("malformed", "Field 'negative_controls' must be a list or null")
    elif len(raw_controls) == 0:
        incomplete_reasons.append("empty_negative_controls")
    else:
        if len(raw_controls) > MAX_CONTROLS_LIMIT:
            raise _fail("malformed", f"negative_controls count {len(raw_controls)} exceeds MAX_CONTROLS_LIMIT={MAX_CONTROLS_LIMIT}")
        seen_ctrl_canon: dict[str, str] = {}
        for idx, raw_ctrl in enumerate(raw_controls):
            ctx = f"negative_controls[{idx}]"
            if raw_ctrl is None:
                incomplete_reasons.append(f"null_control_at_{idx}")
                control_results.append({
                    "control_id": None,
                    "verdict": "incomplete",
                    "reasons": ["null_control"],
                    "declared_failure_class": None,
                    "observed_failure_class": None,
                    "observed_outcome": None,
                    "input_sha256": None,
                    "output_sha256": None,
                    "fingerprint": None,
                    "provenance": None,
                    "truncated": False,
                    "binary_or_non_utf8": False,
                })
                continue
            if not isinstance(raw_ctrl, Mapping):
                raise _fail("malformed", f"{ctx} must be an object or null")
            _reject_unknown_keys(raw_ctrl, _ALLOWED_CONTROL_KEYS, context=ctx)

            ctrl_id = _validate_id(raw_ctrl.get("control_id"), field_name=f"{ctx}.control_id")
            if ctrl_id is not None:
                canon = _canonical_id(ctrl_id)
                if canon in seen_ctrl_canon:
                    raise _fail("conflict", f"Duplicate or near-duplicate control_id {ctrl_id!r} collides with {seen_ctrl_canon[canon]!r}")
                seen_ctrl_canon[canon] = ctrl_id

            ctrl_claim_id = _validate_id(raw_ctrl.get("claim_id"), field_name=f"{ctx}.claim_id")
            ctrl_subject = _validate_non_empty_text(raw_ctrl.get("subject_label"), field_name=f"{ctx}.subject_label")
            ctrl_target = _validate_hex64(raw_ctrl.get("target_sha256"), field_name=f"{ctx}.target_sha256")
            ctrl_checker_id = _validate_id(raw_ctrl.get("checker_id"), field_name=f"{ctx}.checker_id")
            ctrl_checker_ver = _validate_id(raw_ctrl.get("checker_version"), field_name=f"{ctx}.checker_version")
            mutation_dim = _validate_non_empty_text(raw_ctrl.get("mutation_dimension"), field_name=f"{ctx}.mutation_dimension")
            raw_mk = raw_ctrl.get("mutation_kind")
            mutation_kind: str | None = None
            if raw_mk is not None:
                if not isinstance(raw_mk, str):
                    raise _fail("malformed", f"Field '{ctx}.mutation_kind' must be a string or null")
                mk_clean = raw_mk.strip().lower()
                if mk_clean:
                    if mk_clean not in VALID_MUTATION_KINDS and mk_clean not in NON_DISCRIMINATING_MUTATION_KINDS:
                        raise _fail("malformed", f"Invalid mutation_kind at {ctx}.mutation_kind: {raw_mk!r}")
                    mutation_kind = mk_clean
            malformed_input = False
            if "malformed_input" in raw_ctrl and raw_ctrl["malformed_input"] is not None:
                malformed_input = _require_strict_bool(raw_ctrl["malformed_input"], field_name=f"{ctx}.malformed_input")

            ctrl_in_sha, ctrl_in_empty = _inspect_input_digest(raw_ctrl, context=ctx)
            ctrl_out = _inspect_capture_output(raw_ctrl, max_output_bytes=max_out_bytes, context=ctx)
            ctrl_expected = _validate_outcome(raw_ctrl.get("expected_outcome"), field_name=f"{ctx}.expected_outcome")
            ctrl_observed = _validate_outcome(raw_ctrl.get("observed_outcome"), field_name=f"{ctx}.observed_outcome")
            declared_fc = _validate_non_empty_text(raw_ctrl.get("declared_failure_class"), field_name=f"{ctx}.declared_failure_class")
            observed_fc = _validate_non_empty_text(raw_ctrl.get("observed_failure_class"), field_name=f"{ctx}.observed_failure_class")
            ctrl_dt = _parse_iso_utc(raw_ctrl.get("captured_at_utc"), field_name=f"{ctx}.captured_at_utc")
            ctrl_prov = _validate_provenance(raw_ctrl.get("provenance"), context=ctx)
            _validate_exit_status(raw_ctrl.get("exit_status"), field_name=f"{ctx}.exit_status")

            c_incomplete: list[str] = []
            c_inconclusive: list[str] = []
            c_blocked: list[str] = []

            if not ctrl_id:
                c_incomplete.append("control_missing_id")
            if ctrl_expected is None:
                c_incomplete.append("control_missing_expected_outcome")
            elif ctrl_expected != "fail":
                c_inconclusive.append("control_expected_outcome_not_fail")
            if not declared_fc:
                c_incomplete.append("control_missing_declared_failure_class")
            if ctrl_observed is None:
                c_incomplete.append("control_missing_observed_outcome")
            elif ctrl_observed == "pass":
                c_blocked.append("control_passed_checker_cannot_fail")
            elif ctrl_observed in INFRA_ERROR_OUTCOMES or ctrl_observed == "unknown":
                c_inconclusive.append(f"control_{ctrl_observed}")
            elif ctrl_observed == "fail":
                if not observed_fc:
                    c_inconclusive.append("missing_observed_failure_class")
                elif declared_fc and observed_fc != declared_fc:
                    c_inconclusive.append("wrong_failure_class")

            if not ctrl_out["output_sha256"]:
                c_incomplete.append("control_missing_output_sha256")
            elif ctrl_out["is_empty"]:
                c_inconclusive.append("control_empty_output")
            if ctrl_out["is_truncated"]:
                truncated_any = True
                c_inconclusive.append("control_truncated_output")
            if ctrl_out["is_binary_or_non_utf8"]:
                binary_or_non_utf8_count += 1
                c_inconclusive.append("control_binary_or_non_utf8_output")

            # Shape over label: identical content/hash to positive is NOT a discriminating control
            if ctrl_out["output_sha256"] and pos_summary["output_sha256"] and ctrl_out["output_sha256"] == pos_summary["output_sha256"]:
                c_inconclusive.append("control_identical_output_to_positive")
            if ctrl_in_sha and pos_summary["input_sha256"] and ctrl_in_sha == pos_summary["input_sha256"]:
                c_inconclusive.append("control_identical_input_to_positive")

            # Discriminating mutation checks
            if malformed_input:
                c_inconclusive.append("control_malformed_input")
            if ctrl_in_empty:
                c_inconclusive.append("control_empty_input")
            if mutation_kind in NON_DISCRIMINATING_MUTATION_KINDS:
                c_inconclusive.append(f"control_non_discriminating_kind_{mutation_kind}")
            if not mutation_dim:
                c_inconclusive.append("control_missing_mutation_dimension")

            # Binding checks (prevent replay across claims/subjects/targets/checkers/versions)
            if ctrl_claim_id is not None and claim_id is not None and ctrl_claim_id != claim_id:
                c_inconclusive.append("replayed_control_other_claim")
            if ctrl_subject is not None and subject_label is not None and ctrl_subject != subject_label:
                c_inconclusive.append("control_subject_mismatch")
            if ctrl_target is not None and target_sha256 is not None and ctrl_target != target_sha256:
                c_inconclusive.append("control_target_mismatch")
            if ctrl_checker_id is not None and checker_id is not None and ctrl_checker_id != checker_id:
                c_inconclusive.append("control_checker_id_mismatch")
            if ctrl_checker_ver is not None and checker_version is not None and ctrl_checker_ver != checker_version:
                c_inconclusive.append("control_checker_version_mismatch")

            # Temporal freshness checks (also defend against caller-moved as_of/now_utc)
            if ctrl_dt is None:
                c_incomplete.append("control_missing_captured_at_utc")
            else:
                if checker_updated_dt is not None and ctrl_dt < checker_updated_dt:
                    c_inconclusive.append("captured_before_checker_change")
                if ctrl_dt > eval_dt:
                    c_inconclusive.append("future_control_timestamp")
                elif (eval_dt - ctrl_dt).total_seconds() > ttl_s:
                    c_inconclusive.append("stale_control")
                if pos_dt is not None and abs((pos_dt - ctrl_dt).total_seconds()) > ttl_s:
                    c_inconclusive.append("control_positive_time_drift")

            if ctrl_prov is None or not ctrl_prov["source_id"]:
                c_incomplete.append("control_missing_provenance")

            if c_blocked:
                c_verdict = "blocked"
            elif c_incomplete:
                c_verdict = "incomplete"
            elif c_inconclusive:
                c_verdict = "inconclusive"
            else:
                c_verdict = "verified"

            blocked_reasons.extend(c_blocked)
            incomplete_reasons.extend(c_incomplete)
            inconclusive_reasons.extend(c_inconclusive)

            c_res = {
                "control_id": ctrl_id,
                "verdict": c_verdict,
                "reasons": c_blocked + c_incomplete + c_inconclusive,
                "declared_failure_class": declared_fc,
                "observed_failure_class": observed_fc,
                "observed_outcome": ctrl_observed,
                "mutation_dimension": mutation_dim,
                "mutation_kind": mutation_kind,
                "input_sha256": ctrl_in_sha,
                "output_sha256": ctrl_out["output_sha256"],
                "captured_at_utc": _format_iso_utc(ctrl_dt) if ctrl_dt is not None else None,
                "provenance": ctrl_prov,
                "truncated": ctrl_out["is_truncated"],
                "binary_or_non_utf8": ctrl_out["is_binary_or_non_utf8"],
            }
            c_res["fingerprint"] = _control_fingerprint(c_res)
            control_results.append(c_res)

            if ctrl_out["output_sha256"] and ctrl_prov is not None:
                captures_for_provenance.append({
                    "claim_id": claim_id,
                    "role": "negative_control",
                    "case_id": ctrl_id or f"control-{idx}",
                    "output_sha256": ctrl_out["output_sha256"],
                    "source_id": ctrl_prov["source_id"],
                    "trust_class": ctrl_prov["trust_class"],
                })

        if len(control_results) < min_controls:
            incomplete_reasons.append(f"insufficient_controls_{len(control_results)}_lt_{min_controls}")

    # Re-derive final verdict with strict precedence (never majority vote)
    if blocked_reasons:
        verdict = "blocked"
    elif not_verified_reasons:
        verdict = "not_verified"
    elif inconclusive_reasons:
        verdict = "inconclusive"
    elif incomplete_reasons:
        verdict = "incomplete"
    else:
        verdict = "verified"

    # Waiver ceiling: may ONLY downgrade a non-blocked, non-verified claim to declared_unverified
    if waiver["waived"] and verdict not in ("verified", "blocked"):
        verdict = "declared_unverified"

    derived_verified = verdict == "verified"
    derived_complete = verdict == "verified"

    # Forged-verdict re-derivation check (catches supplied verified:true even on re-sealed bundles)
    if supplied_verified is not None and supplied_verified != derived_verified:
        raise _fail(
            "integrity",
            f"Supplied verified={supplied_verified} contradicts re-derived verified={derived_verified} (verdict={verdict!r})",
            check="forged_verdict",
        )
    if supplied_complete is not None and supplied_complete != derived_complete:
        raise _fail(
            "integrity",
            f"Supplied complete={supplied_complete} contradicts re-derived complete={derived_complete} (verdict={verdict!r})",
            check="forged_verdict",
        )
    if supplied_verdict is not None and supplied_verdict != verdict:
        raise _fail(
            "integrity",
            f"Supplied verdict={supplied_verdict!r} contradicts re-derived verdict={verdict!r}",
            check="forged_verdict",
        )

    reasons = list(dict.fromkeys(blocked_reasons + not_verified_reasons + inconclusive_reasons + incomplete_reasons))
    return {
        "schema": NEGATIVE_CONTROL_SCHEMA,
        "claim_id": claim_id,
        "subject_label": subject_label,
        "assertion": assertion,
        "checker": {
            "checker_id": checker_id,
            "checker_version": checker_version,
            "updated_at_utc": _format_iso_utc(checker_updated_dt) if checker_updated_dt is not None else None,
        },
        "target_binding": {
            "target_id": target_id,
            "target_sha256": target_sha256,
            "target_kind": target_kind,
        },
        "verdict": verdict,
        "verified": derived_verified,
        "complete": derived_complete,
        "absence_claimable": False,
        "reasons": reasons,
        "confidence": confidence,
        "exit_status": exit_status,
        "model_verdict": model_verdict,
        "waiver": waiver,
        "policy": eff_policy,
        "positive": pos_summary,
        "control_count": len(control_results),
        "negative_controls": control_results,
        "truncated": truncated_any,
        "binary_or_non_utf8_count": binary_or_non_utf8_count,
        "bundle_seal": computed_seal,
        "seal_verified": seal_verified,
        "captures": captures_for_provenance,
    }


def verify_claim_bundle(
    bundle: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    now_utc: str | None = None,
    expected_claim_id: str | None = None,
    expected_target_sha256: str | None = None,
) -> dict[str, Any]:
    """Standalone verifier requiring valid ``ncb:`` seal and re-derived verdict match."""
    return evaluate_claim_bundle(
        bundle,
        policy=policy,
        now_utc=now_utc,
        require_seal=True,
        expected_claim_id=expected_claim_id,
        expected_target_sha256=expected_target_sha256,
    )


def run_checker_with_negative_controls(
    *,
    claim_id: str,
    subject_label: str,
    assertion: str,
    checker_id: str,
    checker_version: str,
    target_id: str,
    target_sha256: str,
    positive_input: Any,
    negative_specs: Sequence[Mapping[str, Any]],
    checker_fn: Callable[[Any], tuple[str, str | None, str]],
    captured_at_utc: str,
    source_id: str = "Source-Local-1",
    trust_class: str = "trusted_declared",
    policy: Mapping[str, Any] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Python library helper executing a caller-supplied checker callable and verifying controls.

    Never invoked from manifests (manifests are data-only and cannot name or load code).
    """

    def _invoke(inp: Any) -> tuple[str, str | None, str]:
        try:
            outcome, fc, out_text = checker_fn(inp)
            return str(outcome), (str(fc) if fc is not None else None), str(out_text)
        except Exception as exc:  # pragma: no cover - defensive crash capture
            return "crash", type(exc).__name__, f"checker exception: {type(exc).__name__}: {exc}"

    p_out, _p_fc, p_text = _invoke(positive_input)
    p_bytes = p_text.encode("utf-8")
    controls: list[dict[str, Any]] = []
    for idx, nspec in enumerate(negative_specs):
        c_out, c_fc, c_text = _invoke(nspec["input_data"])
        c_bytes = c_text.encode("utf-8")
        controls.append({
            "control_id": str(nspec.get("control_id") or f"{claim_id}-ctrl-{idx + 1}"),
            "claim_id": claim_id,
            "subject_label": subject_label,
            "target_sha256": target_sha256,
            "checker_id": checker_id,
            "checker_version": checker_version,
            "mutation_dimension": nspec.get("mutation_dimension"),
            "mutation_kind": nspec.get("mutation_kind", "declared_mutation"),
            "input_data": nspec["input_data"],
            "input_sha256": sha256_hex(_strict_json_canonical(nspec["input_data"])),
            "expected_outcome": "fail",
            "declared_failure_class": nspec.get("declared_failure_class"),
            "observed_outcome": c_out,
            "observed_failure_class": c_fc,
            "output": c_text,
            "output_sha256": sha256_hex(c_bytes),
            "captured_at_utc": str(nspec.get("captured_at_utc") or captured_at_utc),
            "provenance": {
                "source_id": str(nspec.get("source_id") or source_id),
                "source_kind": "library_capture",
                "trust_class": str(nspec.get("trust_class") or trust_class),
            },
        })

    bundle: dict[str, Any] = {
        "schema": NEGATIVE_CONTROL_SCHEMA,
        "claim_id": claim_id,
        "subject_label": subject_label,
        "assertion": assertion,
        "checker": {
            "checker_id": checker_id,
            "checker_version": checker_version,
        },
        "target_binding": {
            "target_id": target_id,
            "target_sha256": target_sha256,
            "target_kind": "artifact",
        },
        "positive": {
            "case_id": f"{claim_id}-pos",
            "input_data": positive_input,
            "input_sha256": sha256_hex(_strict_json_canonical(positive_input)),
            "expected_outcome": "pass",
            "observed_outcome": p_out,
            "output": p_text,
            "output_sha256": sha256_hex(p_bytes),
            "captured_at_utc": captured_at_utc,
            "provenance": {
                "source_id": source_id,
                "source_kind": "library_capture",
                "trust_class": trust_class,
            },
        },
        "negative_controls": controls,
    }
    bundle["bundle_seal"] = compute_claim_bundle_seal(bundle)
    return verify_claim_bundle(bundle, policy=policy, now_utc=now_utc)


def _compute_duplicate_output_groups(captures: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    by_sha: dict[str, list[dict[str, Any]]] = {}
    for cap in captures:
        sha = str(cap.get("output_sha256") or "")
        if not sha:
            continue
        by_sha.setdefault(sha, []).append(dict(cap))
    groups: list[dict[str, Any]] = []
    for sha in sorted(by_sha):
        entries = by_sha[sha]
        sources = sorted({str(e["source_id"]) for e in entries if e.get("source_id")})
        if len(sources) < 2:
            continue
        min_trust = min((str(e.get("trust_class") or "unknown") for e in entries), key=lambda t: TRUST_RANK.get(t, 0))
        groups.append({
            "output_sha256": sha,
            "source_ids": sources,
            "capture_count": len(entries),
            "capture_refs": entries,
            "min_trust_class": min_trust,
            "trust_merged": False,
        })
    return groups


def evaluate_negative_controls(
    manifest: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<negative_controls>",
) -> dict[str, Any]:
    """Evaluate a ``gov_core.negative_control_manifest/1`` into a sealed ``gov_core.envelope/1``."""
    if not isinstance(manifest, Mapping):
        raise _fail("malformed", "Negative-control manifest must be a JSON object")
    _reject_unknown_keys(manifest, _ALLOWED_MANIFEST_KEYS, context="negative_control_manifest")

    raw_schema = manifest.get("schema")
    if raw_schema is not None and raw_schema != NEGATIVE_CONTROL_MANIFEST_SCHEMA:
        raise _fail("malformed", f"Manifest schema must be {NEGATIVE_CONTROL_MANIFEST_SCHEMA!r}, got {raw_schema!r}")

    case_id = _validate_id(manifest.get("case_id"), field_name="case_id") or "Case-NegativeControl-Unnamed"
    label = _validate_non_empty_text(manifest.get("label"), field_name="label") or case_id
    policy = validate_policy(manifest.get("policy"), field_name="policy")
    eval_dt = _parse_iso_utc(now_utc, field_name="now_utc") if now_utc is not None else _parse_iso_utc(utc_now_iso(), field_name="now_utc")
    assert eval_dt is not None
    eval_iso = _format_iso_utc(eval_dt)

    raw_claims = manifest.get("claims")
    results: list[dict[str, Any]] = []
    if raw_claims is None or (isinstance(raw_claims, list) and len(raw_claims) == 0):
        status = "incomplete"
        facet_data: dict[str, Any] = {
            "schema": NEGATIVE_CONTROL_FACET_SCHEMA,
            "case_id": case_id,
            "label": label,
            "as_of_utc": eval_iso,
            "status": status,
            "complete": False,
            "absence_claimable": False,
            "data_only": True,
            "executable": False,
            "policy": policy,
            "claim_count": 0,
            "verified_count": 0,
            "blocked_count": 0,
            "inconclusive_count": 0,
            "incomplete_count": 0,
            "not_verified_count": 0,
            "declared_unverified_count": 0,
            "binary_or_non_utf8_count": 0,
            "truncated": False,
            "reused_control_claims": [],
            "duplicate_output_groups": [],
            "claims": [],
            "limitations": list(NEGATIVE_CONTROL_LIMITATIONS),
        }
        cov = CoverageDeclaration(scope="negative_control", status="unknown", truncated=False, omitted_count=1)
        return make_envelope(
            target_path=source_label,
            detected_kind="negative_control_report",
            facets={"negative_control": make_facet("negative_control", facet_data, coverage=cov, item_count=0)},
            signatures=[make_signature("negative_control", status, {"claim_count": 0, "absence_claimable": False})],
            limitations=list(NEGATIVE_CONTROL_LIMITATIONS),
            source_mode="offline_capture",
            sha256=sha256_hex(_strict_json_canonical(facet_data)),
        )

    if not isinstance(raw_claims, list):
        raise _fail("malformed", "Manifest 'claims' must be a list or null")
    if len(raw_claims) > MAX_CLAIMS:
        raise _fail("malformed", f"Manifest claim count {len(raw_claims)} exceeds MAX_CLAIMS={MAX_CLAIMS}")

    seen_claim_canon: dict[str, str] = {}
    all_captures: list[dict[str, Any]] = []
    ctrl_id_claims: dict[str, list[int]] = {}
    ctrl_fp_claims: dict[str, list[int]] = {}

    for idx, raw_claim in enumerate(raw_claims):
        if raw_claim is None:
            results.append({
                "schema": NEGATIVE_CONTROL_SCHEMA,
                "claim_id": None,
                "subject_label": None,
                "assertion": None,
                "checker": {"checker_id": None, "checker_version": None, "updated_at_utc": None},
                "target_binding": {"target_id": None, "target_sha256": None, "target_kind": None},
                "verdict": "incomplete",
                "verified": False,
                "complete": False,
                "absence_claimable": False,
                "reasons": ["null_claim"],
                "confidence": None,
                "exit_status": None,
                "model_verdict": None,
                "waiver": {"waived": False, "reason": None, "approved_by": None},
                "policy": policy,
                "positive": {},
                "control_count": 0,
                "negative_controls": [],
                "truncated": False,
                "binary_or_non_utf8_count": 0,
                "bundle_seal": None,
                "seal_verified": False,
                "captures": [],
            })
            continue
        if not isinstance(raw_claim, Mapping):
            raise _fail("malformed", f"claims[{idx}] must be an object or null")
        cid = _validate_id(raw_claim.get("claim_id"), field_name=f"claims[{idx}].claim_id")
        if cid is not None:
            canon = _canonical_id(cid)
            if canon in seen_claim_canon:
                raise _fail("conflict", f"Duplicate or near-duplicate claim_id {cid!r} collides with {seen_claim_canon[canon]!r}")
            seen_claim_canon[canon] = cid
        require_seal = "bundle_seal" in raw_claim and raw_claim["bundle_seal"] is not None
        res = evaluate_claim_bundle(raw_claim, policy=policy, now_utc=eval_iso, require_seal=require_seal)
        results.append(res)
        all_captures.extend(res["captures"])
        for ctrl in res["negative_controls"]:
            if ctrl.get("control_id"):
                ctrl_id_claims.setdefault(_canonical_id(str(ctrl["control_id"])), []).append(idx)
            if ctrl.get("fingerprint"):
                ctrl_fp_claims.setdefault(str(ctrl["fingerprint"]), []).append(idx)

    # Cross-claim control reuse check: one control may NOT certify multiple claims
    reused_indices: set[int] = set()
    for indices in list(ctrl_id_claims.values()) + list(ctrl_fp_claims.values()):
        uniq = sorted(set(indices))
        if len(uniq) >= 2:
            reused_indices.update(uniq)

    reused_claim_ids: list[str] = []
    for idx in sorted(reused_indices):
        item = results[idx]
        if item["verdict"] != "blocked":
            if "control_reused_across_claims" not in item["reasons"]:
                item["reasons"].append("control_reused_across_claims")
            if item["waiver"]["waived"]:
                item["verdict"] = "declared_unverified"
            else:
                item["verdict"] = "inconclusive"
            item["verified"] = False
            item["complete"] = False
            item["absence_claimable"] = False
        reused_claim_ids.append(str(item["claim_id"] or f"claim-{idx}"))

    dup_groups = _compute_duplicate_output_groups(all_captures)

    counts = {v: sum(1 for r in results if r["verdict"] == v) for v in VALID_VERDICTS}
    any_truncated = any(bool(r["truncated"]) for r in results)
    binary_total = sum(int(r["binary_or_non_utf8_count"]) for r in results)

    if counts["blocked"] > 0:
        status = "blocked"
    elif counts["not_verified"] > 0:
        status = "not_verified"
    elif counts["inconclusive"] > 0:
        status = "inconclusive"
    elif counts["incomplete"] > 0:
        status = "incomplete"
    elif counts["declared_unverified"] > 0:
        status = "declared_unverified"
    elif counts["verified"] == len(results):
        status = "verified"
    else:
        status = "incomplete"

    all_verified = status == "verified"
    non_verified_count = len(results) - counts["verified"]
    facet_data = {
        "schema": NEGATIVE_CONTROL_FACET_SCHEMA,
        "case_id": case_id,
        "label": label,
        "as_of_utc": eval_iso,
        "status": status,
        "complete": all_verified,
        "absence_claimable": False,
        "data_only": True,
        "executable": False,
        "policy": policy,
        "claim_count": len(results),
        "verified_count": counts["verified"],
        "blocked_count": counts["blocked"],
        "inconclusive_count": counts["inconclusive"],
        "incomplete_count": counts["incomplete"],
        "not_verified_count": counts["not_verified"],
        "declared_unverified_count": counts["declared_unverified"],
        "binary_or_non_utf8_count": binary_total,
        "truncated": any_truncated,
        "reused_control_claims": sorted(set(reused_claim_ids)),
        "duplicate_output_groups": dup_groups,
        "claims": [{k: v for k, v in r.items() if k != "captures"} for r in results],
        "limitations": list(NEGATIVE_CONTROL_LIMITATIONS),
    }

    cov_status = "unknown" if counts["verified"] == 0 else "partial"
    cov = CoverageDeclaration(
        scope="negative_control",
        status=cov_status,
        truncated=any_truncated,
        omitted_count=non_verified_count,
    )
    return make_envelope(
        target_path=source_label,
        detected_kind="negative_control_report",
        facets={"negative_control": make_facet("negative_control", facet_data, coverage=cov, item_count=len(results))},
        signatures=[
            make_signature(
                "negative_control",
                status,
                {
                    "claim_count": len(results),
                    "verified_count": counts["verified"],
                    "blocked_count": counts["blocked"],
                    "inconclusive_count": counts["inconclusive"],
                    "incomplete_count": counts["incomplete"],
                    "absence_claimable": False,
                },
            )
        ],
        limitations=list(NEGATIVE_CONTROL_LIMITATIONS),
        source_mode="offline_capture",
        sha256=sha256_hex(_strict_json_canonical(facet_data)),
    )


def run_negative_control_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Load a negative-control manifest strictly, evaluate claims, pack bundle/2, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path).resolve()
    manifest = strict_read_negative_control_json(mp, b.max_bytes, operation="run_negative_control_manifest")
    env = evaluate_negative_controls(manifest, now_utc=now_utc, source_label=str(mp))
    data = env["facets"]["negative_control"]["data"]
    cov = env["facets"]["negative_control"]["coverage"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Negative-control evidence verification")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": NEGATIVE_CONTROL_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "label": data["label"],
        "as_of_utc": data["as_of_utc"],
        "status": data["status"],
        "complete": data["complete"],
        "absence_claimable": False,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "claim_count": data["claim_count"],
        "verified_count": data["verified_count"],
        "blocked_count": data["blocked_count"],
        "inconclusive_count": data["inconclusive_count"],
        "incomplete_count": data["incomplete_count"],
        "not_verified_count": data["not_verified_count"],
        "declared_unverified_count": data["declared_unverified_count"],
        "binary_or_non_utf8_count": data["binary_or_non_utf8_count"],
        "truncated": data["truncated"],
        "reused_control_claims": data["reused_control_claims"],
        "duplicate_output_groups": data["duplicate_output_groups"],
        "claims": data["claims"],
        "coverage": cov,
        "data_only": True,
        "executable": False,
        "limitations": list(NEGATIVE_CONTROL_LIMITATIONS),
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def verify_claim_bundle_file(
    bundle_path: str | Path,
    *,
    now_utc: str | None = None,
    expected_claim_id: str | None = None,
    expected_target_sha256: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read a sealed claim bundle JSON strictly and verify its seal + re-derived verdict."""
    b = budgets or Budgets()
    bp = Path(bundle_path).resolve()
    bundle = strict_read_negative_control_json(bp, b.max_bytes, operation="verify_claim_bundle_file")
    return verify_claim_bundle(
        bundle,
        now_utc=now_utc,
        expected_claim_id=expected_claim_id,
        expected_target_sha256=expected_target_sha256,
    )


__all__ = [
    "DEFAULT_FRESHNESS_TTL_SECONDS",
    "DEFAULT_MAX_OUTPUT_BYTES",
    "DEFAULT_POLICY",
    "MAX_CONTROLS_LIMIT",
    "MAX_FRESHNESS_TTL_SECONDS",
    "MAX_OUTPUT_BYTES_LIMIT",
    "MIN_CONTROLS_FLOOR",
    "NEGATIVE_CONTROL_FACET_SCHEMA",
    "NEGATIVE_CONTROL_LIMITATIONS",
    "NEGATIVE_CONTROL_MANIFEST_SCHEMA",
    "NEGATIVE_CONTROL_REPORT_SCHEMA",
    "NEGATIVE_CONTROL_SCHEMA",
    "compute_claim_bundle_seal",
    "evaluate_claim_bundle",
    "evaluate_negative_controls",
    "run_checker_with_negative_controls",
    "run_negative_control_manifest",
    "strict_read_negative_control_json",
    "validate_policy",
    "verify_claim_bundle",
    "verify_claim_bundle_file",
]
