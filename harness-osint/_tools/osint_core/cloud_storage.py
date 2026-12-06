"""Layer 4: Provider-agnostic cloud storage linking, inventory ingestion & sync planning (stdlib only)."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from .case_manager import append_case_event_and_save, load_verified_case
from .envelope import (
    CoverageDeclaration,
    build_envelope,
    canonical_json,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import (
    Budgets,
    TargetFailure,
    bounded_read_bytes,
    redact_sensitive_text,
    sanitize_path,
    utc_now_iso,
)

SUPPORTED_CLOUD_PROVIDERS = ("gdrive", "dropbox", "onedrive", "s3", "gcs")
_GDRIVE_FOLDER_RE = re.compile(r"/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]{8,})")
_GDRIVE_FILE_RE = re.compile(r"/file/d/([A-Za-z0-9_-]{8,})")
_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{3,512}$")


def parse_cloud_uri(uri: str, *, provider: str | None = None) -> dict[str, str]:
    """Normalize Google Drive URLs and cloud URIs (gdrive://, dropbox://, onedrive://, s3://, gcs://)."""
    raw = str(uri or "").strip()
    if not raw or ".." in raw or "\n" in raw or "\r" in raw:
        raise TargetFailure("selection", f"Invalid cloud storage URI: {uri!r}", operation="parse_cloud_uri")
    if raw.startswith("http://"):
        raise TargetFailure("access", "Refusing insecure http:// cloud storage URI; use https:// or provider scheme", operation="parse_cloud_uri")

    inferred_provider = (provider or "").strip().lower()
    if raw.startswith("https://"):
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if host in {"drive.google.com", "docs.google.com"}:
            m_folder = _GDRIVE_FOLDER_RE.search(parsed.path)
            m_file = _GDRIVE_FILE_RE.search(parsed.path)
            if m_folder:
                rid = m_folder.group(1)
                return {"provider": "gdrive", "remote_id": rid, "kind": "folder", "canonical_uri": f"gdrive://folders/{rid}", "source_uri": raw}
            if m_file:
                rid = m_file.group(1)
                return {"provider": "gdrive", "remote_id": rid, "kind": "file", "canonical_uri": f"gdrive://files/{rid}", "source_uri": raw}
            raise TargetFailure("selection", f"Unrecognized Google Drive URL path: {raw}", operation="parse_cloud_uri")
        if "dropbox.com" in host:
            path_part = parsed.path.lstrip("/") or "root"
            return {"provider": "dropbox", "remote_id": path_part, "kind": "folder", "canonical_uri": f"dropbox://{path_part}", "source_uri": raw}
        if "1drv.ms" in host or "sharepoint.com" in host or "onedrive.live.com" in host:
            path_part = parsed.path.lstrip("/") or "root"
            return {"provider": "onedrive", "remote_id": path_part, "kind": "folder", "canonical_uri": f"onedrive://{path_part}", "source_uri": raw}
        raise TargetFailure("unsupported", f"Unsupported HTTPS cloud host {host!r}", operation="parse_cloud_uri")

    if "://" in raw:
        scheme, _, rest = raw.partition("://")
        scheme = scheme.lower()
        if scheme not in SUPPORTED_CLOUD_PROVIDERS:
            raise TargetFailure("unsupported", f"Unsupported cloud provider scheme {scheme!r}", operation="parse_cloud_uri")
        eff = inferred_provider or scheme
        if eff != scheme:
            raise TargetFailure("conflict", f"Provider {eff!r} conflicts with URI scheme {scheme!r}", operation="parse_cloud_uri")
        clean_rest = rest.strip("/")
        if not clean_rest:
            raise TargetFailure("selection", f"Cloud URI missing target path/ID: {raw}", operation="parse_cloud_uri")
        rid = clean_rest.split("/", 1)[-1] if scheme == "gdrive" and clean_rest.startswith(("folders/", "files/")) else clean_rest
        kind = "folder" if scheme != "gdrive" or "files/" not in clean_rest else "file"
        return {"provider": eff, "remote_id": rid, "kind": kind, "canonical_uri": f"{eff}://{clean_rest}", "source_uri": raw}

    # Allow bare provider + remote ID when provider is explicitly specified (e.g., gdrive folder ID)
    eff = inferred_provider or "gdrive"
    if eff not in SUPPORTED_CLOUD_PROVIDERS or not _ID_RE.fullmatch(raw):
        raise TargetFailure("selection", f"Unable to parse cloud reference {raw!r}", operation="parse_cloud_uri")
    return {"provider": eff, "remote_id": raw, "kind": "folder", "canonical_uri": f"{eff}://folders/{raw}", "source_uri": raw}


def link_cloud_to_case(
    cases_dir: str | Path,
    case_id: str,
    *,
    uri: str,
    provider: str | None = None,
    role: str = "evidence_vault",
    read_only: bool = True,
    label: str = "",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Bind a validated cloud storage folder/bucket URI onto a managed OSINT case."""
    parsed = parse_cloud_uri(uri, provider=provider)
    record, case_file = load_verified_case(cases_dir, case_id, budgets=budgets)
    canonical = parsed["canonical_uri"]
    if any(link.get("canonical_uri") == canonical for link in record.get("cloud_links") or []):
        raise TargetFailure("conflict", f"Cloud remote {canonical!r} already linked to case {case_id!r}", operation="link_cloud_to_case")

    link_entry = {
        "link_id": f"CLD-{len(record.get('cloud_links') or []) + 1:03d}",
        "provider": parsed["provider"],
        "remote_id": parsed["remote_id"],
        "kind": parsed["kind"],
        "canonical_uri": canonical,
        "role": role.strip() or "evidence_vault",
        "read_only": bool(read_only),
        "label": redact_sensitive_text(label.strip())[0],
        "linked_at_utc": utc_now_iso(),
    }
    record.setdefault("cloud_links", []).append(link_entry)
    append_case_event_and_save(
        cases_dir,
        record,
        case_file,
        kind="cloud_linked",
        summary=f"Linked {link_entry['provider']} remote {link_entry['canonical_uri']} (read_only={link_entry['read_only']})",
        details={"link_id": link_entry["link_id"], "provider": link_entry["provider"], "canonical_uri": canonical},
    )

    raw_bytes = json.dumps(link_entry, sort_keys=True, ensure_ascii=False).encode("utf-8")
    art = make_artifact(str(case_file), sha256_hex(raw_bytes), len(raw_bytes), "osint_cloud_link", f"Linked {canonical} -> {case_id}")
    return build_envelope(
        artifact=art,
        facets={"cloud_link": make_facet("cloud_link", {"case_id": case_id, **link_entry}, coverage=CoverageDeclaration.complete("records"), item_count=1)},
        signatures=[make_signature("cloud_link", parsed["provider"], {"remote_id": parsed["remote_id"], "read_only": link_entry["read_only"]})],
        tool="osint_cloud_link",
        source_provenance=make_source_provenance(source_mode="offline_capture", source_url=canonical),
        budgets=budgets,
    )


def _extract_cloud_entries(payload: Any, *, provider_hint: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(payload, list):
        return provider_hint or "gdrive", [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Cloud inventory payload must be a JSON object or list", operation="ingest_cloud_inventory")
    if isinstance(payload.get("files"), list):
        return provider_hint or str(payload.get("provider") or "gdrive"), [x for x in payload["files"] if isinstance(x, dict)]
    if isinstance(payload.get("entries"), list):
        return provider_hint or str(payload.get("provider") or "dropbox"), [x for x in payload["entries"] if isinstance(x, dict)]
    if isinstance(payload.get("Contents"), list):
        return provider_hint or "s3", [x for x in payload["Contents"] if isinstance(x, dict)]
    if isinstance(payload.get("items"), list):
        return provider_hint or str(payload.get("provider") or "gdrive"), [x for x in payload["items"] if isinstance(x, dict)]
    raise TargetFailure("malformed", "Cloud inventory missing recognized list key ('files', 'entries', 'Contents', 'items')", operation="ingest_cloud_inventory")


def ingest_cloud_inventory(
    source_or_payload: str | Path | dict[str, Any] | list[Any],
    *,
    provider: str | None = None,
    remote_uri: str | None = None,
    case_id: str | None = None,
    source_mode: str = "offline_capture",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Normalize Drive/Dropbox/OneDrive/S3 listing JSON into an ``osint_core.envelope/1`` with exposure checks."""
    b = budgets or Budgets()
    if isinstance(source_or_payload, (str, Path)):
        p = Path(source_or_payload)
        raw_bytes = bounded_read_bytes(p, b.max_bytes, operation="ingest_cloud_inventory")
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TargetFailure("malformed", f"Invalid cloud inventory JSON in {sanitize_path(p)}: {exc}", operation="ingest_cloud_inventory", path=p, format="json") from exc
        src_label = str(p)
        src_sha = sha256_hex(raw_bytes)
        src_size = len(raw_bytes)
    else:
        payload = source_or_payload
        raw_str = canonical_json(payload).encode("utf-8")
        src_label = remote_uri or "<cloud_inventory>"
        src_sha = sha256_hex(raw_str)
        src_size = len(raw_str)

    eff_provider, raw_items = _extract_cloud_entries(payload, provider_hint=provider)
    truncated = len(raw_items) > b.max_records
    scanned = raw_items[: b.max_records]
    omitted = max(0, len(raw_items) - len(scanned))

    normalized: list[dict[str, Any]] = []
    public_exposures: list[dict[str, Any]] = []
    mime_counts: dict[str, int] = {}
    total_bytes = 0

    for item in scanned:
        name = redact_sensitive_text(str(item.get("name") or item.get("path_display") or item.get("Key") or item.get("id") or ""))[0]
        fid = str(item.get("id") or item.get("path_lower") or item.get("Key") or name)
        mime = str(item.get("mimeType") or item.get(".tag") or "application/octet-stream")
        size = int(item.get("size") or item.get("Size") or 0)
        checksum = item.get("sha256Checksum") or item.get("md5Checksum") or item.get("content_hash") or item.get("ETag")
        modified = item.get("modifiedTime") or item.get("server_modified") or item.get("LastModified")
        perms = item.get("permissions") or []
        anyone = bool(item.get("shared") and any(isinstance(pr, dict) and pr.get("type") == "anyone" for pr in perms))
        if item.get("public") or anyone:
            public_exposures.append({"id": fid, "name": name})
        mime_counts[mime] = mime_counts.get(mime, 0) + 1
        total_bytes += size
        normalized.append({
            "id": fid,
            "name": name,
            "mime_type": mime,
            "size_bytes": size,
            "checksum": str(checksum).strip('"') if checksum else None,
            "modified_utc": modified,
            "public_link_risk": bool(item.get("public") or anyone),
        })

    data = {
        "provider": eff_provider,
        "remote_uri": remote_uri,
        "case_id": case_id,
        "item_count": len(normalized),
        "total_bytes": total_bytes,
        "mime_counts": dict(sorted(mime_counts.items())),
        "public_exposure_count": len(public_exposures),
        "public_exposures": public_exposures,
        "items": normalized,
    }
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="records", truncated=True) if truncated else CoverageDeclaration.complete("records")
    art = make_artifact(src_label, src_sha, src_size, f"cloud_{eff_provider}_inventory", f"{eff_provider} inventory ({len(normalized)} items)")
    sigs = [make_signature("cloud_inventory", eff_provider, {"items": len(normalized), "public_exposures": len(public_exposures)})]
    return build_envelope(
        artifact=art,
        facets={"cloud_inventory": make_facet("cloud_inventory", data, coverage=cov, item_count=len(normalized))},
        signatures=sigs,
        tool="osint_cloud_ingest",
        source_provenance=make_source_provenance(source_mode=source_mode, source_url=remote_uri),
        budgets=b,
    )


def build_cloud_sync_plan(
    cases_dir: str | Path,
    case_id: str,
    *,
    bundle_path: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Generate a deterministic, non-destructive upload/sync manifest linking a case's local artifacts to its cloud remotes."""
    b = budgets or Budgets()
    record, case_file = load_verified_case(cases_dir, case_id, budgets=b)
    links = list(record.get("cloud_links") or [])
    if not links:
        raise TargetFailure("selection", f"Case {case_id!r} has no linked cloud storage targets", operation="build_cloud_sync_plan")

    artifacts: list[dict[str, Any]] = []
    for ev in record.get("evidence") or []:
        if ev.get("path"):
            artifacts.append({"role": ev.get("kind", "capture"), "path": ev["path"], "sha256": ev.get("artifact_sha256")})

    if bundle_path is not None:
        bp = Path(bundle_path)
        raw = bounded_read_bytes(bp, b.max_bytes, operation="sync_plan_bundle")
        artifacts.append({"role": "case_bundle", "path": sanitize_path(str(bp)), "sha256": sha256_hex(raw)})
    else:
        artifacts.append({"role": "case_record", "path": sanitize_path(str(case_file)), "sha256": sha256_hex(case_file.read_bytes())})

    operations: list[dict[str, Any]] = []
    for link in links:
        prov = link["provider"]
        rid = link["remote_id"]
        for art_item in artifacts:
            cmd_hint = (
                f"gdrive mutate upload {art_item['path']} --parent-id {rid}"
                if prov == "gdrive"
                else f"{prov} sync {art_item['path']} -> {link['canonical_uri']}"
            )
            operations.append({
                "link_id": link["link_id"],
                "provider": prov,
                "target_uri": link["canonical_uri"],
                "blocked_by_readonly": bool(link.get("read_only", True)),
                "local_path": art_item["path"],
                "sha256": art_item["sha256"],
                "cli_hint": cmd_hint,
            })

    plan_data = {
        "case_id": case_id,
        "link_count": len(links),
        "artifact_count": len(artifacts),
        "operation_count": len(operations),
        "operations": operations,
    }
    raw_bytes = json.dumps(plan_data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    art = make_artifact(str(case_file), sha256_hex(raw_bytes), len(raw_bytes), "osint_cloud_sync_plan", f"Sync plan for {case_id} ({len(operations)} ops)")
    return build_envelope(
        artifact=art,
        facets={"cloud_sync_plan": make_facet("cloud_sync_plan", plan_data, coverage=CoverageDeclaration.complete("records"), item_count=len(operations))},
        signatures=[make_signature("cloud_sync_plan", case_id, {"operations": len(operations)})],
        tool="osint_cloud_sync_plan",
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )
