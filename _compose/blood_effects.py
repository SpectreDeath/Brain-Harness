"""Pure-stdlib algebraic-effect style checker for recipe steps.

Our own implementation using Python 3.11+ stdlib + ``_compose.io_guard`` only
(zero Blood language/runtime dependency, zero third-party dependencies).

Recipe steps may declare ``needs: {"services": [...]}`` and
``fails: {"errors": [...]}``. The checker:
- refuses undeclared effects (fail-closed in strict mode or when ``needs`` is declared);
- treats missing ``fails`` declarations as ``unknown`` (``absence_claimable: False``);
- enforces exact Python booleans (string-bools like ``"false"``/``"true"`` are rejected);
- blocks test-fake handlers from leaking onto ``surface="prod"``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass
import random
import re
from typing import Any

from .io_guard import ComposeFailure, canonical_json, sha256_hex, utc_now_iso

BLOOD_EFFECTS_MANIFEST_SCHEMA = "compose_core.blood_effects_manifest/1"
BLOOD_EFFECTS_REPORT_SCHEMA = "compose_core.blood_effects_report/1"
BLOOD_EFFECTS_RECEIPT_SCHEMA = "compose_core.blood_effects_receipt/1"
EFFECT_AUDIT_SCHEMA = "compose_core.effect_audit/1"

VALID_SURFACES = frozenset({"prod", "test"})
MAX_AUDITED_STEPS = 10_000

_ALLOWED_PROD_REPORT_KEYS = frozenset({
    "schema",
    "case_id",
    "surface",
    "used_fakes",
    "fake_services",
    "prod_eligible",
    "status",
    "absence_claimable",
    "effects_audit",
    "boundary_summary",
    "property_gate",
    "receipt",
    "replay_tokens",
    "limitations",
    "bundle_id",
    "envelope_count",
    "kg_triples_count",
    "bundle",
    "kg_triples",
})
_ALLOWED_EFFECTS_AUDIT_KEYS = frozenset({
    "schema",
    "recipe_id",
    "surface",
    "strict",
    "step_count",
    "any_declared",
    "undeclared_needs_steps",
    "unknown_fails_steps",
    "fails_coverage_status",
    "absence_claimable",
    "steps",
})

BLOOD_EFFECTS_LIMITATIONS: tuple[str, ...] = (
    "Pure-stdlib algebraic-effect style checker and bounded property-test gate (zero Blood language/runtime dependency).",
    "Unkeyed SHA-256 seals (blef:, rpl:, rplb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures.",
    "Missing fails declarations always read status='unknown' with absence_claimable=false and never imply infallibility.",
    "Canned responses or error_map tables (including empty {}) classify a handler as fake regardless of handler_kind/is_fake labels and are refused on surface='prod'.",
    "Empty steps lists read fails_coverage_status='unknown', prod_eligible=false, and absence_claimable=false (zero audited steps are never prod-eligible).",
    "verify_prod_surface_report requires strict-typed surface='prod', prod_eligible=true, used_fakes=false, dict effects_audit with bounded positive-int step_count (1..10000), rejects unknown keys in report/audit, re-derives eligibility, and cross-checks optional receipt/boundary_summary.",
    "Bounded randomized property testing and deterministic shrinking never prove universal absence of bugs (absence_claimable is always false).",
    "Static recipe effect inference inspects declared and observed boundary calls and cannot observe undeclared dynamic syscalls inside opaque subprocesses.",
)

_REF_RE = re.compile(r"\$\{steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)\}")
_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:/-]{0,127}$")
_ALLOWED_NEEDS_KEYS = frozenset({"services"})
_ALLOWED_FAILS_KEYS = frozenset({"errors"})


class BloodEffectsFailure(ValueError):
    """Structured fail-closed error raised by the blood-effects checker and gate."""

    def __init__(
        self,
        failure_kind: str,
        reason: str,
        *,
        field: str | None = None,
        integrity_check: str | None = None,
    ) -> None:
        super().__init__(reason)
        self.failure_kind = failure_kind
        self.reason = reason
        self.field = field
        self.integrity_check = integrity_check


def map_blood_failure_to_compose(
    exc: BloodEffectsFailure,
    *,
    operation: str = "blood_effects",
) -> ComposeFailure:
    """Map a ``BloodEffectsFailure`` to the canonical ``ComposeFailure`` taxonomy."""
    kind_map = {
        "undeclared_effect": "access",
        "undeclared_failure": "access",
        "missing_handler": "access",
        "fake_leak_to_prod": "access",
        "duplicate_step_id": "conflict",
        "forged_replay": "integrity",
        "integrity": "integrity",
        "malformed": "malformed",
        "selection": "selection",
    }
    return ComposeFailure(
        kind_map.get(exc.failure_kind, "malformed"),
        exc.reason,
        operation=operation,
        integrity_check=exc.integrity_check,
    )


def require_exact_bool(value: Any, *, field: str) -> bool:
    """Accept ONLY Python ``bool`` values; reject strings like ``'true'``/``'false'`` and ints."""
    if not isinstance(value, bool):
        raise BloodEffectsFailure(
            "malformed",
            f"Field {field!r} must be an exact boolean (true/false), got {type(value).__name__}: {value!r}",
            field=field,
        )
    return value


def require_exact_int(
    value: Any,
    *,
    field: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Accept ONLY Python ``int`` values (excluding ``bool``) within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise BloodEffectsFailure(
            "malformed",
            f"Field {field!r} must be an exact integer, got {type(value).__name__}: {value!r}",
            field=field,
        )
    if minimum is not None and value < minimum:
        raise BloodEffectsFailure(
            "malformed",
            f"Field {field!r} must be >= {minimum}, got {value}",
            field=field,
        )
    if maximum is not None and value > maximum:
        raise BloodEffectsFailure(
            "malformed",
            f"Field {field!r} must be <= {maximum}, got {value}",
            field=field,
        )
    return value


def validate_surface(surface: Any, *, field: str = "surface") -> str:
    """Validate execution surface strictly as ``'prod'`` or ``'test'``."""
    if not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise BloodEffectsFailure(
            "malformed",
            f"Field {field!r} must be one of {sorted(VALID_SURFACES)}, got {surface!r}",
            field=field,
        )
    return surface


def _validate_ident_list(raw: Any, *, field: str) -> list[str]:
    if not isinstance(raw, list):
        raise BloodEffectsFailure("malformed", f"Field {field!r} must be a list of strings", field=field)
    seen: set[str] = set()
    out: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not _IDENT_RE.match(item):
            raise BloodEffectsFailure(
                "malformed",
                f"Invalid identifier at {field}[{idx}]: {item!r}",
                field=f"{field}[{idx}]",
            )
        if item in seen:
            raise BloodEffectsFailure(
                "malformed",
                f"Duplicate identifier {item!r} in {field}",
                field=f"{field}[{idx}]",
            )
        seen.add(item)
        out.append(item)
    return out


def parse_step_needs(raw_needs: Any, *, step_id: str) -> dict[str, Any]:
    """Parse ``needs: {"services": [...]}`` for a single step."""
    if raw_needs is None:
        return {"declared": False, "services": []}
    if not isinstance(raw_needs, Mapping):
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'needs' must be an object with key 'services'",
            field=f"steps.{step_id}.needs",
        )
    unknown = set(raw_needs.keys()) - _ALLOWED_NEEDS_KEYS
    if unknown:
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'needs' has unknown keys: {sorted(unknown)}",
            field=f"steps.{step_id}.needs",
        )
    if "services" not in raw_needs:
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'needs' requires 'services' list",
            field=f"steps.{step_id}.needs.services",
        )
    services = _validate_ident_list(raw_needs["services"], field=f"steps.{step_id}.needs.services")
    return {"declared": True, "services": services}


def parse_step_fails(raw_fails: Any, *, step_id: str) -> dict[str, Any]:
    """Parse ``fails: {"errors": [...]}``; missing ``fails`` always reads ``unknown``."""
    if raw_fails is None:
        return {
            "declared": False,
            "status": "unknown",
            "errors": None,
            "absence_claimable": False,
            "reason": "missing_fails_declaration",
        }
    if not isinstance(raw_fails, Mapping):
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'fails' must be an object with key 'errors'",
            field=f"steps.{step_id}.fails",
        )
    unknown = set(raw_fails.keys()) - _ALLOWED_FAILS_KEYS
    if unknown:
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'fails' has unknown keys: {sorted(unknown)}",
            field=f"steps.{step_id}.fails",
        )
    if "errors" not in raw_fails:
        raise BloodEffectsFailure(
            "malformed",
            f"Step {step_id!r} 'fails' requires 'errors' list",
            field=f"steps.{step_id}.fails.errors",
        )
    errors = _validate_ident_list(raw_fails["errors"], field=f"steps.{step_id}.fails.errors")
    return {
        "declared": True,
        "status": "declared",
        "errors": errors,
        "absence_claimable": False,
        "reason": None,
    }


def _check_inline_provide_not_prod(obj: Mapping[str, Any], *, surface: str, context: str) -> None:
    if surface != "prod":
        return
    for key in ("provide", "fake_handlers"):
        val = obj.get(key)
        if val is not None:
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"Test fake override key {key!r} is forbidden on surface='prod' ({context})",
                field=key,
            )


def infer_recipe_step_effects(step: Mapping[str, Any], *, hooks_active: bool = False) -> list[str]:
    """Deterministically infer required effect services from a step definition."""
    require_exact_bool(hooks_active, field="hooks_active")
    effects: set[str] = set()
    if step.get("harness"):
        effects.add("subprocess.exec")

    raw_args = step.get("args")
    args = raw_args if isinstance(raw_args, list) else []
    for raw_arg in args:
        arg = str(raw_arg)
        if arg.startswith("conn:"):
            effects.add("conn.read")
        if "${run_dir}" in arg:
            effects.add("fs.write")
        if _REF_RE.search(arg):
            effects.add("fs.read")
        elif (
            not arg.startswith("-")
            and not arg.startswith("conn:")
            and ("/" in arg or "\\" in arg)
            and "://" not in arg
            and not arg.lstrip().startswith(("{", "["))
            and "${run_dir}" not in arg
        ):
            effects.add("fs.read")

    if "requires_approval" in step and step["requires_approval"] is not None:
        req_app = require_exact_bool(step["requires_approval"], field=f"steps.{step.get('id', 'step')}.requires_approval")
        if req_app:
            effects.add("approval.gate")
    if isinstance(step.get("action_call"), Mapping):
        effects.add("approval.gate")
    inputs = step.get("inputs")
    if isinstance(inputs, Mapping):
        for spec in inputs.values():
            if isinstance(spec, Mapping) and spec.get("port") == "action_proposal/1":
                effects.add("approval.gate")

    if hooks_active:
        effects.add("hooks.exec")

    performed = step.get("performed_effects")
    if performed is not None:
        extra = _validate_ident_list(performed, field=f"steps.{step.get('id', 'step')}.performed_effects")
        effects.update(extra)

    return sorted(effects)


def _validate_step_id(raw_id: Any, *, field: str = "step.id") -> str:
    """Require a non-empty string step id with no leading or trailing whitespace."""
    if not isinstance(raw_id, str) or not raw_id:
        raise BloodEffectsFailure(
            "malformed",
            f"Step missing non-empty string 'id': {raw_id!r}",
            field=field,
        )
    if raw_id != raw_id.strip():
        raise BloodEffectsFailure(
            "malformed",
            f"Step id must not have leading/trailing whitespace: {raw_id!r}",
            field=field,
        )
    return raw_id


def _canonical_step_id(step_id: str) -> str:
    """Collapse internal whitespace and casefold to detect near-duplicate step IDs."""
    return re.sub(r"\s+", " ", step_id).casefold()


def check_step_effects(
    step: Mapping[str, Any],
    *,
    observed_effects: Sequence[str] | None = None,
    strict: bool = True,
    surface: str = "prod",
    hooks_active: bool = False,
) -> dict[str, Any]:
    """Validate one step's ``needs``/``fails`` declarations against inferred and observed effects."""
    strict_val = require_exact_bool(strict, field="strict")
    surf = validate_surface(surface)
    if not isinstance(step, Mapping):
        raise BloodEffectsFailure("malformed", "Step entry must be an object", field="step")
    step_id = _validate_step_id(step.get("id"), field="step.id")

    _check_inline_provide_not_prod(step, surface=surf, context=f"step {step_id!r}")
    needs = parse_step_needs(step.get("needs"), step_id=step_id)
    fails = parse_step_fails(step.get("fails"), step_id=step_id)

    inferred = infer_recipe_step_effects(step, hooks_active=hooks_active)
    observed: list[str] = []
    if observed_effects is not None:
        observed = _validate_ident_list(list(observed_effects), field=f"observed_effects.{step_id}")

    required = sorted(set(inferred) | set(observed))
    declared_services = list(needs["services"])
    undeclared = sorted(set(required) - set(declared_services))

    if (strict_val or needs["declared"]) and undeclared:
        raise BloodEffectsFailure(
            "undeclared_effect",
            f"Step {step_id!r} performs undeclared effect(s): {', '.join(undeclared)}",
            field=f"steps.{step_id}.needs.services",
        )

    return {
        "step_id": step_id,
        "needs_status": "declared" if needs["declared"] else "undeclared",
        "declared_services": declared_services,
        "required_effects": required,
        "undeclared_effects": undeclared,
        "fails_status": fails["status"],
        "declared_errors": fails["errors"],
        "fails_reason": fails["reason"],
        "absence_claimable": False,
    }


