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

from collections.abc import Mapping, Sequence
import re
from typing import Any

from .io_guard import ComposeFailure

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
