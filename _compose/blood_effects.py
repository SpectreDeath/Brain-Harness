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
import re
from typing import Any

from .io_guard import ComposeFailure, canonical_json, sha256_hex

BLOOD_EFFECTS_MANIFEST_SCHEMA = "compose_core.blood_effects_manifest/1"
BLOOD_EFFECTS_REPORT_SCHEMA = "compose_core.blood_effects_report/1"
BLOOD_EFFECTS_RECEIPT_SCHEMA = "compose_core.blood_effects_receipt/1"
EFFECT_AUDIT_SCHEMA = "compose_core.effect_audit/1"

VALID_SURFACES = frozenset({"prod", "test"})

BLOOD_EFFECTS_LIMITATIONS: tuple[str, ...] = (
    "Pure-stdlib algebraic-effect style checker and bounded property-test gate (zero Blood language/runtime dependency).",
    "Unkeyed SHA-256 seals (blef:, rpl:, rplb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures.",
    "Missing fails declarations always read status='unknown' with absence_claimable=false and never imply infallibility.",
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
    step_id = str(step.get("id") or "").strip()
    if not step_id:
        raise BloodEffectsFailure("malformed", "Step missing non-empty 'id'", field="step.id")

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
    step_audits: list[dict[str, Any]] = []
    unknown_fails_steps: list[str] = []
    undeclared_needs_steps: list[str] = []

    for raw_st in raw_steps:
        if not isinstance(raw_st, Mapping):
            raise BloodEffectsFailure("malformed", "Each recipe step must be an object", field="steps")
        sid = str(raw_st.get("id") or "")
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
    """Create a production-eligible handler declaration."""
    if impl is not None and getattr(impl, "__blood_fake__", False) is True:
        raise BloodEffectsFailure(
            "fake_leak_to_prod",
            f"Cannot wrap a test-fake callable as a real handler for {service!r}",
            field="impl",
        )
    return ServiceHandler(
        service=service,
        handler_kind="real",
        is_fake=False,
        impl=impl,
        responses=dict(responses) if responses is not None else None,
        error_map=dict(error_map) if error_map is not None else None,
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
        kind = raw.get("handler_kind")
        if "is_fake" not in raw:
            raise BloodEffectsFailure(
                "malformed",
                f"Handler spec for {service!r} requires explicit boolean 'is_fake'",
                field=f"handlers.{service}.is_fake",
            )
        is_fake = require_exact_bool(raw["is_fake"], field=f"handlers.{service}.is_fake")
        if kind is None:
            kind = "fake" if is_fake else "real"
        return ServiceHandler(
            service=service,
            handler_kind=str(kind),
            is_fake=is_fake,
            responses=raw.get("responses"),
            error_map=raw.get("error_map"),
        )
    if callable(raw):
        is_fake_fn = bool(getattr(raw, "__blood_fake__", False))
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
    """Refuse any test fake handler (and any string-bool ``is_fake``) on ``surface='prod'``."""
    surf = validate_surface(surface)
    if not handlers:
        return
    if not isinstance(handlers, Mapping):
        raise BloodEffectsFailure("malformed", f"Handlers mapping must be an object ({context})", field="handlers")
    for svc, raw in handlers.items():
        handler = coerce_service_handler(str(svc), raw)
        if surf == "prod" and (
            handler.is_fake
            or handler.handler_kind == "fake"
            or (handler.impl is not None and getattr(handler.impl, "__blood_fake__", False) is True)
        ):
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"Fake handler for service {svc!r} cannot leak onto surface='prod' ({context})",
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
        return sorted(svc for svc, h in self.handlers.items() if h.is_fake or h.handler_kind == "fake")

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
        if self.surface == "prod" and (
            handler.is_fake
            or handler.handler_kind == "fake"
            or (handler.impl is not None and getattr(handler.impl, "__blood_fake__", False) is True)
        ):
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                f"Fake handler for service {service!r} cannot execute on surface='prod' ({self.step_id!r})",
                field=f"handlers.{service}",
            )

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
                "handler_kind": handler.handler_kind,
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
            "handler_kind": handler.handler_kind,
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
    """Refuse any report/receipt that uses test fakes or non-prod surface on the prod surface."""
    if not isinstance(report, Mapping):
        raise BloodEffectsFailure("malformed", "Report must be an object", field="report")
    surf = validate_surface(report.get("surface"))
    used_fakes = require_exact_bool(report.get("used_fakes"), field="used_fakes")
    fake_services = report.get("fake_services") or []
    if not isinstance(fake_services, list):
        raise BloodEffectsFailure("malformed", "fake_services must be a list", field="fake_services")
    if surf != "prod" or used_fakes or fake_services:
        raise BloodEffectsFailure(
            "fake_leak_to_prod",
            f"Report is not prod-eligible (surface={surf!r}, used_fakes={used_fakes}, fake_services={fake_services})",
            field="surface",
        )
    return {
        "verified": True,
        "surface": surf,
        "used_fakes": False,
        "prod_eligible": True,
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