def check_recipe_effects(
    recipe: Mapping[str, Any],
    *,
    strict: bool = False,
    surface: str = "prod",
    hooks_active: bool = False,
    observed_by_step: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Audit ``needs``/``fails`` declarations across every step in a recipe."""
    strict_arg = require_exact_bool(strict, field="strict")
    surf = validate_surface(surface)
    require_exact_bool(hooks_active, field="hooks_active")
    if not isinstance(recipe, Mapping):
        raise BloodEffectsFailure("malformed", "Recipe must be an object", field="recipe")

    _check_inline_provide_not_prod(recipe, surface=surf, context=f"recipe {recipe.get('recipe_id', '<unnamed>')!r}")

    recipe_strict = False
    if "effects_strict" in recipe and recipe["effects_strict"] is not None:
        recipe_strict = require_exact_bool(recipe["effects_strict"], field="effects_strict")
    effective_strict = strict_arg or recipe_strict

    raw_steps = recipe.get("steps")
    if not isinstance(raw_steps, list):
        raise BloodEffectsFailure("malformed", "Recipe 'steps' must be a list", field="steps")

    obs_map = observed_by_step or {}
    seen_exact: set[str] = set()
    seen_canonical: dict[str, str] = {}
    validated_steps: list[tuple[str, Mapping[str, Any]]] = []
    for idx, raw_st in enumerate(raw_steps):
        if not isinstance(raw_st, Mapping):
            raise BloodEffectsFailure("malformed", "Each recipe step must be an object", field=f"steps[{idx}]")
        sid = _validate_step_id(raw_st.get("id"), field=f"steps[{idx}].id")
        if sid in seen_exact:
            raise BloodEffectsFailure(
                "duplicate_step_id",
                f"Duplicate step id {sid!r} in recipe",
                field=f"steps[{idx}].id",
            )
        canon = _canonical_step_id(sid)
        if canon in seen_canonical:
            raise BloodEffectsFailure(
                "duplicate_step_id",
                f"Near-duplicate step id {sid!r} collides with {seen_canonical[canon]!r} (case/whitespace-insensitive uniqueness enforced)",
                field=f"steps[{idx}].id",
            )
        seen_exact.add(sid)
        seen_canonical[canon] = sid
        validated_steps.append((sid, raw_st))

    step_audits: list[dict[str, Any]] = []
    unknown_fails_steps: list[str] = []
    undeclared_needs_steps: list[str] = []

    for sid, raw_st in validated_steps:
        audit = check_step_effects(
            raw_st,
            observed_effects=obs_map.get(sid),
            strict=effective_strict,
            surface=surf,
            hooks_active=hooks_active,
        )
        step_audits.append(audit)
        if audit["fails_status"] == "unknown":
            unknown_fails_steps.append(audit["step_id"])
        if audit["needs_status"] == "undeclared":
            undeclared_needs_steps.append(audit["step_id"])

    if not step_audits or len(unknown_fails_steps) == len(step_audits):
        fails_coverage = "unknown"
    elif unknown_fails_steps:
        fails_coverage = "partial"
    else:
        fails_coverage = "declared"

    any_declared = any(
        s["needs_status"] == "declared" or s["fails_status"] == "declared" for s in step_audits
    ) or ("effects_strict" in recipe and recipe["effects_strict"] is not None)

    return {
        "schema": EFFECT_AUDIT_SCHEMA,
        "recipe_id": str(recipe.get("recipe_id") or "recipe-unnamed"),
        "surface": surf,
        "strict": effective_strict,
        "step_count": len(step_audits),
        "any_declared": any_declared,
        "undeclared_needs_steps": undeclared_needs_steps,
        "unknown_fails_steps": unknown_fails_steps,
        "fails_coverage_status": fails_coverage,
        "absence_claimable": False,
        "steps": step_audits,
    }


# ---------------------------------------------------------------------------
# provide-style effect boundary & prod-surface fake isolation
# ---------------------------------------------------------------------------

VALID_HANDLER_KINDS = frozenset({"real", "fake"})
_ALLOWED_HANDLER_DICT_KEYS = frozenset({"service", "handler_kind", "is_fake", "responses", "error_map"})
_ALLOWED_CALL_KEYS = frozenset({"step_id", "service", "operation", "payload"})

_BOUNDARY_STACK: contextvars.ContextVar[tuple["EffectBoundary", ...]] = contextvars.ContextVar(
    "compose_blood_effects_boundary_stack",
    default=(),
)


class EffectError(RuntimeError):
    """Typed failure raised through an ``EffectBoundary`` handler."""

    def __init__(self, error_kind: str, detail: str = "") -> None:
        super().__init__(detail or error_kind)
        self.error_kind = error_kind
        self.detail = detail or error_kind


@dataclass(frozen=True)
class ServiceHandler:
    """Declared handler implementation for one effect service."""

    service: str
    handler_kind: str
    is_fake: bool
    impl: Callable[[str, dict[str, Any]], Any] | None = None
    responses: Mapping[str, Any] | None = None
    error_map: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.service, str) or not _IDENT_RE.match(self.service):
            raise BloodEffectsFailure("malformed", f"Invalid handler service name: {self.service!r}", field="service")
        if not isinstance(self.handler_kind, str) or self.handler_kind not in VALID_HANDLER_KINDS:
            raise BloodEffectsFailure(
                "malformed",
                f"handler_kind must be one of {sorted(VALID_HANDLER_KINDS)}, got {self.handler_kind!r}",
                field="handler_kind",
            )
        exact_fake = require_exact_bool(self.is_fake, field="is_fake")
        if exact_fake != (self.handler_kind == "fake"):
            raise BloodEffectsFailure(
                "malformed",
                f"Handler {self.service!r} has inconsistent handler_kind={self.handler_kind!r} and is_fake={exact_fake!r}",
                field="is_fake",
            )
        if self.responses is not None and not isinstance(self.responses, Mapping):
            raise BloodEffectsFailure("malformed", f"Handler {self.service!r} 'responses' must be a mapping", field="responses")
        if self.error_map is not None and not isinstance(self.error_map, Mapping):
            raise BloodEffectsFailure("malformed", f"Handler {self.service!r} 'error_map' must be a mapping", field="error_map")
        if self.impl is not None:
            if not callable(self.impl):
                raise BloodEffectsFailure("malformed", f"Handler {self.service!r} 'impl' must be callable", field="impl")
            is_fake_callable(self.impl, field=f"handlers.{self.service}.impl.__blood_fake__")

    @property
    def has_canned_responses(self) -> bool:
        """Any declared responses/error_map mapping (including empty {}) is a canned stub."""
        return self.responses is not None or self.error_map is not None

    @property
    def effective_is_fake(self) -> bool:
        """Shape overrides label: canned responses/error_map or fake tag always classify as fake."""
        return (
            self.is_fake
            or self.handler_kind == "fake"
            or self.has_canned_responses
            or is_fake_callable(self.impl, field=f"handlers.{self.service}.impl.__blood_fake__")
        )


def is_fake_callable(fn: Any, *, field: str = "impl.__blood_fake__") -> bool:
    """Return exact boolean ``__blood_fake__`` tag on a callable (reject string-bools)."""
    if fn is None or not hasattr(fn, "__blood_fake__"):
        return False
    return require_exact_bool(fn.__blood_fake__, field=field)


def mark_fake_handler(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Tag a callable as a test fake so prod-surface guards reject it even if unwrapped."""
    fn.__blood_fake__ = True  # type: ignore[attr-defined]
    return fn


def make_fake_handler(
    service: str,
    *,
    impl: Callable[[str, dict[str, Any]], Any] | None = None,
    responses: Mapping[str, Any] | None = None,
    error_map: Mapping[str, str] | None = None,
) -> ServiceHandler:
    """Create a ``provide``-style test-fake handler strictly banned from ``surface='prod'``."""
    wrapped_impl = mark_fake_handler(impl) if impl is not None else None
    return ServiceHandler(
        service=service,
        handler_kind="fake",
        is_fake=True,
        impl=wrapped_impl,
        responses=dict(responses) if responses is not None else None,
        error_map=dict(error_map) if error_map is not None else None,
    )


def make_real_handler(
    service: str,
    *,
    impl: Callable[[str, dict[str, Any]], Any] | None = None,
    responses: Mapping[str, Any] | None = None,
    error_map: Mapping[str, str] | None = None,
) -> ServiceHandler:
    """Create a production-eligible handler declaration (no canned responses/error_map allowed)."""
    if impl is not None and is_fake_callable(impl, field="impl.__blood_fake__"):
        raise BloodEffectsFailure(
            "fake_leak_to_prod",
            f"Cannot wrap a test-fake callable as a real handler for {service!r}",
            field="impl",
        )
    if responses is not None or error_map is not None:
        raise BloodEffectsFailure(
            "fake_leak_to_prod",
            f"Real handler for {service!r} cannot carry canned responses/error_map (use make_fake_handler on surface='test')",
            field="responses" if responses is not None else "error_map",
        )
    return ServiceHandler(
        service=service,
        handler_kind="real",
        is_fake=False,
        impl=impl,
        responses=None,
        error_map=None,
    )


def coerce_service_handler(service: str, raw: Any) -> ServiceHandler:
    """Validate and coerce a ``ServiceHandler``, dict spec, or callable into a ``ServiceHandler``."""
    if isinstance(raw, ServiceHandler):
        if raw.service != service:
            raise BloodEffectsFailure(
                "malformed",
                f"Handler key {service!r} does not match ServiceHandler.service {raw.service!r}",
                field=f"handlers.{service}",
            )
        return raw
    if isinstance(raw, Mapping):
        unknown = set(raw.keys()) - _ALLOWED_HANDLER_DICT_KEYS
        if unknown:
            raise BloodEffectsFailure(
                "malformed",
                f"Handler spec for {service!r} has unknown keys: {sorted(unknown)}",
                field=f"handlers.{service}",
            )
        declared_svc = raw.get("service", service)
        if declared_svc != service:
            raise BloodEffectsFailure(
                "malformed",
                f"Handler key {service!r} does not match spec service {declared_svc!r}",
                field=f"handlers.{service}.service",
            )
        if "is_fake" not in raw:
            raise BloodEffectsFailure(
                "malformed",
                f"Handler spec for {service!r} requires explicit boolean 'is_fake'",
                field=f"handlers.{service}.is_fake",
            )
        is_fake = require_exact_bool(raw["is_fake"], field=f"handlers.{service}.is_fake")
        if "handler_kind" in raw:
            raw_kind = raw["handler_kind"]
            if not isinstance(raw_kind, str) or raw_kind not in VALID_HANDLER_KINDS:
                raise BloodEffectsFailure(
                    "malformed",
                    f"handler_kind for {service!r} must be one of {sorted(VALID_HANDLER_KINDS)}, got {raw_kind!r}",
                    field=f"handlers.{service}.handler_kind",
                )
        else:
            raw_kind = "fake" if is_fake else "real"
        raw_resp: Any = None
        if "responses" in raw:
            raw_resp = raw["responses"]
            if not isinstance(raw_resp, Mapping):
                raise BloodEffectsFailure(
                    "malformed",
                    f"Handler {service!r} 'responses' must be a mapping (got {type(raw_resp).__name__})",
                    field=f"handlers.{service}.responses",
                )
        raw_err: Any = None
        if "error_map" in raw:
            raw_err = raw["error_map"]
            if not isinstance(raw_err, Mapping):
                raise BloodEffectsFailure(
                    "malformed",
                    f"Handler {service!r} 'error_map' must be a mapping (got {type(raw_err).__name__})",
                    field=f"handlers.{service}.error_map",
                )
        return ServiceHandler(
            service=service,
            handler_kind=raw_kind,
            is_fake=is_fake,
            responses=raw_resp,
            error_map=raw_err,
        )
    if callable(raw):
        is_fake_fn = is_fake_callable(raw, field=f"handlers.{service}.__blood_fake__")
        return ServiceHandler(
            service=service,
            handler_kind="fake" if is_fake_fn else "real",
            is_fake=is_fake_fn,
            impl=raw,
        )
    raise BloodEffectsFailure(
        "malformed",
        f"Invalid handler definition for {service!r}: expected ServiceHandler, mapping, or callable",
        field=f"handlers.{service}",
    )


def assert_no_fake_on_prod(
    handlers: Mapping[str, Any] | None,
    *,
    surface: str,
    context: str = "boundary",
) -> None:
    """Refuse any test fake or canned-response handler (and any string-bool ``is_fake``) on ``surface='prod'``."""
    surf = validate_surface(surface)
    if not handlers:
        return
    if not isinstance(handlers, Mapping):
        raise BloodEffectsFailure("malformed", f"Handlers mapping must be an object ({context})", field="handlers")
    for svc, raw in handlers.items():
        handler = coerce_service_handler(str(svc), raw)
        if surf == "prod" and handler.effective_is_fake:
            reason_extra = " (canned responses/error_map present)" if handler.has_canned_responses and not handler.is_fake else ""
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"Fake handler for service {svc!r}{reason_extra} cannot leak onto surface='prod' ({context})",
                field=f"handlers.{svc}",
            )


