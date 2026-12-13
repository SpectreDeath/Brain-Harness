"""Directory identity diff (`rea-directory-tree` v1) & secret-scrubbed release exposure audit (stdlib only).

Public interface:
  dir_digest(path, *, budgets=None) -> dict
  diff_directories(left, right, *, budgets=None) -> DifferentialReport dict
  audit_release_exposure(path, *, budgets=None, strict_budgets=False) -> Envelope dict
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import tarfile
from typing import Any
import zipfile

from . import _pkg_archives as pa
from .directory_identity import KIND_NAMES, compute_directory_identity
from .envelope import CoverageDeclaration, build_envelope, canonical_json, make_artifact, make_facet, make_signature, sha256_hex
from .io_guard import BudgetExceededError, Budgets, TargetFailure, bounded_read_bytes, sanitize_path, sha256_file

PLUGIN = "re_core.release_diff"


def dir_digest(path: str | os.PathLike[str], *, budgets: Budgets | None = None, include_records: bool = False) -> dict[str, Any]:
    """Compute a REA v7.0 `rea-directory-tree` v1 content identity for ``path``."""
    b = budgets or Budgets()
    ident = compute_directory_identity(path, max_members=b.max_members, max_file_bytes=b.max_member_bytes, max_total_bytes=b.max_bytes)
    out = ident.to_dict(include_records=include_records)
    out["path"] = sanitize_path(path)
    return out


def _serialize_dim_for_digest(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "dimension": d["dimension"],
        "status": d["status"],
        "conclusion_kind": d["conclusion_kind"],
        "left_digest": d["left_digest"],
        "right_digest": d["right_digest"],
        "left_count": d["left_count"],
        "right_count": d["right_count"],
        "limitations": list(d["limitations"]),
    }


def diff_directories(left: str | os.PathLike[str], right: str | os.PathLike[str], *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Compare two directories via `rea-directory-tree` v1 and emit a valid DifferentialReport."""
    b = budgets or Budgets()
    l_id = compute_directory_identity(left, max_members=b.max_members, max_file_bytes=b.max_member_bytes, max_total_bytes=b.max_bytes)
    r_id = compute_directory_identity(right, max_members=b.max_members, max_file_bytes=b.max_member_bytes, max_total_bytes=b.max_bytes)

    dims: list[dict[str, Any]] = []
    report_limits: list[str] = []

    if l_id.status != "complete" or r_id.status != "complete":
        limits = [f"left: {m}" for m in l_id.limitations] + [f"right: {m}" for m in r_id.limitations]
        report_limits.extend(limits)
        dims.append({
            "dimension": "identity",
            "status": "unknown",
            "conclusion_kind": "unresolved",
            "left_digest": None,
            "right_digest": None,
            "left_count": None,
            "right_count": None,
            "limitations": limits or ["partial directory walk"],
            "evidence_links": [],
        })
        dims.append({
            "dimension": "references",
            "status": "unknown",
            "conclusion_kind": "unresolved",
            "left_digest": None,
            "right_digest": None,
            "left_count": None,
            "right_count": None,
            "limitations": ["member delta omitted because at least one directory walk was partial"],
            "evidence_links": [],
        })
        overall = "unknown"
        changes: dict[str, Any] = {"added": [], "removed": [], "modified": [], "kind_changed": []}
    else:
        l_map = {r.path_text: r for r in l_id.records}
        r_map = {r.path_text: r for r in r_id.records}
        added = sorted(k for k in r_map if k not in l_map)
        removed = sorted(k for k in l_map if k not in r_map)
        modified: list[str] = []
        kind_changed: list[dict[str, str]] = []
        for k in sorted(set(l_map) & set(r_map)):
            lr, rr = l_map[k], r_map[k]
            if lr.kind != rr.kind:
                kind_changed.append({"path": k, "left_kind": KIND_NAMES[lr.kind], "right_kind": KIND_NAMES[rr.kind]})
            elif lr.content_sha256 != rr.content_sha256 or lr.target != rr.target:
                modified.append(k)
        changes = {"added": added, "removed": removed, "modified": modified, "kind_changed": kind_changed}
        same_root = l_id.sha256 == r_id.sha256
        dims.append({
            "dimension": "identity",
            "status": "unchanged" if same_root else "changed",
            "conclusion_kind": "derived_relationship",
            "left_digest": l_id.sha256,
            "right_digest": r_id.sha256,
            "left_count": l_id.member_count,
            "right_count": r_id.member_count,
            "limitations": [],
            "evidence_links": [],
        })
        delta_count = len(added) + len(removed) + len(modified) + len(kind_changed)
        dims.append({
            "dimension": "references",
            "status": "unchanged" if delta_count == 0 else "changed",
            "conclusion_kind": "derived_relationship",
            "left_digest": sha256_hex(canonical_json([r.describe() for r in l_id.records])),
            "right_digest": sha256_hex(canonical_json([r.describe() for r in r_id.records])),
            "left_count": l_id.member_count,
            "right_count": r_id.member_count,
            "limitations": [],
            "evidence_links": [],
        })
        overall = "unchanged" if same_root else "changed"

    dims.sort(key=lambda d: d["dimension"])
    summary_digest = sha256_hex(canonical_json([_serialize_dim_for_digest(d) for d in dims]))
    return {
        "version": "1.0.0",
        "report_id": f"rep:{summary_digest}",
        "overall_status": overall,
        "summary_digest": summary_digest,
        "evidence": {
            "left": f"ev:{l_id.sha256}" if l_id.sha256 else "ev:partial-left",
            "right": f"ev:{r_id.sha256}" if r_id.sha256 else "ev:partial-right",
        },
        "dimensions": dims,
        "limitations": report_limits,
        "member_changes": changes,
    }


