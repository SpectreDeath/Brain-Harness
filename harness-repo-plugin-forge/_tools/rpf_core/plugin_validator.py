"""Sandboxed HarnessPlugin contract, ServiceKey & zero-fork config boundary validator."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure


def validate_sandbox_plugin(plugin_spec: dict[str, Any], *, source_label: str = "rpf:plugin") -> dict[str, Any]:
    """Validate typed ServiceKey contracts, zero-fork config defaults, and boundary isolation."""
    if not isinstance(plugin_spec, dict) or not plugin_spec.get("name"):
        raise TargetFailure("malformed", "Plugin spec requires a non-empty 'name'", operation="validate_sandbox_plugin")

    name = str(plugin_spec["name"]).strip()
    service_keys = plugin_spec.get("service_keys") or []
    boundaries = plugin_spec.get("boundaries") or []
    fork_refs = plugin_spec.get("fork_from")
    zero_fork = not bool(fork_refs)

    violations: list[str] = []
    if not isinstance(service_keys, list) or not service_keys:
        violations.append("missing_service_keys")
    else:
        for sk in service_keys:
            if not isinstance(sk, dict) or not sk.get("key") or not sk.get("protocol"):
                violations.append("malformed_service_key")
                break
    if not zero_fork:
        violations.append("violates_zero_fork_config")
    if "Brain Harness" not in [str(b) for b in boundaries]:
        violations.append("missing_prime_write_boundary")
    if not plugin_spec.get("diataxis_docs"):
        violations.append("missing_diataxis_docs")

    compliant = len(violations) == 0
    data = {
        "plugin_name": name,
        "version": str(plugin_spec.get("version") or "0.1.0"),
        "service_key_count": len(service_keys) if isinstance(service_keys, list) else 0,
        "zero_fork_compliant": zero_fork,
        "violations": violations,
        "compliant": compliant,
    }
    sigs = [make_signature("plugin_validator", name, {"compliant": compliant, "zero_fork": zero_fork})]
    return make_envelope(
        target_path=source_label,
        detected_kind="harness_plugin_validation",
        facets={"plugin_validator": make_facet("plugin_validator", data, coverage=CoverageDeclaration.complete("plugin_validator"), item_count=len(service_keys) if isinstance(service_keys, list) else 0)},
        signatures=sigs,
        sha256=sha256_hex(f"{name}:{len(service_keys)}:{compliant}"),
    )