class EffectBoundary:
    """Typed ``provide``-style effect boundary enforcing ``needs``, ``fails``, and surface isolation."""

    def __init__(
        self,
        *,
        declared_needs: Sequence[str],
        declared_fails: Sequence[str] | None,
        handlers: Mapping[str, Any],
        surface: str = "prod",
        step_id: str = "step",
    ) -> None:
        self.step_id = str(step_id or "step")
        self.surface = validate_surface(surface)
        self.declared_needs = _validate_ident_list(list(declared_needs), field=f"steps.{self.step_id}.needs.services")
        self.declared_fails: list[str] | None = (
            None
            if declared_fails is None
            else _validate_ident_list(list(declared_fails), field=f"steps.{self.step_id}.fails.errors")
        )
        assert_no_fake_on_prod(handlers, surface=self.surface, context=f"step {self.step_id!r}")
        self.handlers: dict[str, ServiceHandler] = {
            str(svc): coerce_service_handler(str(svc), raw) for svc, raw in handlers.items()
        }
        self.call_log: list[dict[str, Any]] = []

    @property
    def fake_services(self) -> list[str]:
        return sorted(svc for svc, h in self.handlers.items() if h.effective_is_fake)

    @property
    def used_fakes(self) -> bool:
        return bool(self.fake_services)

    def perform(
        self,
        service: str,
        operation: str,
        payload: Mapping[str, Any] | None = None,
    ) -> Any:
        """Dispatch an effect call only if declared in ``needs`` and allowed on ``surface``."""
        if not isinstance(service, str) or not _IDENT_RE.match(service):
            raise BloodEffectsFailure("malformed", f"Invalid effect service {service!r}", field="service")
        if not isinstance(operation, str) or not operation.strip():
            raise BloodEffectsFailure("malformed", "Effect operation must be a non-empty string", field="operation")
        if service not in self.declared_needs:
            raise BloodEffectsFailure(
                "undeclared_effect",
                f"Step {self.step_id!r} attempted undeclared effect {service!r} ({operation!r})",
                field=f"steps.{self.step_id}.needs.services",
            )
        handler = self.handlers.get(service)
        if handler is None:
            raise BloodEffectsFailure(
                "missing_handler",
                f"No handler provided for declared service {service!r} in step {self.step_id!r}",
                field=f"handlers.{service}",
            )
        if self.surface == "prod" and handler.effective_is_fake:
            reason_extra = " (canned responses/error_map present)" if handler.has_canned_responses and not handler.is_fake else ""
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"Fake handler for service {service!r}{reason_extra} cannot execute on surface='prod' ({self.step_id!r})",
                field=f"handlers.{service}",
            )
        effective_kind = "fake" if handler.effective_is_fake else "real"

        clean_payload = dict(payload or {})
        payload_sha = sha256_hex(canonical_json(clean_payload))
        try:
            if handler.impl is not None:
                result = handler.impl(operation, clean_payload)
            elif handler.error_map is not None and operation in handler.error_map:
                raise EffectError(str(handler.error_map[operation]), f"simulated {handler.error_map[operation]} on {service}.{operation}")
            elif handler.responses is not None and operation in handler.responses:
                result = handler.responses[operation]
            else:
                raise EffectError("not_found", f"No declarative response for {service}.{operation}")
        except EffectError as exc:
            self.call_log.append({
                "service": service,
                "operation": operation,
                "handler_kind": effective_kind,
                "payload_sha256": payload_sha,
                "outcome": "error",
                "error_kind": exc.error_kind,
            })
            if self.declared_fails is not None and exc.error_kind not in self.declared_fails:
                raise BloodEffectsFailure(
                    "undeclared_failure",
                    f"Step {self.step_id!r} raised undeclared failure {exc.error_kind!r} on {service}.{operation}",
                    field=f"steps.{self.step_id}.fails.errors",
                ) from exc
            raise

        self.call_log.append({
            "service": service,
            "operation": operation,
            "handler_kind": effective_kind,
            "payload_sha256": payload_sha,
            "outcome": "ok",
            "error_kind": None,
        })
        return result

    def summary(self) -> dict[str, Any]:
        fakes = self.fake_services
        used_fakes = bool(fakes)
        return {
            "step_id": self.step_id,
            "surface": self.surface,
            "used_fakes": used_fakes,
            "fake_services": fakes,
            "prod_eligible": self.surface == "prod" and not used_fakes,
            "fails_status": "unknown" if self.declared_fails is None else "declared",
            "declared_errors": list(self.declared_fails) if self.declared_fails is not None else None,
            "call_count": len(self.call_log),
            "call_log": list(self.call_log),
            "absence_claimable": False,
        }


def current_boundary() -> EffectBoundary | None:
    """Return the active ``EffectBoundary`` for this context, or ``None``."""
    stack = _BOUNDARY_STACK.get()
    return stack[-1] if stack else None


@contextmanager
def provide_boundary(
    handlers: Mapping[str, Any],
    *,
    declared_needs: Sequence[str],
    declared_fails: Sequence[str] | None = None,
    surface: str = "test",
    step_id: str = "step",
) -> Iterator[EffectBoundary]:
    """Install a scoped ``provide``-style effect boundary that restores cleanly on exit or error."""
    boundary = EffectBoundary(
        declared_needs=declared_needs,
        declared_fails=declared_fails,
        handlers=handlers,
        surface=surface,
        step_id=step_id,
    )
    prev = _BOUNDARY_STACK.get()
    token = _BOUNDARY_STACK.set((*prev, boundary))
    try:
        yield boundary
    finally:
        _BOUNDARY_STACK.reset(token)


