"""Runtime-governor core seam for t3os #6 listening-port exposure audit with LAN-trust honesty.

Wires three live offline governance surfaces:
1. ``confinement`` — surfaces reachability table, firewall coverage gaps, container bypass ports, and uninventoried listeners.
2. ``steering_inbox`` — surfaces shared-network LAN-trust caveats, elevated control-plane auth ports, and unallowlisted public exposure alerts.
3. ``policy_compile`` — enforces public allowlist floors, deny-all empty allowlist, firewall mode, and staleness limits.

De-scoped (unwired) surfaces: ``live_socket_probe``,
``live_nftables_enforcer``, ``live_docker_daemon_inspector``,
``live_tailnet_peer_probe``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, canonical_json, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "port_exposure_audit.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.port_exposure_audit import (  # noqa: E402
    DE_SCOPED_SURFACES,
    PORT_EXPOSURE_LIMITATIONS,
    WIRED_SURFACES,
    PortExposureFailure,
    evaluate_port_exposure_audit,
    export_port_exposure_kg_triples,
    project_to_confinement,
    project_to_policy_compile,
    project_to_steering_inbox,
    strict_loads,
)

PORT_EXPOSURE_AUDIT_MANIFEST_SCHEMA = "gov_core.port_exposure_audit_manifest/1"
PORT_EXPOSURE_AUDIT_FACET_SCHEMA = "gov_core.port_exposure_audit/1"
PORT_EXPOSURE_AUDIT_PIPELINE_REPORT_SCHEMA = "gov_core.port_exposure_audit_pipeline_report/1"

ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset({"schema", "case_id", "as_of_utc", "node_id", "notes", "cases"})
ALLOWED_CASE_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "surface",
        "listeners",
        "inventory",
        "firewall",
        "policy",
        "declared_label",
        "declared_scope",
    }
)


def _require_strict_str(val: Any, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise PortExposureFailure("type_error", f"{field} must be a non-empty strict str")
    return val


def evaluate_port_exposure_audit_manifest(
    manifest: dict[str, Any],
    *,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Strictly evaluate a multi-case listening-port exposure audit manifest across wired surfaces with source-rederived KG triples."""
    if not isinstance(manifest, dict):
        raise PortExposureFailure("invalid_manifest", "manifest must be a JSON object")
    unknown_manifest = sorted(set(manifest.keys()) - ALLOWED_MANIFEST_KEYS)
    if unknown_manifest:
        raise PortExposureFailure("unknown_key", f"Unknown key(s) in manifest: {unknown_manifest}")
    if manifest.get("schema") != PORT_EXPOSURE_AUDIT_MANIFEST_SCHEMA:
        raise PortExposureFailure("invalid_manifest_schema", f"schema must be {PORT_EXPOSURE_AUDIT_MANIFEST_SCHEMA!r}")
    if "case_id" not in manifest:
        raise PortExposureFailure("missing_case_id", "manifest missing required case_id")
    case_id = _require_strict_str(manifest["case_id"], "manifest.case_id")
    if "notes" in manifest and manifest["notes"] is not None and not isinstance(manifest["notes"], str):
        raise PortExposureFailure("type_error", "manifest.notes must be str or null")
    eff_as_of = as_of_utc if as_of_utc is not None else manifest.get("as_of_utc")
    if not isinstance(eff_as_of, str) or not eff_as_of:
        raise PortExposureFailure("missing_as_of_utc", "manifest requires as_of_utc")
    node_id = (
        _require_strict_str(manifest["node_id"], "manifest.node_id")
        if ("node_id" in manifest and manifest["node_id"] is not None)
        else "node-a1"
    )
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise PortExposureFailure("invalid_cases", "manifest.cases must be a non-empty list")

    case_results: list[dict[str, Any]] = []
    combined_triples: list[dict[str, Any]] = []
    seen_rids: set[str] = set()

    for idx, c in enumerate(cases):
        if not isinstance(c, Mapping):
            raise PortExposureFailure("invalid_case", f"cases[{idx}] must be an object")
        unknown_case = sorted(set(c.keys()) - ALLOWED_CASE_KEYS)
        if unknown_case:
            raise PortExposureFailure("unknown_key", f"Unknown key(s) in cases[{idx}]: {unknown_case}")
        if "run_id" not in c:
            raise PortExposureFailure("invalid_case", f"cases[{idx}] missing run_id")
        rid = _require_strict_str(c["run_id"], f"cases[{idx}].run_id")
        if rid in seen_rids:
            raise PortExposureFailure("duplicate_run_id", f"Duplicate run_id in manifest: {rid!r}")
        seen_rids.add(rid)

        surface = (
            _require_strict_str(c["surface"], f"cases[{idx}].surface")
            if ("surface" in c and c["surface"] is not None)
            else "confinement"
        )
        if surface not in WIRED_SURFACES:
            raise PortExposureFailure("unsupported_surface", f"{rid}: unsupported surface {surface!r}")

        verify_source = {
            "run_id": rid,
            "surface": surface,
            "node_id": node_id,
            "listeners": c.get("listeners"),
            "inventory": c.get("inventory"),
            "firewall": c.get("firewall"),
            "as_of_utc": eff_as_of,
            "policy": c.get("policy"),
            "declared_label": c.get("declared_label"),
            "declared_scope": c.get("declared_scope"),
        }
        report = evaluate_port_exposure_audit(**verify_source)
        kg_obj = export_port_exposure_kg_triples(report, verify_source=verify_source)
        combined_triples.extend(kg_obj["triples"])

        case_results.append(
            {
                "run_id": rid,
                "surface": surface,
                "verdict": report["verdict"],
                "claim_blocked": report["claim_blocked"],
                "partial": report["partial"],
                "status_freshness": report["status_freshness"],
                "is_stale": report["is_stale"],
                "firewall_mode": report["firewall_mode"],
                "lan_trust_declared": report["lan_trust_declared"],
                "lan_safe_claim_allowed": False,
                "shared_network_caveat": report["shared_network_caveat"],
                "public_allowlist": report["public_allowlist"],
                "public_allowlist_empty_deny_all": report["public_allowlist_empty_deny_all"],
                "uncovered_listener_ports": report["uncovered_listener_ports"],
                "container_bypass_ports": report["container_bypass_ports"],
                "uninventoried_listener_ports": report["uninventoried_listener_ports"],
                "unobserved_inventory_ports": report["unobserved_inventory_ports"],
                "fleet_wide_verified": False,
                "refusals": report["refusals"],
                "contradictions": report["contradictions"],
                "caveats": report["caveats"],
                "label_contradicts_shape": report["label_contradicts_shape"],
                "denominator": report["denominator"],
                "listener_audits": report["listener_audits"],
                "reachability_table": report["reachability_table"],
                "control_plane_inventory": report["control_plane_inventory"],
                "confinement_projection": project_to_confinement(report, verify_source=verify_source),
                "steering_inbox_projection": project_to_steering_inbox(report, verify_source=verify_source),
                "policy_compile_projection": project_to_policy_compile(report, verify_source=verify_source),
                "evaluation_seal": report["evaluation_seal"],
                "absence_claimable": False,
            }
        )

    facet_data = {
        "schema": PORT_EXPOSURE_AUDIT_FACET_SCHEMA,
        "case_id": case_id,
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PORT_EXPOSURE_LIMITATIONS),
        "absence_claimable": False,
    }
    env = make_envelope(
        target_path=case_id,
        detected_kind="port_exposure_audit",
        facets={
            "port_exposure_audit": make_facet(
                "port_exposure_audit",
                facet_data,
                coverage=CoverageDeclaration(scope="port_exposure_audit", status="partial", omitted_count=0),
                item_count=len(case_results),
            )
        },
        signatures=[make_signature("port_exposure_audit", case_id, {"case_count": len(case_results)})],
        source_mode="derived",
        sha256=sha256_hex(canonical_json(facet_data)),
    )
    bundle = pack_gov_bundle(
        [env],
        case_id=case_id,
        notes="Listening-port exposure audit with LAN-trust honesty across confinement, steering_inbox, and policy_compile (t3os #6)",
    )
    kg_triples = {
        "schema": "gov_core.kg_triples/1",
        "subject": bundle["bundle_id"],
        "triple_count": len(combined_triples),
        "absence_claimable": False,
        "triples": combined_triples,
    }
    return {
        "schema": PORT_EXPOSURE_AUDIT_PIPELINE_REPORT_SCHEMA,
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "case_count": len(case_results),
        "cases": case_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "absence_claimable": False,
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


def run_port_exposure_audit_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    raw_bytes = bounded_read_bytes(mp, b.max_bytes, operation="run_port_exposure_audit_manifest")
    try:
        manifest = strict_loads(raw_bytes.decode("utf-8"), max_bytes=b.max_bytes)
        return evaluate_port_exposure_audit_manifest(manifest, as_of_utc=as_of_utc)
    except (UnicodeDecodeError, PortExposureFailure) as exc:
        raise TargetFailure("malformed", str(exc), operation="run_port_exposure_audit_manifest", path=str(mp)) from exc
