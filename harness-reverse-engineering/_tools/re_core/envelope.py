"""Canonical evidence envelopes and 3-valued facet semantics (stdlib only).

One authoritative implementation of: canonical JSON/SHA-256 identity, facet availability,
absence claimability, envelope construction, and normalization of any dissection envelope
(REA or re_core-built) into a differential observation dossier.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from .io_guard import Budgets, sanitize_path

VALID_STATUSES = frozenset({"unchanged", "changed", "unknown"})
VALID_COVERAGE_STATUSES = frozenset({"complete", "partial", "unknown"})
VALID_COVERAGE_SCOPES = frozenset({"root", "container-entries", "dossier"})
FACET_STATES = frozenset({"available", "absent", "unknown"})
ENVELOPE_SCHEMA = "re_core.envelope/1"


def canonical_json(data: Any) -> str:
    """Deterministic JSON: sorted keys, no insignificant whitespace, UTF-8 safe."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def evidence_id(payload: Any) -> str:
    return "ev:" + sha256_hex(canonical_json(payload))


@dataclass(frozen=True, slots=True)
class FacetAvailability:
    """Explicit observation availability; an unavailable facet MUST explain itself."""

    available: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if not self.available and not (self.reason and self.reason.strip()):
            raise ValueError("A facet marked unavailable must declare a non-empty reason.")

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
    """3-valued state: absence is only ever claimed under complete, untruncated coverage."""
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
        cov = coverage or CoverageDeclaration(status="unknown")
        return {
            "name": name, "state": "unknown", "availability": avail.to_dict(),
            "coverage": cov.to_dict(), "data": None, "error": error,
        }
    # Fail closed: omitted coverage never silently claims complete / absence_claimable.
    cov = coverage or CoverageDeclaration(status="unknown")
    count = item_count if item_count is not None else (len(data) if isinstance(data, (list, dict, tuple)) else None)
    return {
        "name": name, "state": classify_facet(avail, cov, count), "availability": avail.to_dict(),
        "coverage": cov.to_dict(), "data": data, "error": error,
    }