def perform_effect(
    service: str,
    operation: str,
    payload: Mapping[str, Any] | None = None,
) -> Any:
    """Perform an effect through the active ``provide_boundary`` (fail closed if none installed)."""
    boundary = current_boundary()
    if boundary is None:
        raise BloodEffectsFailure(
            "undeclared_effect",
            f"No active EffectBoundary for effect {service!r} ({operation!r})",
            field="boundary",
        )
    return boundary.perform(service, operation, payload)


def verify_prod_surface_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Fail-closed verifier refusing forged, minimal, fake, non-prod, or empty-step reports.

    Unknown keys in ``report`` or ``effects_audit`` are rejected (never ignored).
    Eligibility is re-derived from strict-typed fields and cross-checked against
    ``boundary_summary`` and ``receipt`` when present.
    """
    if not isinstance(report, Mapping):
        raise BloodEffectsFailure("malformed", "Report must be an object", field="report")
    unknown_report = sorted(set(report.keys()) - _ALLOWED_PROD_REPORT_KEYS)
    if unknown_report:
        raise BloodEffectsFailure(
            "malformed",
            f"Report contains unknown key(s) blocking prod-eligible: {unknown_report}",
            field="report",
        )
    if "surface" not in report:
        raise BloodEffectsFailure("malformed", "Report missing required 'surface'", field="surface")
    surf = validate_surface(report["surface"], field="surface")
    if "used_fakes" not in report:
        raise BloodEffectsFailure("malformed", "Report missing required exact boolean 'used_fakes'", field="used_fakes")
    used_fakes = require_exact_bool(report["used_fakes"], field="used_fakes")
    if "prod_eligible" not in report:
        raise BloodEffectsFailure("malformed", "Report missing required exact boolean 'prod_eligible'", field="prod_eligible")
    prod_elig = require_exact_bool(report["prod_eligible"], field="prod_eligible")

    fake_services: list[str] = []
    if "fake_services" in report:
        raw_fakes = report["fake_services"]
        if not isinstance(raw_fakes, list):
            raise BloodEffectsFailure("malformed", "fake_services must be a list", field="fake_services")
        for idx, item in enumerate(raw_fakes):
            if not isinstance(item, str) or not item.strip():
                raise BloodEffectsFailure(
                    "malformed",
                    f"fake_services[{idx}] must be a non-empty string",
                    field=f"fake_services[{idx}]",
                )
            fake_services.append(item)

    if "absence_claimable" in report:
        abs_claim = require_exact_bool(report["absence_claimable"], field="absence_claimable")
        if abs_claim:
            raise BloodEffectsFailure(
                "integrity",
                "Report may not claim absence_claimable=True",
                field="absence_claimable",
                integrity_check="absence_claimable",
            )

    if "effects_audit" not in report:
        raise BloodEffectsFailure("malformed", "Report missing required dict 'effects_audit'", field="effects_audit")
    effects_audit = report["effects_audit"]
    if not isinstance(effects_audit, Mapping):
        raise BloodEffectsFailure("malformed", "effects_audit must be a dict object", field="effects_audit")
    unknown_audit = sorted(set(effects_audit.keys()) - _ALLOWED_EFFECTS_AUDIT_KEYS)
    if unknown_audit:
        raise BloodEffectsFailure(
            "malformed",
            f"effects_audit contains unknown key(s) blocking prod-eligible: {unknown_audit}",
            field="effects_audit",
        )
    if "step_count" not in effects_audit:
        raise BloodEffectsFailure("malformed", "effects_audit missing required 'step_count'", field="effects_audit.step_count")
    step_count = require_exact_int(
        effects_audit["step_count"],
        field="effects_audit.step_count",
        minimum=0,
        maximum=MAX_AUDITED_STEPS,
    )
    if step_count == 0:
        raise BloodEffectsFailure(
            "selection",
            "Report with empty steps (step_count=0) is not prod-eligible",
            field="effects_audit.step_count",
        )
    if "steps" in effects_audit:
        audit_steps = effects_audit["steps"]
        if not isinstance(audit_steps, list):
            raise BloodEffectsFailure("malformed", "effects_audit.steps must be a list", field="effects_audit.steps")
        if len(audit_steps) != step_count:
            raise BloodEffectsFailure(
                "integrity",
                f"effects_audit.step_count ({step_count}) does not match len(steps) ({len(audit_steps)})",
                field="effects_audit.step_count",
                integrity_check="step_count",
            )
    if "surface" in effects_audit:
        audit_surf = validate_surface(effects_audit["surface"], field="effects_audit.surface")
        if audit_surf != "prod":
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"effects_audit surface must be 'prod', got {audit_surf!r}",
                field="effects_audit.surface",
            )
    if "absence_claimable" in effects_audit:
        audit_abs = require_exact_bool(effects_audit["absence_claimable"], field="effects_audit.absence_claimable")
        if audit_abs:
            raise BloodEffectsFailure(
                "integrity",
                "effects_audit may not claim absence_claimable=True",
                field="effects_audit.absence_claimable",
                integrity_check="absence_claimable",
            )

    if surf != "prod" or used_fakes or fake_services:
        raise BloodEffectsFailure(
            "fake_leak_to_prod",
            f"Report is not prod-eligible (surface={surf!r}, used_fakes={used_fakes}, fake_services={fake_services})",
            field="surface",
        )

    boundary_summary: Mapping[str, Any] | None = None
    if "boundary_summary" in report:
        raw_bs = report["boundary_summary"]
        if not isinstance(raw_bs, Mapping):
            raise BloodEffectsFailure("malformed", "boundary_summary must be a dict object", field="boundary_summary")
        boundary_summary = raw_bs
        if "surface" in boundary_summary and validate_surface(boundary_summary["surface"], field="boundary_summary.surface") != "prod":
            raise BloodEffectsFailure("fake_leak_to_prod", "boundary_summary surface must be 'prod'", field="boundary_summary.surface")
        if "used_fakes" in boundary_summary and require_exact_bool(boundary_summary["used_fakes"], field="boundary_summary.used_fakes"):
            raise BloodEffectsFailure("fake_leak_to_prod", "boundary_summary indicates fakes used on prod", field="boundary_summary.used_fakes")
        if "fake_services" in boundary_summary:
            bs_fakes = boundary_summary["fake_services"]
            if not isinstance(bs_fakes, list):
                raise BloodEffectsFailure("malformed", "boundary_summary.fake_services must be a list", field="boundary_summary.fake_services")
            if bs_fakes:
                raise BloodEffectsFailure("fake_leak_to_prod", f"boundary_summary lists fake_services on prod: {bs_fakes}", field="boundary_summary.fake_services")
        if "prod_eligible" in boundary_summary and not require_exact_bool(boundary_summary["prod_eligible"], field="boundary_summary.prod_eligible"):
            raise BloodEffectsFailure("selection", "boundary_summary is marked prod_eligible=False", field="boundary_summary.prod_eligible")

    if "receipt" in report:
        raw_rec = report["receipt"]
        if not isinstance(raw_rec, Mapping):
            raise BloodEffectsFailure("malformed", "receipt must be a dict object", field="receipt")
        verify_blood_effects_receipt(raw_rec)
        rec_surf = validate_surface(raw_rec.get("surface"), field="receipt.surface")
        rec_fakes = require_exact_bool(raw_rec.get("used_fakes"), field="receipt.used_fakes")
        rec_fake_svcs = raw_rec.get("fake_services")
        if not isinstance(rec_fake_svcs, list):
            raise BloodEffectsFailure("malformed", "receipt.fake_services must be a list", field="receipt.fake_services")
        rec_elig = require_exact_bool(raw_rec.get("prod_eligible"), field="receipt.prod_eligible")
        if rec_surf != "prod" or rec_fakes or rec_fake_svcs:
            raise BloodEffectsFailure("fake_leak_to_prod", "Sealed receipt is not prod-eligible", field="receipt.surface")
        if not rec_elig:
            raise BloodEffectsFailure("selection", "Sealed receipt is marked prod_eligible=False", field="receipt.prod_eligible")
        if "effects_audit_sha256" in raw_rec:
            actual_ea_sha = sha256_hex(canonical_json(effects_audit))
            if raw_rec["effects_audit_sha256"] != actual_ea_sha:
                raise BloodEffectsFailure(
                    "integrity",
                    "effects_audit digest does not match sealed receipt effects_audit_sha256",
                    field="effects_audit",
                    integrity_check="effects_audit_sha256",
                )
        if boundary_summary is not None and "boundary_sha256" in raw_rec:
            actual_bs_sha = sha256_hex(canonical_json(boundary_summary))
            if raw_rec["boundary_sha256"] != actual_bs_sha:
                raise BloodEffectsFailure(
                    "integrity",
                    "boundary_summary digest does not match sealed receipt boundary_sha256",
                    field="boundary_summary",
                    integrity_check="boundary_sha256",
                )

    derived_eligible = surf == "prod" and not used_fakes and not fake_services and step_count >= 1
    if not derived_eligible:
        raise BloodEffectsFailure("fake_leak_to_prod", "Derived prod eligibility is False", field="prod_eligible")
    if prod_elig is not True:
        raise BloodEffectsFailure(
            "selection",
            "Report is marked prod_eligible=False (contradicts derived eligibility or non-prod)",
            field="prod_eligible",
        )
    return {
        "verified": True,
        "surface": surf,
        "used_fakes": False,
        "prod_eligible": True,
        "step_count": step_count,
    }


def run_step_with_boundary(
    step_spec: Mapping[str, Any],
    handlers: Mapping[str, Any],
    *,
    calls: Sequence[Mapping[str, Any]] | None = None,
    surface: str = "prod",
) -> dict[str, Any]:
    """Execute declarative boundary calls for one step through ``provide_boundary``."""
    step_id = str(step_spec.get("id") or "step")
    needs = parse_step_needs(step_spec.get("needs"), step_id=step_id)
    fails = parse_step_fails(step_spec.get("fails"), step_id=step_id)
    results: list[dict[str, Any]] = []
    with provide_boundary(
        handlers,
        declared_needs=needs["services"],
        declared_fails=fails["errors"],
        surface=surface,
        step_id=step_id,
    ) as boundary:
        for idx, raw_call in enumerate(calls or ()):
            if not isinstance(raw_call, Mapping):
                raise BloodEffectsFailure("malformed", f"boundary_calls[{idx}] must be an object", field=f"boundary_calls[{idx}]")
            unknown = set(raw_call.keys()) - _ALLOWED_CALL_KEYS
            if unknown:
                raise BloodEffectsFailure(
                    "malformed",
                    f"boundary_calls[{idx}] has unknown keys: {sorted(unknown)}",
                    field=f"boundary_calls[{idx}]",
                )
            svc = str(raw_call.get("service") or "")
            op = str(raw_call.get("operation") or "")
            payload = raw_call.get("payload")
            if payload is not None and not isinstance(payload, Mapping):
                raise BloodEffectsFailure("malformed", f"boundary_calls[{idx}].payload must be an object", field=f"boundary_calls[{idx}].payload")
            val = boundary.perform(svc, op, payload)
            results.append({"service": svc, "operation": op, "result": val})
        summary = boundary.summary()
    return {**summary, "results": results}


# ---------------------------------------------------------------------------
# Deterministic property-test gate with shrinking & receipt-bound replay
# ---------------------------------------------------------------------------

PROPERTY_GATE_SCHEMA = "compose_core.property_gate/1"
REPLAY_TOKEN_SCHEMA = "compose_core.property_replay_token/1"

DEFAULT_PROPERTY_TRIALS = 50
MAX_PROPERTY_TRIALS = 500
DEFAULT_MAX_SHRINK_STEPS = 200
MAX_SHRINK_STEPS = 1000
DEFAULT_TEXT_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789 _-"

_ALLOWED_PROPERTY_GATE_KEYS = frozenset({"require_all_pass", "properties"})
_ALLOWED_PROPERTY_SPEC_KEYS = frozenset({
    "property_id",
    "seed",
    "trials",
    "max_shrink_steps",
    "allow_property_failure",
    "generator",
    "invariant",
})
_ALLOWED_REPLAY_TOKEN_KEYS = frozenset({
    "schema",
    "property_id",
    "seed",
    "case_index",
    "generator_spec_sha256",
    "counterexample_sha256",
    "shrunk_counterexample",
    "shrink_steps",
    "token_id",
    "receipt_id",
    "receipt_binding_sha256",
})
_ALLOWED_MANIFEST_KEYS = frozenset({
    "schema",
    "case_id",
    "surface",
    "strict_effects",
    "fail_on_unknown_fails",
    "steps",
    "boundary_handlers",
    "boundary_calls",
    "property_gate",
})
_RECEIPT_ID_PREFIXES = ("blef:", "compb:")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_generator_spec(spec: Any, *, field: str = "generator") -> dict[str, Any]:
    if not isinstance(spec, Mapping):
        raise BloodEffectsFailure("malformed", f"{field} must be an object", field=field)
    gtype = spec.get("type")
    if gtype == "int":
        unknown = set(spec.keys()) - {"type", "min", "max"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (int) has unknown keys: {sorted(unknown)}", field=field)
        lo = require_exact_int(spec.get("min", 0), field=f"{field}.min")
        hi = require_exact_int(spec.get("max", 100), field=f"{field}.max")
        if lo > hi:
            raise BloodEffectsFailure("malformed", f"{field}.min ({lo}) must be <= max ({hi})", field=field)
        return {"type": "int", "min": lo, "max": hi}
    if gtype == "bool":
        unknown = set(spec.keys()) - {"type"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (bool) has unknown keys: {sorted(unknown)}", field=field)
        return {"type": "bool"}
    if gtype == "text":
        unknown = set(spec.keys()) - {"type", "min_len", "max_len", "alphabet"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (text) has unknown keys: {sorted(unknown)}", field=field)
        min_len = require_exact_int(spec.get("min_len", 0), field=f"{field}.min_len", minimum=0, maximum=256)
        max_len = require_exact_int(spec.get("max_len", 16), field=f"{field}.max_len", minimum=0, maximum=256)
        if min_len > max_len:
            raise BloodEffectsFailure("malformed", f"{field}.min_len ({min_len}) must be <= max_len ({max_len})", field=field)
        alphabet = spec.get("alphabet", DEFAULT_TEXT_ALPHABET)
        if not isinstance(alphabet, str) or not alphabet:
            raise BloodEffectsFailure("malformed", f"{field}.alphabet must be a non-empty string", field=f"{field}.alphabet")
        return {"type": "text", "min_len": min_len, "max_len": max_len, "alphabet": alphabet}
    if gtype == "list":
        unknown = set(spec.keys()) - {"type", "element", "min_len", "max_len"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (list) has unknown keys: {sorted(unknown)}", field=field)
        if "element" not in spec:
            raise BloodEffectsFailure("malformed", f"{field} (list) requires 'element' spec", field=f"{field}.element")
        min_len = require_exact_int(spec.get("min_len", 0), field=f"{field}.min_len", minimum=0, maximum=64)
        max_len = require_exact_int(spec.get("max_len", 8), field=f"{field}.max_len", minimum=0, maximum=64)
        if min_len > max_len:
            raise BloodEffectsFailure("malformed", f"{field}.min_len ({min_len}) must be <= max_len ({max_len})", field=field)
        return {
            "type": "list",
            "element": _validate_generator_spec(spec["element"], field=f"{field}.element"),
            "min_len": min_len,
            "max_len": max_len,
        }
    if gtype == "dict":
        unknown = set(spec.keys()) - {"type", "fields"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (dict) has unknown keys: {sorted(unknown)}", field=field)
        raw_fields = spec.get("fields")
        if not isinstance(raw_fields, Mapping) or not raw_fields:
            raise BloodEffectsFailure("malformed", f"{field} (dict) requires non-empty 'fields' mapping", field=f"{field}.fields")
        clean_fields = {
            str(k): _validate_generator_spec(v, field=f"{field}.fields.{k}")
            for k, v in sorted(raw_fields.items())
        }
        return {"type": "dict", "fields": clean_fields}
    if gtype == "one_of":
        unknown = set(spec.keys()) - {"type", "choices"}
        if unknown:
            raise BloodEffectsFailure("malformed", f"{field} (one_of) has unknown keys: {sorted(unknown)}", field=field)
        choices = spec.get("choices")
        if not isinstance(choices, list) or not choices:
            raise BloodEffectsFailure("malformed", f"{field} (one_of) requires non-empty 'choices' list", field=f"{field}.choices")
        return {"type": "one_of", "choices": list(choices)}
    raise BloodEffectsFailure("malformed", f"Unsupported generator type at {field}: {gtype!r}", field=field)


def generate_value(spec: Mapping[str, Any], rng: random.Random) -> Any:
    """Deterministically generate one value from a validated pure-stdlib generator spec."""
    clean = _validate_generator_spec(spec)
    gtype = clean["type"]
    if gtype == "int":
        return rng.randint(clean["min"], clean["max"])
    if gtype == "bool":
        return bool(rng.randint(0, 1))
    if gtype == "text":
        length = rng.randint(clean["min_len"], clean["max_len"])
        alphabet = clean["alphabet"]
        return "".join(alphabet[rng.randrange(len(alphabet))] for _ in range(length))
    if gtype == "list":
        length = rng.randint(clean["min_len"], clean["max_len"])
        return [generate_value(clean["element"], rng) for _ in range(length)]
    if gtype == "dict":
        return {k: generate_value(sub_spec, rng) for k, sub_spec in sorted(clean["fields"].items())}
    if gtype == "one_of":
        return clean["choices"][rng.randrange(len(clean["choices"]))]
    raise BloodEffectsFailure("malformed", f"Unsupported generator type: {gtype!r}", field="generator.type")


def _value_size_key(value: Any, spec: Mapping[str, Any]) -> tuple[int, str]:
    gtype = spec.get("type")
    if gtype == "int" and isinstance(value, int) and not isinstance(value, bool):
        lo = int(spec.get("min", 0))
        hi = int(spec.get("max", 100))
        target = 0 if lo <= 0 <= hi else (lo if abs(lo) <= abs(hi) else hi)
        return (abs(value - target), canonical_json(value))
    if gtype == "bool" and isinstance(value, bool):
        return (1 if value else 0, canonical_json(value))
    if gtype == "text" and isinstance(value, str):
        return (len(value), value)
    if gtype == "list" and isinstance(value, list):
        elem_spec = spec.get("element") or {}
        elem_weight = sum(_value_size_key(el, elem_spec)[0] for el in value)
        return (len(value) * 1000 + elem_weight, canonical_json(value))
    if gtype == "dict" and isinstance(value, Mapping):
        fields = spec.get("fields") or {}
        weight = sum(_value_size_key(value[k], fields[k])[0] for k in sorted(fields) if k in value)
        return (weight, canonical_json(value))
    if gtype == "one_of":
        choices = spec.get("choices") or []
        idx = choices.index(value) if value in choices else len(choices)
        return (idx, canonical_json(value))
    return (len(canonical_json(value)), canonical_json(value))


def shrink_candidates(value: Any, spec: Mapping[str, Any]) -> list[Any]:
    """Yield deterministic strictly-smaller shrink candidates for one value."""
    clean = _validate_generator_spec(spec)
    gtype = clean["type"]
    cands: list[Any] = []
    seen_keys: set[str] = {canonical_json(value)}

    def _add(cand: Any) -> None:
        key = canonical_json(cand)
        if key not in seen_keys:
            seen_keys.add(key)
            cands.append(cand)

    if gtype == "int":
        lo, hi = clean["min"], clean["max"]
        target = 0 if lo <= 0 <= hi else (lo if abs(lo) <= abs(hi) else hi)
        if value != target:
            _add(target)
            diff = value - target
            step = abs(diff)
            while step > 1:
                step = step // 2
                cand_from_target = target + (step if diff > 0 else -step)
                if lo <= cand_from_target <= hi:
                    _add(cand_from_target)
                cand_from_value = value - (step if diff > 0 else -step)
                if lo <= cand_from_value <= hi:
                    _add(cand_from_value)
            toward = value - 1 if diff > 0 else value + 1
            if lo <= toward <= hi:
                _add(toward)
        return cands

    if gtype == "bool":
        if value is True:
            _add(False)
        return cands

    if gtype == "text":
        min_len = clean["min_len"]
        alphabet = clean["alphabet"]
        n = len(value)
        if n > min_len:
            _add(value[:min_len])
            mid = max(min_len, n // 2)
            _add(value[:mid])
            _add(value[n - mid :])
            for i in range(n):
                _add(value[:i] + value[i + 1 :])
        base_ch = alphabet[0]
        for i, ch in enumerate(value):
            if ch != base_ch:
                _add(value[:i] + base_ch + value[i + 1 :])
        return cands

    if gtype == "list":
        min_len = clean["min_len"]
        elem_spec = clean["element"]
        n = len(value)
        if n > min_len:
            _add(value[:min_len])
            mid = max(min_len, n // 2)
            _add(value[:mid])
            _add(value[n - mid :])
            for i in range(n):
                _add(value[:i] + value[i + 1 :])
        for i, el in enumerate(value):
            for el_cand in shrink_candidates(el, elem_spec):
                _add(value[:i] + [el_cand] + value[i + 1 :])
        return cands

    if gtype == "dict":
        fields = clean["fields"]
        for k in sorted(fields):
            if k not in value:
                continue
            for val_cand in shrink_candidates(value[k], fields[k]):
                nxt = dict(value)
                nxt[k] = val_cand
                _add(nxt)
        return cands

    if gtype == "one_of":
        choices = clean["choices"]
        if value in choices:
            idx = choices.index(value)
            for earlier in choices[:idx]:
                _add(earlier)
        return cands

    return cands


def _safe_holds(predicate: Callable[[Any], bool], value: Any) -> tuple[bool, str | None]:
    try:
        passed = bool(predicate(value))
        return passed, None if passed else "predicate_returned_false"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def shrink_counterexample(
    initial_value: Any,
    spec: Mapping[str, Any],
    predicate: Callable[[Any], bool],
    *,
    max_steps: int = DEFAULT_MAX_SHRINK_STEPS,
) -> dict[str, Any]:
    """Deterministically shrink a failing counterexample within ``max_steps`` evaluations."""
    limit = require_exact_int(max_steps, field="max_shrink_steps", minimum=0, maximum=MAX_SHRINK_STEPS)
    clean_spec = _validate_generator_spec(spec)
    cur = initial_value
    cur_size = _value_size_key(cur, clean_spec)
    shrink_steps = 0
    attempts = 0
    seen_passed: set[str] = set()

    while attempts < limit:
        improved = False
        for cand in shrink_candidates(cur, clean_spec):
            if attempts >= limit:
                break
            cand_key = canonical_json(cand)
            if cand_key in seen_passed:
                continue
            cand_size = _value_size_key(cand, clean_spec)
            if cand_size >= cur_size:
                continue
            attempts += 1
            holds, _err = _safe_holds(predicate, cand)
            if not holds:
                cur = cand
                cur_size = cand_size
                shrink_steps += 1
                improved = True
                break
            seen_passed.add(cand_key)
        if not improved:
            break

    return {
        "initial_counterexample": initial_value,
        "shrunk_counterexample": cur,
        "shrink_steps": shrink_steps,
        "shrink_attempts": attempts,
        "minimality_status": "bounded_deterministic_shrink",
        "absence_claimable": False,
    }


def _compile_invariant(spec: Any, *, field: str = "invariant") -> Callable[[Any], bool]:
    """Compile a closed declarative invariant spec (zero ``eval``/``exec``)."""
    if not isinstance(spec, Mapping):
        raise BloodEffectsFailure("malformed", f"{field} must be an object", field=field)
    kind = spec.get("kind")
    if kind == "int_lte":
        limit = require_exact_int(spec.get("limit"), field=f"{field}.limit")
        return lambda v: isinstance(v, int) and not isinstance(v, bool) and v <= limit
    if kind == "int_gte":
        limit = require_exact_int(spec.get("limit"), field=f"{field}.limit")
        return lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= limit
    if kind == "int_between":
        lo = require_exact_int(spec.get("min"), field=f"{field}.min")
        hi = require_exact_int(spec.get("max"), field=f"{field}.max")
        return lambda v: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi
    if kind == "text_no_substring":
        forb = spec.get("forbidden")
        if not isinstance(forb, str) or not forb:
            raise BloodEffectsFailure("malformed", f"{field}.forbidden must be a non-empty string", field=f"{field}.forbidden")
        return lambda v: isinstance(v, str) and forb not in v
    if kind == "text_max_len":
        max_len = require_exact_int(spec.get("max_len"), field=f"{field}.max_len", minimum=0)
        return lambda v: isinstance(v, str) and len(v) <= max_len
    if kind == "list_sum_lte":
        limit = require_exact_int(spec.get("limit"), field=f"{field}.limit")
        return lambda v: isinstance(v, list) and all(isinstance(x, int) and not isinstance(x, bool) for x in v) and sum(v) <= limit
    if kind == "list_unique":
        return lambda v: isinstance(v, list) and len(v) == len({canonical_json(x) for x in v})
    if kind == "list_non_empty":
        return lambda v: isinstance(v, list) and len(v) > 0
    if kind == "dict_field_gte":
        fname = spec.get("field")
        if not isinstance(fname, str) or not fname:
            raise BloodEffectsFailure("malformed", f"{field}.field must be a non-empty string", field=f"{field}.field")
        limit = require_exact_int(spec.get("limit"), field=f"{field}.limit")
        return lambda v: isinstance(v, Mapping) and isinstance(v.get(fname), int) and not isinstance(v.get(fname), bool) and v[fname] >= limit
    if kind == "dict_sum_fields_lte":
        fnames = spec.get("fields")
        if not isinstance(fnames, list) or not fnames or not all(isinstance(f, str) and f for f in fnames):
            raise BloodEffectsFailure("malformed", f"{field}.fields must be a non-empty list of strings", field=f"{field}.fields")
        limit = require_exact_int(spec.get("limit"), field=f"{field}.limit")
        return lambda v: isinstance(v, Mapping) and all(isinstance(v.get(f), int) and not isinstance(v.get(f), bool) for f in fnames) and sum(v[f] for f in fnames) <= limit
    raise BloodEffectsFailure("malformed", f"Unsupported invariant kind at {field}: {kind!r}", field=field)


def _compute_replay_token_id(token_core: Mapping[str, Any]) -> str:
    return "rpl:" + sha256_hex(canonical_json(token_core))


def _compute_receipt_binding(
    *,
    token_id: str,
    receipt_id: str,
    property_id: str,
    seed: int,
    case_index: int,
    counterexample_sha256: str,
) -> str:
    return "rplb:" + sha256_hex(
        canonical_json({
            "token_id": token_id,
            "receipt_id": receipt_id,
            "property_id": property_id,
            "seed": seed,
            "case_index": case_index,
            "counterexample_sha256": counterexample_sha256,
        })
    )


def mint_replay_token(
    *,
    property_id: str,
    seed: int,
    case_index: int,
    generator_spec: Mapping[str, Any],
    shrunk_counterexample: Any,
    shrink_steps: int,
    receipt_id: str | None = None,
) -> dict[str, Any]:
    """Mint a canonical SHA-256 replay token optionally bound to a sealed receipt ID."""
    if not isinstance(property_id, str) or not _IDENT_RE.match(property_id):
        raise BloodEffectsFailure("malformed", f"Invalid property_id: {property_id!r}", field="property_id")
    exact_seed = require_exact_int(seed, field="seed")
    exact_case = require_exact_int(case_index, field="case_index", minimum=0)
    exact_steps = require_exact_int(shrink_steps, field="shrink_steps", minimum=0)
    clean_spec = _validate_generator_spec(generator_spec)
    gen_sha = sha256_hex(canonical_json(clean_spec))
    ce_sha = sha256_hex(canonical_json(shrunk_counterexample))
    core: dict[str, Any] = {
        "schema": REPLAY_TOKEN_SCHEMA,
        "property_id": property_id,
        "seed": exact_seed,
        "case_index": exact_case,
        "generator_spec_sha256": gen_sha,
        "counterexample_sha256": ce_sha,
        "shrunk_counterexample": shrunk_counterexample,
        "shrink_steps": exact_steps,
    }
    token_id = _compute_replay_token_id(core)
    tok: dict[str, Any] = {**core, "token_id": token_id}
    if receipt_id is not None:
        tok = bind_replay_token_to_receipt(tok, receipt_id)
    return tok


def bind_replay_token_to_receipt(token: Mapping[str, Any], receipt_id: str) -> dict[str, Any]:
    """Bind an existing replay token to a sealed ``blef:`` or ``compb:`` receipt ID."""
    if not isinstance(receipt_id, str) or not receipt_id.startswith(_RECEIPT_ID_PREFIXES):
        raise BloodEffectsFailure("forged_replay", f"Invalid receipt_id for replay binding: {receipt_id!r}", field="receipt_id")
    digest_part = receipt_id.split(":", 1)[1]
    if not _HEX64_RE.match(digest_part):
        raise BloodEffectsFailure("forged_replay", f"Malformed receipt digest in {receipt_id!r}", field="receipt_id")
    tok_id = str(token.get("token_id") or "")
    binding = _compute_receipt_binding(
        token_id=tok_id,
        receipt_id=receipt_id,
        property_id=str(token.get("property_id") or ""),
        seed=require_exact_int(token.get("seed"), field="token.seed"),
        case_index=require_exact_int(token.get("case_index"), field="token.case_index", minimum=0),
        counterexample_sha256=str(token.get("counterexample_sha256") or ""),
    )
    return {
        **dict(token),
        "receipt_id": receipt_id,
        "receipt_binding_sha256": binding,
    }


def _compute_blood_receipt_id(core_body: Mapping[str, Any]) -> str:
    return "blef:" + sha256_hex(canonical_json(core_body))


def verify_blood_effects_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a sealed ``compose_core.blood_effects_receipt/1`` checksum."""
    if not isinstance(receipt, Mapping) or receipt.get("schema") != BLOOD_EFFECTS_RECEIPT_SCHEMA:
        raise BloodEffectsFailure("malformed", f"Not a {BLOOD_EFFECTS_RECEIPT_SCHEMA} payload", field="receipt.schema")
    rid = receipt.get("receipt_id")
    if not isinstance(rid, str) or not rid.startswith("blef:"):
        raise BloodEffectsFailure("integrity", "Blood-effects receipt missing blef: receipt_id", integrity_check="receipt_id")
    core = {k: v for k, v in receipt.items() if k != "receipt_id"}
    expected = _compute_blood_receipt_id(core)
    if rid != expected:
        raise BloodEffectsFailure(
            "integrity",
            f"Blood-effects receipt checksum mismatch: {rid} != {expected}",
            integrity_check="receipt_id",
        )
    return {
        "verified": True,
        "receipt_id": rid,
        "schema": BLOOD_EFFECTS_RECEIPT_SCHEMA,
        "surface": receipt.get("surface"),
    }


