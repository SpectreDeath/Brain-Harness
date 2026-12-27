"""Canonical deterministic envelopes, 3-valued facets, and provenance for ``gov_core``."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .io_guard import sanitize_path, utc_now_iso

ENVELOPE_SCHEMA = "gov_core.envelope/1"
VALID_COVERAGE_STATUSES = frozenset({"complete", "partial", "unknown"})
VALID_COVERAGE_SCOPES = frozenset({"root", "session_dag", "sandbox", "review", "context_stack", "patchbay", "budget_ledger", "change_packet", "destructive_guard", "task_workspace", "injection_shield", "blood_effects", "negative_control", "step_budget", "steering_inbox", "policy_compile", "capability_contracts", "time_window", "fleet_scope", "probe_certify", "confinement", "oracle_task", "speculative_draft", "regime_defaults", "prefetch_staging", "sync_sequence", "preflight_plan", "degradation_mode", "capability_meter", "derived_recompute", "spatial_provenance", "adaptive_selector", "queue_scheduler", "tabular_quarantine", "lod_aggregation", "plan_bound_consent", "credential_blast_radius", "three_way_update", "session_surface_isolation", "unattended_recovery", "port_exposure_audit", "known_catch_doctor", "background_job_lifecycle"})
VALID_SOURCE_MODES = frozenset({"offline_capture", "derived"})


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def evidence_id(payload: Any) -> str:
    return "ev:" + sha256_hex(canonical_json(payload))


@dataclass(frozen=True, slots=True)
class FacetAvailability:
    available: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if not self.available and not (self.reason and self.reason.strip()):
            raise ValueError("Unavailable facet must explain why.")

    def to_dict(self) -> dict[str, Any]:
        return {"available": self.available, "reason": self.reason}


@dataclass(frozen=True, slots=True)
class CoverageDeclaration:
    scope: str = "root"
    status: str = "complete"
    truncated: bool = False
    omitted_count: int = 0

    def __post_init__(self) -> None:
        if self.scope not in VALID_COVERAGE_SCOPES:
            raise ValueError(f"Invalid coverage scope {self.scope!r}")
        if self.status not in VALID_COVERAGE_STATUSES:
            raise ValueError(f"Invalid coverage status {self.status!r}")
        if self.omitted_count < 0:
            raise ValueError("omitted_count must be >= 0")

    @property
    def absence_claimable(self) -> bool:
        return self.status == "complete" and not self.truncated and self.omitted_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "status": self.status,
            "truncated": self.truncated,
            "omitted_count": self.omitted_count,
            "absence_claimable": self.absence_claimable,
        }

    @classmethod
    def complete(cls, scope: str = "root") -> "CoverageDeclaration":
        return cls(scope=scope)


def classify_facet(availability: FacetAvailability, coverage: CoverageDeclaration, item_count: int | None) -> str:
    if not availability.available:
        return "unknown"
    if item_count is None or item_count > 0:
        return "available"
    return "absent" if coverage.absence_claimable else "unknown"


def make_facet(
    name: str,
    data: Any = None,
    *,
    availability: FacetAvailability | None = None,
    coverage: CoverageDeclaration | None = None,
    error: str | None = None,
    item_count: int | None = None,
) -> dict[str, Any]:
    avail = availability or FacetAvailability(True)
    cov = coverage or CoverageDeclaration.complete()
    return {
        "name": name,
        "state": classify_facet(avail, cov, item_count),
        "availability": avail.to_dict(),
        "coverage": cov.to_dict(),
        "data": data if avail.available else None,
        "error": error,
    }


def make_signature(kind: str, name: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": kind, "name": name, "metadata": metadata or {}}


def make_envelope(
    *,
    target_path: str,
    detected_kind: str,
    facets: dict[str, dict[str, Any]],
    signatures: list[dict[str, Any]] | None = None,
    limitations: list[str] | None = None,
    provider: str = "gov_core",
    source_mode: str = "offline_capture",
    sha256: str | None = None,
) -> dict[str, Any]:
    if source_mode not in VALID_SOURCE_MODES:
        raise ValueError(f"Invalid source_mode {source_mode!r}")
    core: dict[str, Any] = {
        "schema": ENVELOPE_SCHEMA,
        "artifact": {
            "path": sanitize_path(target_path),
            "detected_kind": detected_kind,
            "sha256": sha256 or sha256_hex(f"{detected_kind}:{sanitize_path(target_path)}"),
            "size_bytes": 0,
        },
        "facets": facets,
        "signatures": signatures or [],
        "limitations": limitations or [],
        "provider": provider,
        "source_provenance": {
            "source_mode": source_mode,
            "fetched_at_utc": utc_now_iso(),
        },
    }
    core["evidence_id"] = evidence_id(core)
    return core
