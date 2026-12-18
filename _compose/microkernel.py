"""Domain microkernel validator, pre-flight action gate, and execution guidance for spawned harnesses.

Aligns with Brain Harness (`main`) contracts:
- Typed capability/port contracts mirroring ``ServiceKey[T]`` (`provides` / `requires`)
- Immutable ``@dataclass(slots=True, frozen=True)`` models (Rule 12)
- Non-invasive extension without modifying ``AGENTS.md`` / ``dock.yaml`` (Rule 19)
- Progressive-disclosure ``HarnessExecutionGuidance`` blocks (Rule 43)
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .contracts import parse_strict_bool
from .io_guard import Budgets, ComposeFailure, bounded_read_json, discover_harness_dirs, tokenize_term_set
from .ports import VALID_PORTS

MICROKERNEL_SCHEMA = "harness_microkernel/1"


@dataclass(slots=True, frozen=True)
class GateViolation:
    """Structured refusal or boundary delegation trigger detected by the microkernel gate."""

    rule: str
    reason: str
    delegate_to: str | None = None
    is_blocking: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "reason": self.reason,
            "delegate_to": self.delegate_to,
            "is_blocking": self.is_blocking,
        }


@dataclass(slots=True, frozen=True)
class ActionGateResult:
    """Slotted frozen microkernel pre-flight evaluation result (mirrors Brain Harness Rule 12)."""

    harness: str
    action_name: str
    is_blocked: bool = False
    violations: tuple[GateViolation, ...] = field(default_factory=tuple)
    delegation_targets: tuple[str, ...] = field(default_factory=tuple)
    observation: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "harness": self.harness,
            "action_name": self.action_name,
            "is_blocked": self.is_blocked,
            "violations": [v.to_dict() for v in self.violations],
            "delegation_targets": list(self.delegation_targets),
            "observation": dict(self.observation),
        }


@dataclass(slots=True, frozen=True)
class HarnessExecutionGuidance:
    """Compact progressive-disclosure prompt/plan block (mirrors Brain Harness Rule 43)."""

    harness: str
    intent: str
    domain: str
    selected_stages: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    required_invariants: tuple[str, ...] = field(default_factory=tuple)
    snap_targets: tuple[str, ...] = field(default_factory=tuple)
    confidence: float = 0.0
    at_max_depth: bool = False
    suppressed_guidance_reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def should_inject(self) -> bool:
        return (
            not self.at_max_depth
            and self.confidence > 0.20
            and len(self.selected_stages) > 0
        )

    def format_system_prompt_block(self) -> str:
        if not self.should_inject:
            return ""
        lines = [
            f"\n## Microkernel Guidance: {self.harness} ({self.domain})",
            "Task Loop Stages:",
        ]
        for st in self.selected_stages[:5]:
            lines.append(f" - {st.get('stage_num')}. {st.get('name')}: {st.get('completion_gate')}")
        if self.required_invariants:
            lines.append("Mandatory Invariants:")
            for inv in self.required_invariants[:4]:
                lines.append(f" - {inv}")
        if self.snap_targets:
            lines.append(f"Snap Targets: {', '.join(self.snap_targets)}")
        return "\n".join(lines)


def _require_non_empty_str(obj: dict[str, Any], key: str, *, label: str) -> str:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ComposeFailure("malformed", f"Microkernel {label} missing non-empty '{key}'", operation="validate_microkernel")
    return val.strip()


def validate_microkernel(data: Any, *, expected_harness: str | None = None, path: Path | None = None) -> dict[str, Any]:
    """Validate a ``harness_microkernel/1`` document and normalize required sections."""
    label = str(path) if path else (expected_harness or "<microkernel>")
    if not isinstance(data, dict) or data.get("schema") != MICROKERNEL_SCHEMA:
        raise ComposeFailure("malformed", f"{label}: schema must equal {MICROKERNEL_SCHEMA!r}", operation="validate_microkernel", path=path)

    hname = _require_non_empty_str(data, "harness", label=label)
    if expected_harness and hname != expected_harness:
        raise ComposeFailure("conflict", f"{label}: harness {hname!r} != directory {expected_harness!r}", operation="validate_microkernel", path=path)
    version = data.get("version")
    if version is not None and (not isinstance(version, str) or not version.strip()):
        raise ComposeFailure("malformed", f"{label}: 'version' must be a non-empty string", operation="validate_microkernel", path=path)

    charter = data.get("charter")
    if not isinstance(charter, dict):
        raise ComposeFailure("malformed", f"{label}: 'charter' must be an object", operation="validate_microkernel", path=path)
    for k in ("domain", "icm_form", "purpose", "epistemic_stance"):
        _require_non_empty_str(charter, k, label=f"{label}.charter")

    capabilities = data.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities or not all(isinstance(c, str) and c.strip() for c in capabilities):
        raise ComposeFailure("malformed", f"{label}: 'capabilities' must be a non-empty list of strings", operation="validate_microkernel", path=path)

    task_loop = data.get("task_loop")
    if not isinstance(task_loop, dict) or not isinstance(task_loop.get("stages"), list) or not task_loop["stages"]:
        raise ComposeFailure("malformed", f"{label}: 'task_loop.stages' must be a non-empty list", operation="validate_microkernel", path=path)
    for idx, st in enumerate(task_loop["stages"], start=1):
        if not isinstance(st, dict):
            raise ComposeFailure("malformed", f"{label}: stage #{idx} must be an object", operation="validate_microkernel", path=path)
        _require_non_empty_str(st, "name", label=f"{label}.stage[{idx}]")
        _require_non_empty_str(st, "completion_gate", label=f"{label}.stage[{idx}]")
        snum = st.get("stage_num")
        if snum is not None and (isinstance(snum, bool) or not isinstance(snum, int) or snum < 1):
            raise ComposeFailure("malformed", f"{label}.stage[{idx}]: stage_num must be a positive int", operation="validate_microkernel", path=path)

    snap_protocol = data.get("snap_protocol")
    if not isinstance(snap_protocol, dict):
        raise ComposeFailure("malformed", f"{label}: 'snap_protocol' must be an object", operation="validate_microkernel", path=path)
    for port_key in ("requires", "provides"):
        ports = snap_protocol.get(port_key)
        if not isinstance(ports, list) or not ports:
            raise ComposeFailure("malformed", f"{label}: snap_protocol.{port_key} must be a non-empty port list", operation="validate_microkernel", path=path)
        for p in ports:
            if p not in VALID_PORTS:
                raise ComposeFailure("malformed", f"{label}: unknown port {p!r} in snap_protocol.{port_key}", operation="validate_microkernel", path=path)

    snap_rules = snap_protocol.get("snap_rules")
    if snap_rules is not None:
        if not isinstance(snap_rules, list):
            raise ComposeFailure("malformed", f"{label}: snap_protocol.snap_rules must be a list", operation="validate_microkernel", path=path)
        for ridx, sr in enumerate(snap_rules, start=1):
            if not isinstance(sr, dict) or not isinstance(sr.get("target_harness"), str) or sr.get("port") not in VALID_PORTS:
                raise ComposeFailure("malformed", f"{label}: invalid snap_protocol.snap_rules[{ridx}]", operation="validate_microkernel", path=path)

    entrypoint = snap_protocol.get("default_entrypoint")
    if not isinstance(entrypoint, dict) or not isinstance(entrypoint.get("args"), list):
        raise ComposeFailure("malformed", f"{label}: snap_protocol.default_entrypoint requires an 'args' list", operation="validate_microkernel", path=path)

    port_adapters = snap_protocol.get("port_adapters")
    if port_adapters is not None:
        if not isinstance(port_adapters, dict):
            raise ComposeFailure("malformed", f"{label}: snap_protocol.port_adapters must be an object", operation="validate_microkernel", path=path)
        for ak, spec in port_adapters.items():
            if not isinstance(ak, str) or not ak.strip() or not isinstance(spec, dict):
                raise ComposeFailure("malformed", f"{label}: snap_protocol.port_adapters[{ak!r}] must be an object", operation="validate_microkernel", path=path)
            sp = spec.get("stdout_port")
            if sp is not None and sp not in VALID_PORTS:
                raise ComposeFailure("malformed", f"{label}: unknown stdout_port {sp!r} in port_adapters[{ak!r}]", operation="validate_microkernel", path=path)
            for list_key in ("args", "extra_args"):
                lv = spec.get(list_key)
                if lv is not None and not isinstance(lv, list):
                    raise ComposeFailure("malformed", f"{label}: port_adapters[{ak!r}].{list_key} must be a list", operation="validate_microkernel", path=path)
            ext = spec.get("extract")
            if ext is not None and not isinstance(ext, dict):
                raise ComposeFailure("malformed", f"{label}: port_adapters[{ak!r}].extract must be an object", operation="validate_microkernel", path=path)

    refuse_list = data.get("refuse_and_delegate")
    if not isinstance(refuse_list, list) or not refuse_list:
        raise ComposeFailure("malformed", f"{label}: 'refuse_and_delegate' must contain at least one boundary rule", operation="validate_microkernel", path=path)
    for rule in refuse_list:
        if not isinstance(rule, dict) or not isinstance(rule.get("capability"), str) or not isinstance(rule.get("reason"), str):
            raise ComposeFailure("malformed", f"{label}: invalid refuse_and_delegate rule", operation="validate_microkernel", path=path)

    invariants = data.get("invariants")
    if not isinstance(invariants, list) or not invariants:
        raise ComposeFailure("malformed", f"{label}: 'invariants' must be a non-empty list", operation="validate_microkernel", path=path)
    for inv in invariants:
        if not isinstance(inv, dict) or not isinstance(inv.get("name"), str) or not isinstance(inv.get("rule"), str):
            raise ComposeFailure("malformed", f"{label}: invalid invariant entry", operation="validate_microkernel", path=path)

    return data


def load_microkernel(harness_dir: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Read and validate ``harness_dir/microkernel.json``."""
    b = budgets or Budgets()
    hdir = Path(harness_dir).resolve()
    mk_path = hdir / "microkernel.json"
    if not mk_path.is_file():
        raise ComposeFailure("selection", f"Missing microkernel.json in {hdir.name}", operation="load_microkernel", path=mk_path)
    data = bounded_read_json(mk_path, b.max_bytes, operation="load_microkernel")
    return validate_microkernel(data, expected_harness=hdir.name, path=mk_path)


def load_all_microkernels(workspace_root: str | Path, *, budgets: Budgets | None = None) -> dict[str, dict[str, Any]]:
    """Load and validate all ``harness-*/microkernel.json`` files keyed by harness name."""
    out: dict[str, dict[str, Any]] = {}
    for hdir in discover_harness_dirs(workspace_root):
        out[hdir.name] = load_microkernel(hdir, budgets=budgets)
    return out


def _tokens(text: str) -> set[str]:
    return tokenize_term_set(text)


def evaluate_action_gate(
    microkernel: dict[str, Any],
    *,
    action_name: str = "dispatch",
    requested_capabilities: Sequence[str] = (),
    prompt_text: str = "",
    target_path: str | None = None,
) -> ActionGateResult:
    """Deterministically enforce microkernel boundary delegations and safety invariants."""
    hname = str(microkernel["harness"])
    req_caps = {c.strip().lower() for c in requested_capabilities if c.strip()}
    prompt_toks = _tokens(prompt_text)

    violations: list[GateViolation] = []
    delegates: list[str] = []

    # Check hard Brain Harness write boundary
    if target_path:
        norm = target_path.replace("\\", "/").lower()
        if "brain harness" in norm or "/.env" in norm or norm.endswith(".env"):
            violations.append(
                GateViolation(
                    rule="boundary_path_confinement",
                    reason=f"Target path {target_path!r} crosses protected Brain Harness or credential boundary.",
                    delegate_to=None,
                    is_blocking=True,
                )
            )

    # Check explicit out-of-scope capability matches
    for boundary in microkernel.get("refuse_and_delegate") or []:
        cap = str(boundary.get("capability") or "").strip().lower()
        cap_toks = set(cap.replace("_", " ").split())
        kw_list = [str(k).lower() for k in (boundary.get("keywords") or [])]
        matched_cap = cap in req_caps
        matched_kw = any(k in prompt_toks for k in kw_list) or (len(cap_toks) >= 2 and cap_toks.issubset(prompt_toks))
        if matched_cap or matched_kw:
            target = boundary.get("target_harness")
            violations.append(
                GateViolation(
                    rule=f"out_of_scope:{cap}",
                    reason=str(boundary.get("reason") or f"Capability {cap} is outside {hname} boundaries."),
                    delegate_to=str(target) if target else None,
                    is_blocking=True,
                )
            )
            if target and str(target) not in delegates:
                delegates.append(str(target))

    # Evaluate declared microkernel invariants (blocking rules)
    invariants_checked: list[str] = []
    act_low = action_name.strip().lower()
    for inv in microkernel.get("invariants") or []:
        if not isinstance(inv, dict):
            continue
        inv_name = str(inv.get("name") or "").strip()
        if not inv_name:
            continue
        invariants_checked.append(inv_name)
        if not parse_strict_bool(inv.get("is_blocking"), default=False, field="is_blocking"):
            continue
        inv_kws = {str(k).lower() for k in (inv.get("forbidden_keywords") or ()) if str(k).strip()}
        if inv_kws and (inv_kws & prompt_toks):
            violations.append(
                GateViolation(
                    rule=f"invariant:{inv_name}",
                    reason=str(inv.get("rule") or f"Blocked by invariant {inv_name}"),
                    delegate_to=None,
                    is_blocking=True,
                )
            )
        inv_paths = [str(p).replace("\\", "/").lower() for p in (inv.get("forbidden_paths") or ()) if str(p).strip()]
        if target_path and inv_paths:
            norm_tp = target_path.replace("\\", "/").lower()
            if any(fp in norm_tp for fp in inv_paths):
                violations.append(
                    GateViolation(
                        rule=f"invariant:{inv_name}",
                        reason=str(inv.get("rule") or f"Target path violates invariant {inv_name}"),
                        delegate_to=None,
                        is_blocking=True,
                    )
                )
        rule_low = str(inv.get("rule") or "").lower()
        if act_low in {"write", "mutate", "push", "delete"} and ("read-only" in rule_low or "never mutate" in rule_low):
            violations.append(
                GateViolation(
                    rule=f"invariant:{inv_name}",
                    reason=str(inv.get("rule") or f"Mutating action {action_name!r} violates read-only invariant {inv_name}"),
                    delegate_to=None,
                    is_blocking=True,
                )
            )

    blocked = any(v.is_blocking for v in violations)
    obs = {
        "status": "blocked" if blocked else "ok",
        "harness": hname,
        "delegates": delegates,
        "invariants_checked": invariants_checked,
    }
    return ActionGateResult(
        harness=hname,
        action_name=action_name,
        is_blocked=blocked,
        violations=tuple(violations),
        delegation_targets=tuple(delegates),
        observation=obs,
    )