def _verify_any_receipt_checksum(receipt: Mapping[str, Any]) -> str:
    schema = receipt.get("schema")
    rid = receipt.get("receipt_id")
    if not isinstance(rid, str) or not rid.startswith(_RECEIPT_ID_PREFIXES):
        raise BloodEffectsFailure("forged_replay", f"Receipt missing valid blef:/compb: receipt_id: {rid!r}", integrity_check="receipt_id")
    if schema == BLOOD_EFFECTS_RECEIPT_SCHEMA:
        verify_blood_effects_receipt(receipt)
        return rid
    if schema == "compose_core.receipt/1":
        expected = "compb:" + sha256_hex(canonical_json({k: v for k, v in receipt.items() if k != "receipt_id"}))
        if rid != expected:
            raise BloodEffectsFailure(
                "forged_replay",
                f"Composition receipt checksum mismatch during replay verification: {rid} != {expected}",
                integrity_check="receipt_id",
            )
        return rid
    raise BloodEffectsFailure("forged_replay", f"Unsupported receipt schema for replay verification: {schema!r}", field="receipt.schema")


def verify_replay_token(
    token: Mapping[str, Any],
    *,
    receipt: Mapping[str, Any] | None = None,
    require_receipt: bool = True,
) -> dict[str, Any]:
    """Verify a replay token's structure, self-hash, receipt binding, and presence in the sealed receipt."""
    req_rec = require_exact_bool(require_receipt, field="require_receipt")
    if not isinstance(token, Mapping):
        raise BloodEffectsFailure("malformed", "Replay token must be an object", field="token")
    unknown = set(token.keys()) - _ALLOWED_REPLAY_TOKEN_KEYS
    if unknown:
        raise BloodEffectsFailure("malformed", f"Replay token has unknown keys: {sorted(unknown)}", field="token")
    if token.get("schema") != REPLAY_TOKEN_SCHEMA:
        raise BloodEffectsFailure("malformed", f"Replay token schema must be {REPLAY_TOKEN_SCHEMA!r}", field="token.schema")

    prop_id = token.get("property_id")
    if not isinstance(prop_id, str) or not _IDENT_RE.match(prop_id):
        raise BloodEffectsFailure("malformed", f"Invalid token property_id: {prop_id!r}", field="token.property_id")
    seed = require_exact_int(token.get("seed"), field="token.seed")
    case_index = require_exact_int(token.get("case_index"), field="token.case_index", minimum=0)
    shrink_steps = require_exact_int(token.get("shrink_steps"), field="token.shrink_steps", minimum=0)
    gen_sha = token.get("generator_spec_sha256")
    if not isinstance(gen_sha, str) or not _HEX64_RE.match(gen_sha):
        raise BloodEffectsFailure("forged_replay", "Invalid generator_spec_sha256", integrity_check="generator_spec_sha256")
    ce_sha = token.get("counterexample_sha256")
    if not isinstance(ce_sha, str) or not _HEX64_RE.match(ce_sha):
        raise BloodEffectsFailure("forged_replay", "Invalid counterexample_sha256", integrity_check="counterexample_sha256")

    actual_ce_sha = sha256_hex(canonical_json(token.get("shrunk_counterexample")))
    if ce_sha != actual_ce_sha:
        raise BloodEffectsFailure(
            "forged_replay",
            f"Replay token counterexample digest mismatch: {ce_sha} != {actual_ce_sha}",
            integrity_check="counterexample_sha256",
        )

    core = {
        "schema": REPLAY_TOKEN_SCHEMA,
        "property_id": prop_id,
        "seed": seed,
        "case_index": case_index,
        "generator_spec_sha256": gen_sha,
        "counterexample_sha256": ce_sha,
        "shrunk_counterexample": token.get("shrunk_counterexample"),
        "shrink_steps": shrink_steps,
    }
    tok_id = token.get("token_id")
    expected_tok_id = _compute_replay_token_id(core)
    if not isinstance(tok_id, str) or tok_id != expected_tok_id:
        raise BloodEffectsFailure(
            "forged_replay",
            f"Replay token_id mismatch: {tok_id!r} != {expected_tok_id!r}",
            integrity_check="token_id",
        )

    if req_rec and receipt is None:
        raise BloodEffectsFailure(
            "forged_replay",
            "Sealed receipt is required to verify replay token binding",
            integrity_check="receipt_id",
        )

    bound_receipt_id = token.get("receipt_id")
    binding_sha = token.get("receipt_binding_sha256")
    if bound_receipt_id is not None or binding_sha is not None or receipt is not None:
        if not isinstance(bound_receipt_id, str) or not bound_receipt_id.startswith(_RECEIPT_ID_PREFIXES):
            raise BloodEffectsFailure("forged_replay", f"Invalid bound receipt_id: {bound_receipt_id!r}", integrity_check="receipt_id")
        if not isinstance(binding_sha, str) or not binding_sha.startswith("rplb:"):
            raise BloodEffectsFailure("forged_replay", f"Invalid receipt_binding_sha256: {binding_sha!r}", integrity_check="receipt_binding_sha256")
        expected_binding = _compute_receipt_binding(
            token_id=tok_id,
            receipt_id=bound_receipt_id,
            property_id=prop_id,
            seed=seed,
            case_index=case_index,
            counterexample_sha256=ce_sha,
        )
        if binding_sha != expected_binding:
            raise BloodEffectsFailure(
                "forged_replay",
                f"Replay token receipt_binding_sha256 mismatch: {binding_sha} != {expected_binding}",
                integrity_check="receipt_binding_sha256",
            )

    if receipt is not None:
        verified_rid = _verify_any_receipt_checksum(receipt)
        if bound_receipt_id != verified_rid:
            raise BloodEffectsFailure(
                "forged_replay",
                f"Replay token receipt_id {bound_receipt_id!r} does not match receipt {verified_rid!r}",
                integrity_check="receipt_id",
            )
        pg = receipt.get("property_gate")
        if not isinstance(pg, Mapping):
            raise BloodEffectsFailure("forged_replay", "Receipt lacks sealed property_gate block", integrity_check="property_gate")
        token_ids = pg.get("replay_token_ids") or []
        token_digests = pg.get("replay_token_digests") or {}
        if tok_id not in token_ids:
            raise BloodEffectsFailure(
                "forged_replay",
                f"Replay token {tok_id!r} is not recorded in receipt {verified_rid!r}",
                integrity_check="replay_token_ids",
            )
        if token_digests.get(tok_id) != ce_sha:
            raise BloodEffectsFailure(
                "forged_replay",
                f"Replay token {tok_id!r} counterexample digest not bound to receipt {verified_rid!r}",
                integrity_check="replay_token_digests",
            )

    return {
        "verified": True,
        "token_id": tok_id,
        "property_id": prop_id,
        "seed": seed,
        "case_index": case_index,
        "receipt_id": bound_receipt_id,
        "counterexample_sha256": ce_sha,
        "integrity_kind": "unkeyed_sha256_binding",
    }


