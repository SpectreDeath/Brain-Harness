"""Model-identity fingerprint core (offline, stdlib only).

A fingerprint is *evidence with an interval*, never identity by nearest match.
Concept (closed-set ranking over integer-sampling distributions) is mined from
the public ``Ikaleio/dubias`` idea; this is an independent implementation, no
code or reference bank is copied or vendored.

Invariants (all asserted by tests, not prose):

* Features, ranking, and verdict are derived deterministically from the RAW
  captured integers plus a pinned reference bank. Supplied summaries are only
  cross-checked, never trusted.
* ``identity_status`` is one of ``corroborated | mismatch | uncertain |
  unknown``. A bank miss, bank digest mismatch, missing/stale/future capture,
  replayed binding, below-floor sampling, degenerate distribution, or a
  one-model bank is ``unknown``. ``absence_claimable`` is ALWAYS ``False``.
* ``corroborated`` requires the *lower bound* of a subjective-logic opinion
  (b, d, u, a) to clear a floored threshold, the claimed model to rank first
  with a floored posterior, no near-tie, and no tokenizer disagreement.
* Disconfirming evidence is weighted at least as heavily as confirming evidence
  (``disconfirmation_weight`` >= 1.0, floored; the caller cannot lower it).
* The tokenizer channel is an independent second channel: agreement alone never
  corroborates and never upgrades; disagreement downgrades; missing usage is
  recorded as ``unknown`` and widens uncertainty.
* Policy floors cannot be weakened; unknown keys at record/probe/bank/policy
  level block; there is no ``trust_label`` / ``skip_fingerprint`` /
  ``accept_nearest`` option (present as an unknown key, it blocks).
* The verdict is sealed with an unkeyed SHA-256 checksum (tamper-evident, not a
  signature). ``verify_fingerprint_verdict`` re-derives everything from raw
  responses + bank and rejects supplied verdicts that disagree, re-sealed ones
  included.

Live probing is OUT OF SCOPE: only recorded captures are evaluated.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RECORD_SCHEMA = "model_fingerprint.record/1"
BANK_SCHEMA = "model_fingerprint.bank/1"
POLICY_SCHEMA = "model_fingerprint.policy/1"
VERDICT_SCHEMA = "model_fingerprint.verdict/1"
SEAL_PREFIX = "mfp:"
BANK_DIGEST_PREFIX = "mfb:"
CAPTURE_HASH_PREFIX = "mfc:"

INT_MIN = 1
INT_MAX = 355
VALUE_COUNT = INT_MAX - INT_MIN + 1
SMOOTHING_ALPHA = 0.5
EVIDENCE_LOG_MARGIN = math.log(3.0)  # per-sample evidence counted only when decisive
MIN_DISTINCT_VALUES = 10
MIN_BANK_MODEL_COUNT = 1000
MAX_TOKEN_COUNT = 1_000_000
MAX_RESPONSES_PER_ROUND = 5000
MAX_ROUNDS = 200
MAX_AS_OF_LAG_SECONDS = 300
MAX_AS_OF_FUTURE_SECONDS = 60
MAX_FILE_BYTES = 4 * 1024 * 1024

# Policy floors/ceilings/defaults (caller can tighten, never weaken).
MIN_SAMPLES_FLOOR = 100
MIN_SAMPLES_CEILING = 100_000
MIN_ROUNDS_FLOOR = 3
MIN_ROUNDS_CEILING = MAX_ROUNDS
THRESHOLD_FLOOR = 0.5
THRESHOLD_CEILING = 0.99
MIN_POSTERIOR_FLOOR = 0.9
MIN_POSTERIOR_CEILING = 0.999
TIE_MARGIN_FLOOR = 0.05
TIE_MARGIN_CEILING = 0.9
DISCONFIRMATION_WEIGHT_FLOOR = 1.0
DISCONFIRMATION_WEIGHT_CEILING = 100.0
MAX_CAPTURE_AGE_FLOOR_SECONDS = 60
MAX_CAPTURE_AGE_CEILING_SECONDS = 30 * 86400

DEFAULT_POLICY: dict[str, Any] = {
    "min_samples": 200,
    "min_rounds": 3,
    "threshold": 0.6,
    "min_posterior": 0.95,
    "tie_margin": 0.1,
    "disconfirmation_weight": 1.5,
    "max_capture_age_seconds": 86400,
}

# Fixed tokenizer probe ids (strings are declared data; bank holds expected counts).
TOKENIZER_PROBE_IDS = ("tok-a", "tok-b", "tok-c")
MIN_TOKENIZER_PROBES = 2

ALLOWED_RECORD_KEYS = frozenset(
    {
        "schema",
        "endpoint_label",
        "claimed_model",
        "provider_label",
        "probe",
        "captured_at",
        "rounds",
        "tokenizer_usage",
        "capture_hash",
        "features",
    }
)
ALLOWED_PROBE_KEYS = frozenset({"rounds", "languages", "int_min", "int_max", "samples_per_round"})
ALLOWED_ROUND_KEYS = frozenset({"language", "responses"})
ALLOWED_BANK_KEYS = frozenset({"schema", "version", "provenance", "models"})
ALLOWED_BANK_MODEL_KEYS = frozenset({"model", "histogram", "tokenizer_counts"})
ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}

FINGERPRINT_LIMITATIONS = (
    "Closed-set ranking only: a model outside the bank is unknown, never identified; ranking is meaningful only against the exact bank (digest + version) that produced it.",
    "Unkeyed SHA-256 seals (mfp:/mfb:/mfc:) are tamper-evident checksums, not keyed signatures.",
    "A distribution can be mimicked by a tuned endpoint; a matching fingerprint never proves no substitution between probes (absence_claimable is always false).",
    "Live probing is out of scope: offline recorded captures only (probing costs caps/tokens and needs a bounds decision).",
    "Bank provenance is declared, not attested; no external reference bank is vendored without a declared-root/digest decision recorded in the CARD.",
    "as_of is caller-supplied; staleness hiding by as_of manipulation is bounded only when verify is given an independent now.",
    "A one-model bank cannot corroborate (ranking is trivially first) and yields unknown.",
    "Order sensitivity: ranking and histogram features are round-order and in-round-order insensitive; the transition feature is in-round-order sensitive (informational, never used in ranking).",
)

FINGERPRINT_WIRED_SURFACES = ("model_gateway", "kg_export")
FINGERPRINT_UNWIRED_SURFACES = ("kuku_mcp_gateway", "portal_mcp_bridge", "portal_kinetic_actions", "portal_acp_bridge")

VALID_STATUSES = ("corroborated", "mismatch", "uncertain", "unknown")


class FingerprintFailure(Exception):
    def __init__(self, failure_kind: str, reason: str):
        super().__init__(f"{failure_kind}: {reason}")
        self.failure_kind = failure_kind
        self.reason = reason


# --------------------------------------------------------------------------- helpers


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_num(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token!r} rejected")


def _reject_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"duplicate key {k!r}")
        out[k] = v
    return out


def strict_parse_json(text: str) -> Any:
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_reject_dups)
    except (ValueError, RecursionError) as exc:
        raise FingerprintFailure("malformed", f"invalid JSON: {exc}") from exc


def strict_read_json(path: Path | str) -> Any:
    p = Path(path)
    try:
        if p.stat().st_size > MAX_FILE_BYTES:
            raise FingerprintFailure("truncated", f"{p.name} exceeds {MAX_FILE_BYTES} bytes")
        return strict_parse_json(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FingerprintFailure("io", f"cannot read {p.name}: {exc}") from exc


def _assert_finite_tree(obj: Any, where: str, depth: int = 0) -> None:
    if depth > 12:
        raise FingerprintFailure("malformed", f"{where} nested too deeply")
    if isinstance(obj, float) and not math.isfinite(obj):
        raise FingerprintFailure("malformed", f"{where} contains NaN/Infinity")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_finite_tree(v, f"{where}.{k}", depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _assert_finite_tree(v, f"{where}[{i}]", depth + 1)


def parse_aware_ts(raw: Any, field: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise FingerprintFailure("malformed", f"{field} must be an ISO-8601 timezone-aware string")
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise FingerprintFailure("malformed", f"{field} is not valid ISO-8601: {raw!r}") from exc
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise FingerprintFailure("malformed", f"{field} must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r6(x: float) -> float:
    return round(float(x), 6)


# ------------------------------------------------------------------------- policy


def validate_fingerprint_policy(policy: Any) -> dict[str, Any]:
    """Return a resolved policy. Null/absent => bounded default. Weaker => reject."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, dict):
        raise FingerprintFailure("policy", "policy must be an object or null")
    unknown = sorted(set(policy) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise FingerprintFailure("policy", f"unknown policy keys blocked: {unknown}")
    if "schema" in policy and policy["schema"] not in (None, POLICY_SCHEMA):
        raise FingerprintFailure("policy", "policy schema mismatch")
    _assert_finite_tree(policy, "policy")
    out = dict(DEFAULT_POLICY)

    def _take(key: str, floor: float, ceiling: float, integer: bool) -> None:
        if key not in policy or policy[key] is None:
            return  # null never weaker: bounded default
        v = policy[key]
        if integer:
            if not _is_int(v):
                raise FingerprintFailure("policy", f"{key} must be an integer")
        elif not _is_num(v) or type(v) is bool:
            raise FingerprintFailure("policy", f"{key} must be a finite number")
        if v < floor:
            raise FingerprintFailure("policy", f"{key}={v} below floor {floor}")
        if v > ceiling:
            raise FingerprintFailure("policy", f"{key}={v} above ceiling {ceiling}")
        out[key] = v

    _take("min_samples", MIN_SAMPLES_FLOOR, MIN_SAMPLES_CEILING, True)
    _take("min_rounds", MIN_ROUNDS_FLOOR, MIN_ROUNDS_CEILING, True)
    _take("threshold", THRESHOLD_FLOOR, THRESHOLD_CEILING, False)
    _take("min_posterior", MIN_POSTERIOR_FLOOR, MIN_POSTERIOR_CEILING, False)
    _take("tie_margin", TIE_MARGIN_FLOOR, TIE_MARGIN_CEILING, False)
    _take("disconfirmation_weight", DISCONFIRMATION_WEIGHT_FLOOR, DISCONFIRMATION_WEIGHT_CEILING, False)
    _take("max_capture_age_seconds", MAX_CAPTURE_AGE_FLOOR_SECONDS, MAX_CAPTURE_AGE_CEILING_SECONDS, True)
    return out


# --------------------------------------------------------------------------- bank


def compute_bank_digest(bank: dict[str, Any]) -> str:
    return BANK_DIGEST_PREFIX + _sha(bank)


def validate_bank(bank: Any) -> dict[str, Any]:
    """Structurally validate a bank (raises). Returns normalized bank with int-keyed histograms."""
    if not isinstance(bank, dict):
        raise FingerprintFailure("malformed", "bank must be an object")
    unknown = sorted(set(bank) - ALLOWED_BANK_KEYS)
    if unknown:
        raise FingerprintFailure("malformed", f"unknown bank keys blocked: {unknown}")
    _assert_finite_tree(bank, "bank")
    if bank.get("schema") != BANK_SCHEMA:
        raise FingerprintFailure("malformed", "bank schema mismatch")
    version = bank.get("version")
    if not isinstance(version, str) or not version.strip():
        raise FingerprintFailure("malformed", "bank.version must be a non-empty string")
    models = bank.get("models")
    if not isinstance(models, list):
        raise FingerprintFailure("malformed", "bank.models must be a list")
    seen: set[str] = set()
    norm_models: list[dict[str, Any]] = []
    for i, entry in enumerate(models):
        if not isinstance(entry, dict):
            raise FingerprintFailure("malformed", f"bank.models[{i}] must be an object")
        unk = sorted(set(entry) - ALLOWED_BANK_MODEL_KEYS)
        if unk:
            raise FingerprintFailure("malformed", f"unknown bank model keys blocked: {unk}")
        name = entry.get("model")
        if not isinstance(name, str) or not name:
            raise FingerprintFailure("malformed", f"bank.models[{i}].model must be a non-empty string")
        if name in seen:
            raise FingerprintFailure("conflict", f"duplicate bank entry for model {name!r}")
        seen.add(name)
        hist = entry.get("histogram")
        if not isinstance(hist, dict) or not hist:
            raise FingerprintFailure("malformed", f"bank model {name!r} histogram must be a non-empty object")
        counts: dict[int, int] = {}
        for k, v in hist.items():
            try:
                kv = int(k)
            except (TypeError, ValueError) as exc:
                raise FingerprintFailure("malformed", f"bank histogram key {k!r} invalid") from exc
            if str(kv) != k or not INT_MIN <= kv <= INT_MAX or not _is_int(v) or v < 0:
                raise FingerprintFailure("malformed", f"bank histogram entry {k!r}:{v!r} invalid")
            counts[kv] = v
        if sum(counts.values()) < MIN_BANK_MODEL_COUNT:
            raise FingerprintFailure("malformed", f"bank model {name!r} has fewer than {MIN_BANK_MODEL_COUNT} reference samples")
        tok = entry.get("tokenizer_counts")
        tok_norm: dict[str, int] | None = None
        if tok is not None:
            if not isinstance(tok, dict):
                raise FingerprintFailure("malformed", "bank tokenizer_counts must be an object")
            tok_norm = {}
            for pk, pv in tok.items():
                if pk not in TOKENIZER_PROBE_IDS or not _is_int(pv) or not 0 <= pv <= MAX_TOKEN_COUNT:
                    raise FingerprintFailure("malformed", f"bank tokenizer_counts entry {pk!r}:{pv!r} invalid")
                tok_norm[pk] = pv
        norm_models.append({"model": name, "counts": counts, "total": sum(counts.values()), "tokenizer_counts": tok_norm})
    return {"version": version, "models": norm_models}


# ------------------------------------------------------------------------- record


def _normalize_record(record: Any) -> dict[str, Any]:
    """Validate a record. Type abuse raises; missing/null/empty data is reported in ``incomplete``."""
    incomplete: list[str] = []
    if record is None:
        return {"incomplete": ["record_missing"]}
    if not isinstance(record, dict):
        raise FingerprintFailure("malformed", "record must be an object")
    unknown = sorted(set(record) - ALLOWED_RECORD_KEYS)
    if unknown:
        raise FingerprintFailure("policy", f"unknown record keys blocked: {unknown}")
    _assert_finite_tree(record, "record")
    if record.get("schema") not in (None, RECORD_SCHEMA):
        raise FingerprintFailure("malformed", "record schema mismatch")

    def _str_field(key: str) -> str | None:
        v = record.get(key)
        if v is None:
            return None
        if not isinstance(v, str):
            raise FingerprintFailure("malformed", f"record.{key} must be a string")
        return v

    claimed = _str_field("claimed_model")
    if claimed is None or not claimed:
        incomplete.append("claimed_model_missing")
        claimed = None
    endpoint = _str_field("endpoint_label")
    if endpoint is None or not endpoint:
        incomplete.append("endpoint_label_missing")
        endpoint = None
    provider = _str_field("provider_label")

    captured_dt: datetime | None = None
    if record.get("captured_at") is None:
        incomplete.append("captured_at_missing")
    else:
        captured_dt = parse_aware_ts(record["captured_at"], "record.captured_at")

    probe = record.get("probe")
    declared_rounds: int | None = None
    if probe is None:
        incomplete.append("probe_missing")
    else:
        if not isinstance(probe, dict):
            raise FingerprintFailure("malformed", "record.probe must be an object")
        unk = sorted(set(probe) - ALLOWED_PROBE_KEYS)
        if unk:
            raise FingerprintFailure("policy", f"unknown probe keys blocked: {unk}")
        if probe.get("int_min", INT_MIN) != INT_MIN or probe.get("int_max", INT_MAX) != INT_MAX:
            raise FingerprintFailure("malformed", f"probe integer range must be {INT_MIN}..{INT_MAX}")
        for k in ("int_min", "int_max", "rounds", "samples_per_round"):
            if k in probe and probe[k] is not None and not _is_int(probe[k]):
                raise FingerprintFailure("malformed", f"probe.{k} must be an integer")
        langs = probe.get("languages")
        if langs is not None and (not isinstance(langs, list) or not all(isinstance(x, str) and x for x in langs)):
            raise FingerprintFailure("malformed", "probe.languages must be a list of non-empty strings")
        declared_rounds = probe.get("rounds")

    raw_rounds = record.get("rounds")
    rounds: list[tuple[str, tuple[int, ...]]] = []
    if raw_rounds is None:
        incomplete.append("rounds_missing")
    else:
        if not isinstance(raw_rounds, list):
            raise FingerprintFailure("malformed", "record.rounds must be a list")
        if not raw_rounds:
            incomplete.append("rounds_empty")
        if len(raw_rounds) > MAX_ROUNDS:
            raise FingerprintFailure("malformed", f"record.rounds exceeds {MAX_ROUNDS}")
        for i, rnd in enumerate(raw_rounds):
            if rnd is None:
                incomplete.append(f"round_{i}_null")
                continue
            if not isinstance(rnd, dict):
                raise FingerprintFailure("malformed", f"rounds[{i}] must be an object")
            unk = sorted(set(rnd) - ALLOWED_ROUND_KEYS)
            if unk:
                raise FingerprintFailure("policy", f"unknown round keys blocked: {unk}")
            lang = rnd.get("language")
            if not isinstance(lang, str) or not lang:
                raise FingerprintFailure("malformed", f"rounds[{i}].language must be a non-empty string")
            resp = rnd.get("responses")
            if resp is None:
                incomplete.append(f"round_{i}_responses_null")
                continue
            if not isinstance(resp, list):
                raise FingerprintFailure("malformed", f"rounds[{i}].responses must be a list")
            if not resp:
                incomplete.append(f"round_{i}_responses_empty")
                continue
            if len(resp) > MAX_RESPONSES_PER_ROUND:
                raise FingerprintFailure("malformed", f"rounds[{i}].responses exceeds {MAX_RESPONSES_PER_ROUND}")
            for v in resp:
                if not _is_int(v) or not INT_MIN <= v <= INT_MAX:
                    raise FingerprintFailure("malformed", f"rounds[{i}] response {v!r} is not an integer in {INT_MIN}..{INT_MAX}")
            rounds.append((lang, tuple(resp)))
        if declared_rounds is not None and declared_rounds != len(raw_rounds):
            raise FingerprintFailure("integrity", "probe.rounds does not match number of captured rounds")

    usage = record.get("tokenizer_usage")
    usage_norm: dict[str, int] | None = None
    if usage is not None:
        if not isinstance(usage, dict):
            raise FingerprintFailure("malformed", "record.tokenizer_usage must be an object")
        usage_norm = {}
        for k, v in usage.items():
            if k not in TOKENIZER_PROBE_IDS:
                raise FingerprintFailure("policy", f"unknown tokenizer probe id blocked: {k!r}")
            if not _is_int(v) or not 0 <= v <= MAX_TOKEN_COUNT:
                raise FingerprintFailure("malformed", f"tokenizer_usage[{k!r}]={v!r} must be an integer in 0..{MAX_TOKEN_COUNT}")
            usage_norm[k] = v

    cap_hash = _str_field("capture_hash")
    feats = record.get("features")
    if feats is not None and not isinstance(feats, dict):
        raise FingerprintFailure("malformed", "record.features must be an object")

    return {
        "incomplete": incomplete,
        "claimed_model": claimed,
        "endpoint_label": endpoint,
        "provider_label": provider,
        "captured_at": captured_dt,
        "rounds": rounds,
        "tokenizer_usage": usage_norm,
        "capture_hash": cap_hash,
        "supplied_features": feats,
    }


def compute_capture_hash(rounds: list[tuple[str, tuple[int, ...]]]) -> str:
    """Canonical hash over rounds; round ORDER is not semantic (sorted), in-round order is."""
    canon = sorted([lang, list(resp)] for lang, resp in rounds)
    return CAPTURE_HASH_PREFIX + _sha(canon)


def _dedupe_rounds(rounds: list[tuple[str, tuple[int, ...]]]) -> tuple[list[tuple[str, tuple[int, ...]]], int]:
    seen: set[tuple[int, ...]] = set()
    kept: list[tuple[str, tuple[int, ...]]] = []
    dups = 0
    for lang, resp in sorted(rounds):
        if resp in seen:
            dups += 1
            continue
        seen.add(resp)
        kept.append((lang, resp))
    return kept, dups


def derive_features(rounds: list[tuple[str, tuple[int, ...]]]) -> dict[str, Any]:
    """Deterministic features from raw rounds (duplicated rounds removed, recorded)."""
    kept, dup_rounds = _dedupe_rounds(rounds)
    total_raw = sum(len(r) for _, r in rounds)
    values: list[int] = [v for _, r in kept for v in r]
    n = len(values)
    hist: dict[int, int] = {}
    for v in values:
        hist[v] = hist.get(v, 0) + 1
    top = sorted(hist.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    final_digit = [0] * 10
    deciles = [0] * 10
    for v in values:
        final_digit[v % 10] += 1
        deciles[(v - INT_MIN) * 10 // VALUE_COUNT] += 1
    asc = total_pairs = 0
    for _, r in kept:
        for a, b in zip(r, r[1:], strict=False):
            total_pairs += 1
            asc += 1 if b > a else 0
    return {
        "raw_sample_count": total_raw,
        "effective_sample_count": n,
        "round_count": len(rounds),
        "effective_round_count": len(kept),
        "duplicate_round_count": dup_rounds,
        "duplicate_response_count": total_raw - n,
        "distinct_values": len(hist),
        "top_values": [[v, c] for v, c in top],
        "final_digit_counts": final_digit,
        "decile_counts": deciles,
        "mean_value": _r6(sum(values) / n) if n else None,
        "ascending_transition_share": _r6(asc / total_pairs) if total_pairs else None,
        "histogram": {str(k): hist[k] for k in sorted(hist)},
    }


# ----------------------------------------------------------------------- ranking


def rank_against_bank(values: list[int], models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Multinomial log-likelihood ranking with uniform prior; posterior over the BANK only."""
    scored: list[tuple[str, float]] = []
    for m in models:
        denom = m["total"] + SMOOTHING_ALPHA * VALUE_COUNT
        ll = 0.0
        for v in values:
            ll += math.log((m["counts"].get(v, 0) + SMOOTHING_ALPHA) / denom)
        scored.append((m["model"], ll))
    mx = max(ll for _, ll in scored)
    weights = [(name, ll, math.exp(ll - mx)) for name, ll in scored]
    z = sum(w for _, _, w in weights)
    out = [{"model": n, "log_likelihood": _r6(ll), "posterior": _r6(w / z)} for n, ll, w in weights]
    out.sort(key=lambda e: (-e["log_likelihood"], e["model"]))
    return out


def _opinion(values: list[int], models: list[dict[str, Any]], claimed: str, policy: dict[str, Any], extra_uncertainty: float, extra_disconfirm: int) -> dict[str, Any]:
    cm = next(m for m in models if m["model"] == claimed)
    alts = [m for m in models if m["model"] != claimed]

    def lp(m: dict[str, Any], v: int) -> float:
        return math.log((m["counts"].get(v, 0) + SMOOTHING_ALPHA) / (m["total"] + SMOOTHING_ALPHA * VALUE_COUNT))

    r = s = 0
    for v in values:
        lc = lp(cm, v)
        la = max(lp(a, v) for a in alts)
        if lc > la + EVIDENCE_LOG_MARGIN:
            r += 1
        elif la > lc + EVIDENCE_LOG_MARGIN:
            s += 1
    w = float(policy["disconfirmation_weight"])
    s_eff = w * (s + extra_disconfirm)
    prior = 2.0 + extra_uncertainty
    denom = r + s_eff + prior
    b = r / denom
    d = s_eff / denom
    u = prior / denom
    a = 0.5
    return {
        "belief": _r6(b),
        "disbelief": _r6(d),
        "uncertainty": _r6(u),
        "base_rate": a,
        "confirming": r,
        "disconfirming": s,
        "interval": {"lower": _r6(b), "upper": _r6(min(1.0, b + a * u))},
    }


def _tokenizer_channel(usage: dict[str, int] | None, expected: dict[str, int] | None) -> dict[str, Any]:
    if not usage or not expected:
        return {"status": "unknown", "compared": 0, "mismatched": 0, "reason": "usage_or_expected_missing"}
    common = sorted(set(usage) & set(expected))
    if len(common) < MIN_TOKENIZER_PROBES:
        return {"status": "unknown", "compared": len(common), "mismatched": 0, "reason": "too_few_probes"}
    bad = [k for k in common if usage[k] != expected[k]]
    return {"status": "disagree" if bad else "agree", "compared": len(common), "mismatched": len(bad), "reason": None}


# ----------------------------------------------------------------------- verdict


def compute_verdict_seal(body: dict[str, Any]) -> str:
    return SEAL_PREFIX + _sha({k: v for k, v in body.items() if k != "verdict_seal"})


def evaluate_model_fingerprint(
    record: Any,
    bank: Any,
    bank_digest: Any,
    *,
    as_of: Any,
    policy: Any = None,
    expected_endpoint: str | None = None,
    expected_model: str | None = None,
) -> dict[str, Any]:
    resolved = validate_fingerprint_policy(policy)
    as_of_dt = parse_aware_ts(as_of, "as_of")
    rec = _normalize_record(record)
    blockers: list[str] = list(rec["incomplete"])

    # Bank
    bank_norm: dict[str, Any] | None = None
    bank_version: str | None = None
    if bank is None:
        blockers.append("bank_missing")
    else:
        bank_norm = validate_bank(bank)
        bank_version = bank_norm["version"]
    pinned: str | None = None
    if bank_digest is None or bank_digest == "":
        blockers.append("bank_digest_missing")
    elif not isinstance(bank_digest, str) or not bank_digest.startswith(BANK_DIGEST_PREFIX):
        raise FingerprintFailure("malformed", "bank_digest must be an mfb:<sha256> string")
    else:
        pinned = bank_digest
    if bank_norm is not None and pinned is not None and compute_bank_digest(bank) != pinned:
        blockers.append("bank_digest_mismatch")
        bank_norm = None  # ranking against an unpinned bank is meaningless

    claimed = rec.get("claimed_model")
    endpoint = rec.get("endpoint_label")
    rounds = rec.get("rounds") or []

    if expected_model is not None and claimed is not None and expected_model != claimed:
        blockers.append("binding_mismatch_model")
    if expected_endpoint is not None and endpoint is not None and expected_endpoint != endpoint:
        blockers.append("binding_mismatch_endpoint")

    captured = rec.get("captured_at")
    if captured is not None:
        age = (as_of_dt - captured).total_seconds()
        if age < 0:
            blockers.append("capture_future_dated")
        elif age > resolved["max_capture_age_seconds"]:
            blockers.append("capture_stale")

    features: dict[str, Any] | None = None
    capture_hash: str | None = None
    if rounds:
        features = derive_features(rounds)
        capture_hash = compute_capture_hash(rounds)
        if rec.get("capture_hash") is not None and rec["capture_hash"] != capture_hash:
            raise FingerprintFailure("integrity", "supplied capture_hash does not match raw responses")
        supplied = rec.get("supplied_features")
        if supplied is not None:
            for k, v in supplied.items():
                if k not in features or features[k] != v:
                    raise FingerprintFailure("integrity", f"supplied feature {k!r} contradicts raw responses")
        if features["effective_sample_count"] < resolved["min_samples"]:
            blockers.append("below_sample_floor")
        if features["effective_round_count"] < resolved["min_rounds"]:
            blockers.append("below_round_floor")
        if features["distinct_values"] < MIN_DISTINCT_VALUES:
            blockers.append("degenerate_distribution")

    models = bank_norm["models"] if bank_norm else []
    in_bank = claimed is not None and any(m["model"] == claimed for m in models)
    if bank_norm is not None:
        if claimed is not None and not in_bank:
            blockers.append("claimed_model_not_in_bank")
        if len(models) < 2:
            blockers.append("bank_single_model_or_empty")

    ranking: list[dict[str, Any]] | None = None
    if features and len(models) >= 2:
        values = [v for _, r in _dedupe_rounds(rounds)[0] for v in r]
        ranking = rank_against_bank(values, models)

    tok = {"status": "unknown", "compared": 0, "mismatched": 0, "reason": "not_evaluated"}
    if in_bank:
        expected_tok = next(m for m in models if m["model"] == claimed)["tokenizer_counts"]
        tok = _tokenizer_channel(rec.get("tokenizer_usage"), expected_tok)

    opinion: dict[str, Any] | None = None
    status = "unknown"
    reasons = sorted(set(blockers))
    top_model = ranking[0]["model"] if ranking else None
    if not blockers and ranking and in_bank:
        values = [v for _, r in _dedupe_rounds(rounds)[0] for v in r]
        extra_unc = 1.0 if tok["status"] == "unknown" else 0.0
        extra_dis = tok["mismatched"] if tok["status"] == "disagree" else 0
        opinion = _opinion(values, models, claimed, resolved, extra_unc, extra_dis)
        lower = opinion["interval"]["lower"]
        post = {e["model"]: e["posterior"] for e in ranking}
        near_tie = len(ranking) > 1 and abs(ranking[0]["posterior"] - ranking[1]["posterior"]) < resolved["tie_margin"]
        if near_tie:
            reasons.append("near_tie_top_candidates")
        if top_model != claimed:
            if ranking[0]["posterior"] >= resolved["min_posterior"] and not near_tie:
                status = "mismatch"
                reasons.append("distribution_ranks_other_model_first")
            else:
                status = "uncertain"
                reasons.append("claimed_not_top_ranked")
        elif near_tie:
            status = "uncertain"
        elif post[claimed] < resolved["min_posterior"]:
            status = "uncertain"
            reasons.append("posterior_below_floor")
        elif lower < resolved["threshold"]:
            status = "uncertain"
            reasons.append("interval_lower_bound_below_threshold")
        elif tok["status"] == "disagree":
            status = "uncertain"
            reasons.append("tokenizer_channel_disagrees_downgraded")
        else:
            status = "corroborated"
            if tok["status"] == "agree":
                reasons.append("tokenizer_channel_agrees_not_upgrading")
            elif tok["status"] == "unknown":
                reasons.append("tokenizer_channel_unknown_widens_interval")
    if opinion is None:
        opinion = {
            "belief": 0.0,
            "disbelief": 0.0,
            "uncertainty": 1.0,
            "base_rate": 0.5,
            "confirming": 0,
            "disconfirming": 0,
            "interval": {"lower": 0.0, "upper": 0.5},
        }

    body = {
        "schema": VERDICT_SCHEMA,
        "identity_status": status,
        "absence_claimable": False,
        "reasons": sorted(set(reasons)),
        "endpoint_label": endpoint,
        "claimed_model": claimed,
        "provider_label": rec.get("provider_label"),
        "expected_endpoint": expected_endpoint,
        "expected_model": expected_model,
        "as_of": _fmt(as_of_dt),
        "captured_at": _fmt(captured) if captured else None,
        "bank_digest": pinned,
        "bank_version": bank_version,
        "capture_hash": capture_hash,
        "policy": resolved,
        "features": features,
        "ranking": ranking,
        "top_ranked_model": top_model if ranking else None,
        "opinion": opinion,
        "interval": opinion["interval"],
        "tokenizer_channel": tok,
        "limitations": list(FINGERPRINT_LIMITATIONS),
    }
    body["verdict_seal"] = compute_verdict_seal(body)
    return body


def verify_fingerprint_verdict(
    verdict: Any,
    record: Any,
    bank: Any,
    *,
    now: Any = None,
) -> dict[str, Any]:
    """Re-derive the verdict from raw record + bank; reject any disagreement (re-sealed included)."""
    if not isinstance(verdict, dict):
        raise FingerprintFailure("malformed", "verdict must be an object")
    _assert_finite_tree(verdict, "verdict")
    if verdict.get("schema") != VERDICT_SCHEMA:
        raise FingerprintFailure("malformed", "verdict schema mismatch")
    if verdict.get("absence_claimable") is not False:
        raise FingerprintFailure("integrity", "absence_claimable must be false")
    if verdict.get("identity_status") not in VALID_STATUSES:
        raise FingerprintFailure("integrity", "invalid identity_status")
    seal = verdict.get("verdict_seal")
    if not isinstance(seal, str) or seal != compute_verdict_seal(verdict):
        raise FingerprintFailure("integrity", "verdict seal mismatch")
    if now is not None:
        now_dt = parse_aware_ts(now, "now")
        as_of_dt = parse_aware_ts(verdict.get("as_of"), "verdict.as_of")
        if (now_dt - as_of_dt).total_seconds() > MAX_AS_OF_LAG_SECONDS:
            raise FingerprintFailure("integrity", "verdict as_of lags independent now (staleness hiding refused)")
        if (as_of_dt - now_dt).total_seconds() > MAX_AS_OF_FUTURE_SECONDS:
            raise FingerprintFailure("integrity", "verdict as_of is in the future of independent now")
    fresh = evaluate_model_fingerprint(
        record,
        bank,
        verdict.get("bank_digest"),
        as_of=verdict.get("as_of"),
        policy=verdict.get("policy"),
        expected_endpoint=verdict.get("expected_endpoint"),
        expected_model=verdict.get("expected_model"),
    )
    if canonical_json(fresh) != canonical_json(verdict):
        raise FingerprintFailure("integrity", "verdict disagrees with re-derivation from raw responses and bank")
    return fresh


# ------------------------------------------------------------- integration helpers


def gateway_fingerprint_fields(verdict: dict[str, Any] | None) -> dict[str, Any]:
    """Compact, verbatim fingerprint view for a routing decision record (never upgrades)."""
    if verdict is None:
        return {
            "fingerprint_status": "unknown",
            "fingerprint_bank_digest": None,
            "fingerprint_interval": None,
            "fingerprint_verdict_seal": None,
            "fingerprint_absence_claimable": False,
        }
    status = verdict.get("identity_status")
    if status not in VALID_STATUSES:
        status = "unknown"
    return {
        "fingerprint_status": status,
        "fingerprint_bank_digest": verdict.get("bank_digest"),
        "fingerprint_interval": dict(verdict["interval"]) if isinstance(verdict.get("interval"), dict) else None,
        "fingerprint_verdict_seal": verdict.get("verdict_seal"),
        "fingerprint_absence_claimable": False,
    }


def fingerprint_verdict_to_triples(verdict: dict[str, Any]) -> list[list[str]]:
    """KG triples preserving status/interval/bank digest verbatim (never upgrades)."""
    subj = f"fingerprint:{verdict.get('verdict_seal')}"
    iv = verdict.get("interval") or {}
    rows = [
        (subj, "identity_status", str(verdict.get("identity_status"))),
        (subj, "claimed_model", str(verdict.get("claimed_model"))),
        (subj, "endpoint_label", str(verdict.get("endpoint_label"))),
        (subj, "bank_digest", str(verdict.get("bank_digest"))),
        (subj, "bank_version", str(verdict.get("bank_version"))),
        (subj, "interval_lower", canonical_json(iv.get("lower"))),
        (subj, "interval_upper", canonical_json(iv.get("upper"))),
        (subj, "tokenizer_channel", str((verdict.get("tokenizer_channel") or {}).get("status"))),
        (subj, "absence_claimable", "false"),
    ]
    return [list(r) for r in rows]