def build_execution_guidance(
    microkernel: dict[str, Any],
    intent: str,
    *,
    confidence: float = 0.85,
    enabled_tools: Collection[str] | None = None,
    disabled_harnesses: Collection[str] = (),
    at_max_depth: bool = False,
) -> HarnessExecutionGuidance:
    """Construct compact Rule-43 guidance from a validated harness microkernel."""
    harness_name = str(microkernel["harness"])
    disabled_set = {str(h) for h in disabled_harnesses}
    enabled_set = {str(t) for t in enabled_tools} if enabled_tools is not None else None
    suppressed: list[str] = []

    raw_stages = list(microkernel.get("task_loop", {}).get("stages") or [])
    raw_invs = tuple(f"{i['name']}: {i['rule']}" for i in (microkernel.get("invariants") or []))
    raw_snaps = list(
        dict.fromkeys(
            str(edge.get("target_harness"))
            for edge in (microkernel.get("snap_protocol", {}).get("snap_rules") or [])
            if edge.get("target_harness")
        )
    )

    if at_max_depth:
        suppressed.append("at_max_depth")
        return HarnessExecutionGuidance(
            harness=harness_name,
            intent=intent,
            domain=str(microkernel["charter"]["domain"]),
            selected_stages=(),
            required_invariants=(),
            snap_targets=(),
            confidence=confidence,
            at_max_depth=True,
            suppressed_guidance_reasons=tuple(suppressed),
        )

    if harness_name in disabled_set:
        suppressed.append(f"harness_disabled:{harness_name}")
        return HarnessExecutionGuidance(
            harness=harness_name,
            intent=intent,
            domain=str(microkernel["charter"]["domain"]),
            selected_stages=(),
            required_invariants=(),
            snap_targets=(),
            confidence=confidence,
            at_max_depth=False,
            suppressed_guidance_reasons=tuple(suppressed),
        )

    selected_stages: list[dict[str, Any]] = []
    for idx, stage in enumerate(raw_stages):
        req_tools = stage.get("required_tools") or stage.get("tools") or ()
        if enabled_set is not None and req_tools:
            missing = [str(t) for t in req_tools if str(t) not in enabled_set]
            if missing:
                stage_label = str(stage.get("name") or stage.get("stage") or idx)
                suppressed.append(f"stage:{stage_label}:missing_tools:{','.join(sorted(missing))}")
                continue
        selected_stages.append(stage)

    filtered_snaps: list[str] = []
    for target in raw_snaps:
        if target in disabled_set:
            suppressed.append(f"snap_disabled:{target}")
        else:
            filtered_snaps.append(target)

    return HarnessExecutionGuidance(
        harness=harness_name,
        intent=intent,
        domain=str(microkernel["charter"]["domain"]),
        selected_stages=tuple(selected_stages),
        required_invariants=raw_invs,
        snap_targets=tuple(filtered_snaps),
        confidence=confidence,
        at_max_depth=False,
        suppressed_guidance_reasons=tuple(suppressed),
    )