def replay_property_failure(
    token: Mapping[str, Any],
    predicate: Callable[[Any], bool],
    *,
    receipt: Mapping[str, Any],
) -> dict[str, Any]:
    """Verify a receipt-bound replay token and deterministically reproduce the failing case."""
    ver = verify_replay_token(token, receipt=receipt, require_receipt=True)
    holds, err = _safe_holds(predicate, token["shrunk_counterexample"])
    return {
        "reproduced": not holds,
        "error": err,
        "token_id": ver["token_id"],
        "property_id": ver["property_id"],
        "receipt_id": ver["receipt_id"],
        "shrunk_counterexample": token["shrunk_counterexample"],
    }


def run_property_test(
    *,
    property_id: str,
    generator_spec: Mapping[str, Any],
    predicate: Callable[[Any], bool],
    seed: int = 0,
    trials: int = DEFAULT_PROPERTY_TRIALS,
    max_shrink_steps: int = DEFAULT_MAX_SHRINK_STEPS,
    allow_property_failure: bool = False,
) -> dict[str, Any]:
    """Run one deterministic randomized property test with bounded shrinking."""
    if not isinstance(property_id, str) or not _IDENT_RE.match(property_id):
        raise BloodEffectsFailure("malformed", f"Invalid property_id: {property_id!r}", field="property_id")
    exact_seed = require_exact_int(seed, field="seed")
    exact_trials = require_exact_int(trials, field="trials", minimum=1, maximum=MAX_PROPERTY_TRIALS)
    exact_shrink = require_exact_int(max_shrink_steps, field="max_shrink_steps", minimum=0, maximum=MAX_SHRINK_STEPS)
    allow_fail = require_exact_bool(allow_property_failure, field="allow_property_failure")
    clean_spec = _validate_generator_spec(generator_spec)

    rng = random.Random(exact_seed)
    for idx in range(exact_trials):
        sample = generate_value(clean_spec, rng)
        holds, err = _safe_holds(predicate, sample)
        if not holds:
            shrunk = shrink_counterexample(sample, clean_spec, predicate, max_steps=exact_shrink)
            token = mint_replay_token(
                property_id=property_id,
                seed=exact_seed,
                case_index=idx,
                generator_spec=clean_spec,
                shrunk_counterexample=shrunk["shrunk_counterexample"],
                shrink_steps=shrunk["shrink_steps"],
            )
            return {
                "property_id": property_id,
                "status": "failed",
                "seed": exact_seed,
                "trials_requested": exact_trials,
                "trials_executed": idx + 1,
                "case_index": idx,
                "error": err,
                "allow_property_failure": allow_fail,
                "initial_counterexample": shrunk["initial_counterexample"],
                "shrunk_counterexample": shrunk["shrunk_counterexample"],
                "shrink_steps": shrunk["shrink_steps"],
                "shrink_attempts": shrunk["shrink_attempts"],
                "minimality_status": shrunk["minimality_status"],
                "replay_token": token,
                "absence_claimable": False,
            }

    return {
        "property_id": property_id,
        "status": "passed",
        "seed": exact_seed,
        "trials_requested": exact_trials,
        "trials_executed": exact_trials,
        "case_index": None,
        "error": None,
        "allow_property_failure": allow_fail,
        "initial_counterexample": None,
        "shrunk_counterexample": None,
        "shrink_steps": 0,
        "shrink_attempts": 0,
        "minimality_status": None,
        "replay_token": None,
        "absence_claimable": False,
    }


