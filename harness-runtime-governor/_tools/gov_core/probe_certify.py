"""Runtime-governor wrapper for offline probe / detector / buff certification."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .envelope import CoverageDeclaration, FacetAvailability, canonical_json, make_envelope, make_facet, sha256_hex
from .gov_bundle import pack_gov_bundle
from .io_guard import Budgets, TargetFailure

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "probe_certify.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.probe_certify import (  # noqa: E402
    CERTIFY_LIMITATIONS,
    ProbeCertifyFailure,
    export_certification_kg_triples,
    run_probe_certification,
    strict_loads_registry,
    verify_certification_run,
)
from _compose.probe_certify_synth import (  # noqa: E402
    DEFAULT_RUN_AT,
    make_real_surfaces,
)

PROBE_CERTIFY_FACET_SCHEMA = "gov_core.probe_certify/1"
PROBE_CERTIFY_PIPELINE_REPORT_SCHEMA = "gov_core.probe_certify_pipeline_report/1"


def _map_failure(exc: ProbeCertifyFailure, *, operation: str, path: Path | None = None) -> TargetFailure:
    return TargetFailure("malformed", str(exc), operation=operation, path=str(path) if path else None)


def run_probe_certify_manifest(
    manifest_path: str | Path,
    *,
    as_of_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read probe registry strictly, run offline real-surface certification, verify, pack bundle & export KG triples."""
    b = budgets or Budgets()
    mpath = Path(manifest_path)
    if not mpath.exists() or not mpath.is_file():
        raise TargetFailure("access", f"Missing probe registry file: {mpath.name}", operation="run_probe_certify_manifest", path=str(mpath))
    if mpath.stat().st_size > b.max_bytes:
        raise TargetFailure("selection", f"Probe registry exceeds {b.max_bytes} bytes: {mpath.name}", operation="run_probe_certify_manifest", path=str(mpath))
    try:
        raw_text = mpath.read_text(encoding="utf-8")
        registry = strict_loads_registry(raw_text, max_bytes=b.max_bytes)
        eval_ts = as_of_utc or DEFAULT_RUN_AT
        surfaces = make_real_surfaces()
        run_record = run_probe_certification(
            registry,
            surfaces,
            run_at=eval_ts,
            as_of=eval_ts,
        )
        verify_certification_run(
            run_record,
            registry,
            expected_surfaces=sorted(run_record["surface_summaries"].keys()),
            as_of=eval_ts,
        )
    except ProbeCertifyFailure as exc:
        raise _map_failure(exc, operation="run_probe_certify_manifest", path=mpath) from exc

    digest = sha256_hex(canonical_json(run_record))
    cov_status = "complete" if run_record["overall_verdict"] == "certified" else "partial"
    env = make_envelope(
        target_path=str(mpath),
        detected_kind="probe_certify",
        facets={
            "probe_certify": make_facet(
                "probe_certify",
                {**run_record, "schema": PROBE_CERTIFY_FACET_SCHEMA},
                availability=FacetAvailability(True),
                coverage=CoverageDeclaration(
                    scope="probe_certify",
                    status=cov_status,
                    truncated=False,
                    omitted_count=0,
                ),
                item_count=len(run_record["cases"]),
            )
        },
        limitations=list(CERTIFY_LIMITATIONS),
        source_mode="offline_capture",
        sha256=digest,
    )
    bundle = pack_gov_bundle([env], case_id=run_record["registry_id"], notes="Offline probe/detector/buff certification run")
    kg_triples = export_certification_kg_triples(run_record, harness="harness-runtime-governor")

    return {
        "schema": PROBE_CERTIFY_PIPELINE_REPORT_SCHEMA,
        "case_id": run_record["registry_id"],
        "registry_id": run_record["registry_id"],
        "registry_version": run_record["registry_version"],
        "registry_digest": run_record["registry_digest"],
        "run_at": run_record["run_at"],
        "run_seal": run_record["run_seal"],
        "overall_verdict": run_record["overall_verdict"],
        "surface_summaries": run_record["surface_summaries"],
        "case_count": len(run_record["cases"]),
        "absence_claimable": False,
        "offline_only": True,
        "limitations": list(CERTIFY_LIMITATIONS),
        "bundle": bundle,
        "kg_triples": kg_triples,
    }