def audit_release_exposure(
    path: str | os.PathLike[str],
    *,
    budgets: Budgets | None = None,
    strict_budgets: bool = False,
) -> dict[str, Any]:
    """Passively scan a directory or archive for .map, .env, .git, keys, and tokens with strict redaction."""
    b = budgets or Budgets()
    p = Path(path)
    if not p.exists():
        raise TargetFailure("selection", "target does not exist", operation="audit-exposure", path=p)

    findings: list[dict[str, Any]] = []
    scanned = 0
    omitted = 0
    truncated = False

    if p.is_dir():
        ident = compute_directory_identity(p, max_members=b.max_members, max_file_bytes=b.max_member_bytes, max_total_bytes=b.max_bytes)
        if ident.status == "partial":
            if strict_budgets:
                raise BudgetExceededError("max_members", b.max_members, ident.member_count + 1, operation="audit-exposure")
            truncated = True
            omitted += 1
        for rec in ident.records:
            rel = rec.path_text
            if rec.kind == 2 and rel.split("/")[-1] == ".git":
                findings.append({"rule_id": "git_metadata_shipped", "path": rel, "offset": 0, "preview": ".git"})
            elif rec.kind == 1:
                scanned += 1
                f_path = p / rel
                if f_path.stat().st_size <= b.max_member_bytes:
                    blob = bounded_read_bytes(f_path, b.max_member_bytes, operation="exposure-scan")
                    findings.extend(pa.scan_bytes_for_exposure(blob, rel, max_findings=b.max_records))
        sha = ident.sha256 or "partial"
        size_bytes = 0
        kind = "directory"
    elif zipfile.is_zipfile(p):
        sha = sha256_file(p, b.max_bytes, operation="audit-exposure")
        size_bytes = p.stat().st_size
        kind = "zip_archive"
        zf, members, unsafe_paths, cov = pa.open_zip_inventory(p, b, fmt="zip", strict_budgets=strict_budgets)
        if cov is not None:
            truncated = True
            omitted += cov.omitted_count
        for up in unsafe_paths:
            findings.append({"rule_id": "unsafe_archive_path", "path": up, "offset": 0, "preview": sanitize_path(up)})
        with zf:
            for m in members:
                if m["is_dir"] or m["unsafe_path"]:
                    continue
                scanned += 1
                info = zf.getinfo(m["name"])
                if info.file_size <= b.max_member_bytes:
                    blob = pa._read_zip_member(zf, info, b.max_member_bytes, fmt="audit-exposure")
                    findings.extend(pa.scan_bytes_for_exposure(blob, m["name"], max_findings=b.max_records))
                else:
                    omitted += 1
                    truncated = True
    else:
        # Try tar or single regular file
        raw = bounded_read_bytes(p, b.max_bytes, operation="audit-exposure")
        sha = sha256_hex(raw)
        size_bytes = len(raw)
        try:
            tf = tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")
            kind = "tar_archive"
            with tf:
                for ti in tf:
                    if scanned >= b.max_members:
                        if strict_budgets:
                            raise BudgetExceededError("max_members", b.max_members, scanned + 1, operation="audit-exposure")
                        truncated = True
                        omitted += 1
                        continue
                    if pa.is_unsafe_archive_path(ti.name):
                        findings.append({"rule_id": "unsafe_archive_path", "path": ti.name, "offset": 0, "preview": sanitize_path(ti.name)})
                        continue
                    if ti.isfile():
                        scanned += 1
                        if ti.size <= b.max_member_bytes:
                            f = tf.extractfile(ti)
                            if f is not None:
                                findings.extend(pa.scan_bytes_for_exposure(f.read(b.max_member_bytes), ti.name, max_findings=b.max_records))
                        else:
                            omitted += 1
                            truncated = True
        except tarfile.TarError:
            kind = "file"
            scanned = 1
            findings.extend(pa.scan_bytes_for_exposure(raw, sanitize_path(p), max_findings=b.max_records))

    findings = findings[: b.max_records]
    no_exposure_observed: bool | None
    if scanned == 0 or truncated:
        # Strict absence guard (#15133): zero or incomplete checks keep no-exposure unknown (None)
        no_exposure_observed = None
    else:
        no_exposure_observed = len(findings) == 0

    cov_out = CoverageDeclaration.partial(omitted, scope="container-entries", truncated=True) if truncated else CoverageDeclaration.complete("container-entries")
    facet = make_facet(
        "release_exposure",
        {
            "scanned_files": scanned,
            "finding_count": len(findings),
            "no_exposure_observed_in_assessed_checks": no_exposure_observed,
            "findings": findings,
        },
        coverage=cov_out,
        item_count=len(findings),
    )
    sigs = [make_signature("exposure_finding", f["rule_id"], {"path": f["path"]}) for f in findings[:25]]
    artifact = make_artifact(str(p), sha, size_bytes, kind, "Release Exposure Audit Target")
    return build_envelope(artifact=artifact, facets={"release_exposure": facet}, signatures=sigs, tool="audit_release_exposure", plugin=PLUGIN, budgets=b)