def evaluate_property_gate(
    gate_spec: Mapping[str, Any],
    *,
    predicates: Mapping[str, Callable[[Any], bool]] | None = None,
) -> dict[str, Any]:
    """Run all properties in a ``compose_core.property_gate/1`` spec and return gate results + tokens."""
    if not isinstance(gate_spec, Mapping):
        raise BloodEffectsFailure("malformed", "property_gate must be an object", field="property_gate")
    unknown = set(gate_spec.keys()) - _ALLOWED_PROPERTY_GATE_KEYS
    if unknown:
        raise BloodEffectsFailure("malformed", f"property_gate has unknown keys: {sorted(unknown)}", field="property_gate")
    require_all_pass = require_exact_bool(gate_spec.get("require_all_pass", True), field="property_gate.require_all_pass")
    raw_props = gate_spec.get("properties")
    if not isinstance(raw_props, list) or not raw_props:
        raise BloodEffectsFailure("malformed", "property_gate.properties must be a non-empty list", field="property_gate.properties")

    pred_map = predicates or {}
    results: list[dict[str, Any]] = []
    tokens: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, raw_p in enumerate(raw_props):
        if not isinstance(raw_p, Mapping):
            raise BloodEffectsFailure("malformed", f"property_gate.properties[{idx}] must be an object", field=f"property_gate.properties[{idx}]")
        p_unknown = set(raw_p.keys()) - _ALLOWED_PROPERTY_SPEC_KEYS
        if p_unknown:
            raise BloodEffectsFailure(
                "malformed",
                f"property_gate.properties[{idx}] has unknown keys: {sorted(p_unknown)}",
                field=f"property_gate.properties[{idx}]",
            )
        pid = str(raw_p.get("property_id") or "")
        if not _IDENT_RE.match(pid):
            raise BloodEffectsFailure("malformed", f"Invalid property_id at index {idx}: {pid!r}", field=f"property_gate.properties[{idx}].property_id")
        if pid in seen_ids:
            raise BloodEffectsFailure("malformed", f"Duplicate property_id {pid!r}", field=f"property_gate.properties[{idx}].property_id")
        seen_ids.add(pid)
        if pid in pred_map:
            pred = pred_map[pid]
        elif "invariant" in raw_p and raw_p["invariant"] is not None:
            pred = _compile_invariant(raw_p["invariant"], field=f"property_gate.properties[{idx}].invariant")
        else:
            raise BloodEffectsFailure("malformed", f"Property {pid!r} requires 'invariant' spec or callable predicate", field=f"property_gate.properties[{idx}]")

        res = run_property_test(
            property_id=pid,
            generator_spec=raw_p.get("generator", {}),
            predicate=pred,
            seed=raw_p.get("seed", 0),
            trials=raw_p.get("trials", DEFAULT_PROPERTY_TRIALS),
            max_shrink_steps=raw_p.get("max_shrink_steps", DEFAULT_MAX_SHRINK_STEPS),
            allow_property_failure=raw_p.get("allow_property_failure", False),
        )
        if res["replay_token"] is not None:
            tokens.append(res["replay_token"])
        results.append(res)

    failed_ids = [r["property_id"] for r in results if r["status"] == "failed"]
    blocking_failed_ids = [r["property_id"] for r in results if r["status"] == "failed" and not r["allow_property_failure"]]
    gate_passed = (len(failed_ids) == 0) if require_all_pass else (len(blocking_failed_ids) == 0)
    token_ids = [str(t["token_id"]) for t in tokens]
    token_digests = {str(t["token_id"]): str(t["counterexample_sha256"]) for t in tokens}

    return {
        "schema": PROPERTY_GATE_SCHEMA,
        "require_all_pass": require_all_pass,
        "property_count": len(results),
        "passed_count": len(results) - len(failed_ids),
        "failed_count": len(failed_ids),
        "failed_property_ids": failed_ids,
        "blocking_failed_property_ids": blocking_failed_ids,
        "gate_passed": gate_passed,
        "replay_token_ids": token_ids,
        "replay_token_digests": token_digests,
        "replay_tokens": tokens,
        "properties": results,
        "absence_claimable": False,
    }