def make_signature(kind: str, name: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {"kind": kind, "name": name, "details": details or {}}
    return {**body, "signature_hash": sha256_hex(canonical_json(body))}


def make_artifact(
    path: str,
    sha256: str,
    size_bytes: int,
    detected_kind: str,
    magic_summary: str,
    *,
    mime_type: str = "application/octet-stream",
    polyglot_warnings: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "path": sanitize_path(path), "sha256": sha256, "size_bytes": size_bytes,
        "detected_kind": detected_kind, "mime_type": mime_type, "magic_summary": magic_summary,
        "polyglot_warnings": list(polyglot_warnings),
    }


def build_envelope(
    *,
    artifact: dict[str, Any],
    facets: dict[str, dict[str, Any]],
    signatures: list[dict[str, Any]],
    tool: str,
    plugin: str = "re_core",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Assemble a REA-compatible dissection envelope so ROL ingest and facet compare work unchanged."""
    provider = {
        "plugin": plugin, "tool": tool, "binary_name": "", "binary_path": "",
        "binary_version": "", "execution_mode": "in_process",
    }
    body = {
        "schema": ENVELOPE_SCHEMA,
        "artifact": artifact,
        "facets": dict(sorted(facets.items())),
        "signatures": signatures,
        "provider": provider,
    }
    body["evidence_id"] = evidence_id(body)
    body["budgets_applied"] = (budgets or Budgets()).to_dict()
    return body


def _synth_reason(entry: dict[str, Any], fallback: str) -> str:
    return str(entry.get("error") or entry.get("reason") or fallback)


def parse_facet_map(raw_map: dict[str, Any]) -> dict[str, FacetAvailability]:
    """Leniently parse third-party facet declarations; unavailable facets always get a reason."""
    parsed: dict[str, FacetAvailability] = {}
    for facet_name, entry in sorted(raw_map.items()):
        if isinstance(entry, bool):
            parsed[str(facet_name)] = FacetAvailability(entry, None if entry else "Facet marked unavailable")
        elif isinstance(entry, dict):
            if isinstance(entry.get("availability"), dict):
                inner = entry["availability"]
                avail = bool(inner.get("available", False))
                reason = inner.get("reason")
            elif "available" in entry:
                avail = bool(entry.get("available", False))
                reason = entry.get("reason")
            elif "state" in entry:
                state = str(entry.get("state", "unknown")).lower()
                avail = state in {"available", "absent"}
                reason = entry.get("error") or entry.get("reason")
                if not avail and not reason:
                    reason = f"Facet state is {state}"
            else:
                avail, reason = False, "Missing availability declaration"
            if not avail and not (reason and str(reason).strip()):
                reason = "Facet marked unavailable"
            parsed[str(facet_name)] = FacetAvailability(avail, None if avail else str(reason))
    return parsed


def extract_facet_availability(payload: Any) -> dict[str, FacetAvailability]:
    """Find the facet availability map in a dossier, envelope, or inspect-wrapped envelope."""
    if not isinstance(payload, dict):
        return {}
    for candidate in (
        payload.get("facet_availability"),
        payload.get("facets"),
        (payload.get("inspect") or {}).get("facets") if isinstance(payload.get("inspect"), dict) else None,
    ):
        if isinstance(candidate, dict) and candidate:
            return parse_facet_map(candidate)
    return {}


def is_dissection_envelope(data: Any) -> bool:
    env = data.get("inspect") if isinstance(data, dict) and isinstance(data.get("inspect"), dict) else data
    return isinstance(env, dict) and isinstance(env.get("facets"), dict) and isinstance(env.get("artifact"), dict)


def normalize_to_dossier(data: dict[str, Any]) -> dict[str, Any]:
    """Project any dissection envelope into a comparable dossier; pass dossiers through untouched."""
    if not is_dissection_envelope(data):
        return data
    env = data["inspect"] if isinstance(data.get("inspect"), dict) and "facets" in data["inspect"] else data
    artifact = env["artifact"]
    provider = env.get("provider") or {}
    signatures = env.get("signatures") or data.get("signatures") or []

    facet_avail: dict[str, dict[str, Any]] = {"identity": {"available": True}}
    any_truncated = any_partial = False
    omitted_total = 0
    for fname, fentry in sorted(env["facets"].items()):
        if not isinstance(fentry, dict):
            continue
        avail_obj = fentry.get("availability") if isinstance(fentry.get("availability"), dict) else {}
        cov = fentry.get("coverage") if isinstance(fentry.get("coverage"), dict) else {}
        any_truncated = any_truncated or bool(cov.get("truncated"))
        any_partial = any_partial or cov.get("status") in {"partial", "unknown"}
        omitted_total += int(cov.get("omitted_count") or 0)
        facet_avail[str(fname)] = {"available": bool(avail_obj.get("available", False)), "reason": avail_obj.get("reason")}

    sig_names = sorted({str(s.get("name", "")) for s in signatures if isinstance(s, dict) and s.get("name")})
    facet_avail["strings_names"] = (
        {"available": True} if sig_names else {"available": False, "reason": "No semantic signature names observed"}
    )
    return {
        "id": env.get("evidence_id"),
        "provider": provider.get("tool") or provider.get("plugin") or "rea",
        "coverage": {
            "scope": "dossier",
            "status": "partial" if (any_truncated or any_partial or omitted_total > 0) else "complete",
            "truncated": any_truncated,
            "omitted_count": omitted_total,
        },
        "facet_availability": facet_avail,
        "identity": {
            "detected_kind": artifact.get("detected_kind"),
            "sha256": artifact.get("sha256"),
            "size_bytes": artifact.get("size_bytes"),
        },
        "strings_names": sig_names,
    }
