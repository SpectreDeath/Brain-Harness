"""Canonical deterministic envelopes, 3-valued facets, and provenance for ``kg_core``."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .io_guard import sanitize_path, utc_now_iso

ENVELOPE_SCHEMA = "kg_core.envelope/1"
VALID_COVERAGE_STATUSES = frozenset({"complete", "partial", "unknown"})
VALID_COVERAGE_SCOPES = frozenset({"root", "triples", "ontology", "cypher", "sql_cte", "fusion", "temporal"})
VALID_SOURCE_MODES = frozenset({"offline_capture", "in_memory_db", "derived"})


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

    @classmethod
    def partial(cls, omitted_count: int = 0, scope: str = "root", truncated: bool = True) -> "CoverageDeclaration":
        return cls(scope=scope, status="partial", truncated=truncated, omitted_count=omitted_count)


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
    if not avail.available:
        cov = coverage or CoverageDeclaration(scope="root", status="unknown")
        return {
            "name": name,
            "state": "unknown",
            "availability": avail.to_dict(),
            "coverage": cov.to_dict(),
            "data": None,
            "error": error,
        }
    cov = coverage or CoverageDeclaration.complete()
    return {
        "name": name,
        "state": classify_facet(avail, cov, item_count),
        "availability": avail.to_dict(),
        "coverage": cov.to_dict(),
        "data": data,
        "error": error,
    }


def make_signature(kind: str, name: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"kind": kind, "name": name, "metadata": metadata or {}}


def make_source_provenance(
    source_mode: str = "offline_capture",
    *,
    source_schemas: list[str] | None = None,
    fetched_at_utc: str | None = None,
) -> dict[str, Any]:
    if source_mode not in VALID_SOURCE_MODES:
        raise ValueError(f"Invalid source_mode {source_mode!r}")
    return {
        "source_mode": source_mode,
        "source_schemas": sorted(set(source_schemas or [])),
        "fetched_at_utc": fetched_at_utc or utc_now_iso(),
    }


def make_envelope(
    *,
    target_path: str,
    detected_kind: str,
    facets: dict[str, dict[str, Any]],
    signatures: list[dict[str, Any]] | None = None,
    limitations: list[str] | None = None,
    provider: str = "kg_core",
    source_mode: str = "offline_capture",
    source_schemas: list[str] | None = None,
    sha256: str | None = None,
    size_bytes: int | None = None,
) -> dict[str, Any]:
    artifact: dict[str, Any] = {
        "path": sanitize_path(target_path),
        "detected_kind": detected_kind,
        "sha256": sha256 or sha256_hex(f"{detected_kind}:{sanitize_path(target_path)}"),
        "size_bytes": size_bytes if size_bytes is not None else 0,
    }
    prov = make_source_provenance(source_mode=source_mode, source_schemas=source_schemas)
    core: dict[str, Any] = {
        "schema": ENVELOPE_SCHEMA,
        "artifact": artifact,
        "facets": facets,
        "signatures": signatures or [],
        "limitations": limitations or [],
        "provider": provider,
        "source_provenance": prov,
    }
    core["evidence_id"] = evidence_id(core)
    return core