def evaluate_blood_effects_manifest(
    manifest: Mapping[str, Any],
    *,
    surface_override: str | None = None,
) -> dict[str, Any]:
    """Evaluate a complete ``compose_core.blood_effects_manifest/1`` with sealed receipt & replay bindings."""
    if not isinstance(manifest, Mapping) or manifest.get("schema") != BLOOD_EFFECTS_MANIFEST_SCHEMA:
        raise BloodEffectsFailure(
            "malformed",
            f"Manifest must have schema={BLOOD_EFFECTS_MANIFEST_SCHEMA!r}",
            field="schema",
        )
    unknown = set(manifest.keys()) - _ALLOWED_MANIFEST_KEYS
    if unknown:
        raise BloodEffectsFailure("malformed", f"Manifest has unknown keys: {sorted(unknown)}", field="manifest")

    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise BloodEffectsFailure("malformed", "Manifest requires non-empty 'case_id'", field="case_id")

    surf_raw = surface_override if surface_override is not None else manifest.get("surface", "prod")
    surf = validate_surface(surf_raw)
    strict_effects = require_exact_bool(manifest.get("strict_effects", True), field="strict_effects")
    fail_on_unknown_fails = require_exact_bool(manifest.get("fail_on_unknown_fails", False), field="fail_on_unknown_fails")

    steps = manifest.get("steps")
    if not isinstance(steps, list):
        raise BloodEffectsFailure("malformed", "Manifest 'steps' must be a list", field="steps")

    handlers = manifest.get("boundary_handlers") or {}
    if not isinstance(handlers, Mapping):
        raise BloodEffectsFailure("malformed", "Manifest 'boundary_handlers' must be an object", field="boundary_handlers")
    assert_no_fake_on_prod(handlers, surface=surf, context=f"manifest {case_id!r}")

    effects_audit = check_recipe_effects(
        {"recipe_id": case_id, "steps": steps, "effects_strict": strict_effects},
        strict=strict_effects,
        surface=surf,
    )
    if fail_on_unknown_fails and effects_audit["unknown_fails_steps"]:
        raise BloodEffectsFailure(
            "selection",
            f"Steps missing fails declaration (status=unknown): {', '.join(effects_audit['unknown_fails_steps'])}",
            field="steps",
        )

    # Group boundary calls per step and run each step through provide_boundary
    raw_calls = manifest.get("boundary_calls") or []
    if not isinstance(raw_calls, list):
        raise BloodEffectsFailure("malformed", "Manifest 'boundary_calls' must be a list", field="boundary_calls")
    steps_by_id: dict[str, Mapping[str, Any]] = {}
    for idx, st in enumerate(steps):
        if not isinstance(st, Mapping):
            continue
        sid = _validate_step_id(st.get("id"), field=f"steps[{idx}].id")
        if sid in steps_by_id:
            raise BloodEffectsFailure("duplicate_step_id", f"Duplicate step id {sid!r} in manifest", field=f"steps[{idx}].id")
        steps_by_id[sid] = st
    calls_by_step: dict[str, list[Mapping[str, Any]]] = {}
    for idx, call in enumerate(raw_calls):
        if not isinstance(call, Mapping):
            raise BloodEffectsFailure("malformed", f"boundary_calls[{idx}] must be an object", field=f"boundary_calls[{idx}]")
        sid = str(call.get("step_id") or "")
        if sid not in steps_by_id:
            raise BloodEffectsFailure("selection", f"boundary_calls[{idx}] references unknown step_id {sid!r}", field=f"boundary_calls[{idx}].step_id")
        calls_by_step.setdefault(sid, []).append(call)

    step_boundaries: list[dict[str, Any]] = []
    all_fake_svcs: set[str] = set()
    for st in steps:
        if not isinstance(st, Mapping):
            continue
        sid = str(st.get("id") or "")
        if sid in calls_by_step:
            b_res = run_step_with_boundary(st, handlers, calls=calls_by_step[sid], surface=surf)
            step_boundaries.append(b_res)
            all_fake_svcs.update(b_res["fake_services"])

    # Also detect declared or structurally canned fake handlers even if no boundary call ran
    for svc, raw_h in handlers.items():
        if coerce_service_handler(str(svc), raw_h).effective_is_fake:
            all_fake_svcs.add(str(svc))

    has_steps = len(steps) > 0
    used_fakes = bool(all_fake_svcs)
    prod_eligible = surf == "prod" and not used_fakes and has_steps
    boundary_summary = {
        "surface": surf,
        "used_fakes": used_fakes,
        "fake_services": sorted(all_fake_svcs),
        "prod_eligible": prod_eligible,
        "step_boundaries": step_boundaries,
        "absence_claimable": False,
    }

    raw_pg = manifest.get("property_gate")
    pg_summary: dict[str, Any] | None = None
    unbound_tokens: list[dict[str, Any]] = []
    if raw_pg is not None:
        pg_full = evaluate_property_gate(raw_pg)
        unbound_tokens = list(pg_full["replay_tokens"])
        pg_summary = {k: v for k, v in pg_full.items() if k != "replay_tokens"}
        pg_summary["properties"] = [
            {k: v for k, v in pr.items() if k != "replay_token"}
            for pr in pg_full["properties"]
        ]

    receipt_core: dict[str, Any] = {
        "schema": BLOOD_EFFECTS_RECEIPT_SCHEMA,
        "case_id": case_id,
        "surface": surf,
        "used_fakes": used_fakes,
        "fake_services": sorted(all_fake_svcs),
        "prod_eligible": prod_eligible,
        "created_at_utc": utc_now_iso(),
        "effects_audit_sha256": sha256_hex(canonical_json(effects_audit)),
        "boundary_sha256": sha256_hex(canonical_json(boundary_summary)),
        "fails_coverage_status": effects_audit["fails_coverage_status"],
        "unknown_fails_steps": list(effects_audit["unknown_fails_steps"]),
        "property_gate": {
            "property_count": pg_summary["property_count"],
            "gate_passed": pg_summary["gate_passed"],
            "failed_property_ids": list(pg_summary["failed_property_ids"]),
            "replay_token_ids": list(pg_summary["replay_token_ids"]),
            "replay_token_digests": dict(pg_summary["replay_token_digests"]),
        }
        if pg_summary is not None
        else {
            "property_count": 0,
            "gate_passed": None,
            "failed_property_ids": [],
            "replay_token_ids": [],
            "replay_token_digests": {},
        },
        "absence_claimable": False,
    }
    receipt: dict[str, Any] = {**receipt_core, "receipt_id": _compute_blood_receipt_id(receipt_core)}

    bound_tokens = [bind_replay_token_to_receipt(tok, receipt["receipt_id"]) for tok in unbound_tokens]
    for tok in bound_tokens:
        verify_replay_token(tok, receipt=receipt, require_receipt=True)

    status = "ok"
    if pg_summary is not None and not pg_summary["gate_passed"]:
        status = "property_gate_failed"
    elif effects_audit["fails_coverage_status"] in ("unknown", "partial"):
        status = "partial_unknown_fails"

    return {
        "schema": BLOOD_EFFECTS_REPORT_SCHEMA,
        "case_id": case_id,
        "surface": surf,
        "used_fakes": used_fakes,
        "fake_services": sorted(all_fake_svcs),
        "prod_eligible": prod_eligible,
        "status": status,
        "absence_claimable": False,
        "effects_audit": effects_audit,
        "boundary_summary": boundary_summary,
        "property_gate": pg_summary,
        "receipt": receipt,
        "replay_tokens": bound_tokens,
        "limitations": list(BLOOD_EFFECTS_LIMITATIONS),
    }
