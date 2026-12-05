"""Kubernetes structural drift diff & Prometheus text exposition validator."""

from __future__ import annotations

import json
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import redact_sensitive_text

_IGNORE_LIVE_KEYS = frozenset({"status", "resourceVersion", "uid", "creationTimestamp", "generation", "managedFields"})
_PROM_HEADER_RX = re.compile(r"^#\s+(HELP|TYPE)\s+([a-zA-Z_:][a-zA-Z0-9_:]*)\s+(.+)$")
_PROM_SAMPLE_RX = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?|NaN|[+-]?Inf)(?:\s+\d+)?$")


def _resource_key(res: dict[str, Any]) -> str:
    kind = str(res.get("kind") or "Unknown")
    meta = res.get("metadata") or {}
    ns = str(meta.get("namespace") or "default")
    name = str(meta.get("name") or "unnamed")
    return f"{kind}/{ns}/{name}"


def _diff_dicts(desired: Any, live: Any, prefix: str = "") -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    if isinstance(desired, dict) and isinstance(live, dict):
        all_keys = sorted((set(desired) | set(live)) - _IGNORE_LIVE_KEYS)
        for k in all_keys:
            path = f"{prefix}.{k}" if prefix else str(k)
            if k not in live:
                d_txt, _ = redact_sensitive_text(json.dumps(desired[k], default=str))
                diffs.append({"field": path, "change": "missing_in_live", "desired": d_txt[:120], "live": None})
            elif k not in desired:
                l_txt, _ = redact_sensitive_text(json.dumps(live[k], default=str))
                diffs.append({"field": path, "change": "extra_in_live", "desired": None, "live": l_txt[:120]})
            else:
                diffs.extend(_diff_dicts(desired[k], live[k], path))
    elif desired != live:
        d_txt, _ = redact_sensitive_text(json.dumps(desired, default=str))
        l_txt, _ = redact_sensitive_text(json.dumps(live, default=str))
        diffs.append({"field": prefix or "<root>", "change": "modified", "desired": d_txt[:120], "live": l_txt[:120]})
    return diffs


def diff_k8s_drift(
    desired_resources: list[dict[str, Any]],
    live_resources: list[dict[str, Any]],
    *,
    source_label: str = "<k8s_drift>",
) -> dict[str, Any]:
    """Compare desired Kubernetes manifests against a live cluster snapshot."""
    des_map = {_resource_key(r): r for r in desired_resources}
    liv_map = {_resource_key(r): r for r in live_resources}

    added_in_live = sorted(set(liv_map) - set(des_map))
    missing_in_live = sorted(set(des_map) - set(liv_map))
    modified: list[dict[str, Any]] = []
    unchanged: list[str] = []

    for key in sorted(set(des_map) & set(liv_map)):
        field_diffs = _diff_dicts(des_map[key], liv_map[key])
        if field_diffs:
            modified.append({"resource": key, "diff_count": len(field_diffs), "diffs": field_diffs[:50]})
        else:
            unchanged.append(key)

    drifted = bool(added_in_live or missing_in_live or modified)
    facets = {
        "manifest_drift": make_facet(
            "manifest_drift",
            {
                "drifted": drifted,
                "desired_count": len(des_map),
                "live_count": len(liv_map),
                "added_in_live": added_in_live,
                "missing_in_live": missing_in_live,
                "modified": modified,
                "unchanged_count": len(unchanged),
            },
            coverage=CoverageDeclaration.complete("drift"),
            item_count=len(des_map) + len(liv_map),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="k8s_drift_diff",
        facets=facets,
        signatures=[make_signature("k8s_drift", "drifted" if drifted else "in_sync", {"modified": len(modified)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps({"desired": list(des_map), "live": list(liv_map)}, sort_keys=True)),
    )


def validate_prometheus_exposition(text: str, *, source_label: str = "<metrics.prom>") -> dict[str, Any]:
    """Validate zero-dependency Prometheus text exposition format (# HELP, # TYPE, sample lines)."""
    helps: set[str] = set()
    types: dict[str, str] = {}
    samples = 0
    errors: list[dict[str, Any]] = []
    seen_metrics: set[str] = set()

    for idx, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            m = _PROM_HEADER_RX.match(line)
            if m:
                kind, mname, rest = m.groups()
                if kind == "HELP":
                    helps.add(mname)
                else:
                    types[mname] = rest.strip().split()[0].lower()
            continue
        ms = _PROM_SAMPLE_RX.match(line)
        if not ms:
            errors.append({"line": idx, "message": f"Invalid Prometheus sample line: {line[:80]}"})
        else:
            samples += 1
            seen_metrics.add(ms.group(1))

    missing_type = sorted(m for m in seen_metrics if m not in types and not m.endswith(("_bucket", "_sum", "_count")))
    facets = {
        "prometheus_exposition": make_facet(
            "prometheus_exposition",
            {
                "valid": len(errors) == 0,
                "sample_count": samples,
                "declared_types": types,
                "help_count": len(helps),
                "missing_type_headers": missing_type,
                "error_count": len(errors),
                "errors": errors,
            },
            coverage=CoverageDeclaration.complete("prometheus"),
            item_count=samples + len(errors),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="prometheus_exposition",
        facets=facets,
        signatures=[make_signature("prometheus", "valid" if not errors else "invalid", {"samples": samples})],
        source_mode="static_analysis",
        sha256=sha256_hex(text),
    )
