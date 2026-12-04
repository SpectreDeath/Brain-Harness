"""Offline God's Eye View telemetry, critical-infra proximity, and pinhole camera reprojection."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .crs_guard import haversine_m
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text


def equirectangular_ray(
    *,
    yaw_deg: float,
    pitch_deg: float,
    hfov_deg: float = 90.0,
    pixel_x: float = 0.5,
    pixel_y: float = 0.5,
) -> dict[str, float]:
    """Compute inverse-sampled pinhole camera ray (azimuth_deg, elevation_deg) from normalized [0,1] image coords."""
    dx = (pixel_x - 0.5) * 2.0 * math.tan(math.radians(hfov_deg / 2.0))
    dy = (0.5 - pixel_y) * 2.0 * math.tan(math.radians(hfov_deg / 2.0))
    az = (yaw_deg + math.degrees(math.atan2(dx, 1.0))) % 360.0
    el = max(-90.0, min(90.0, pitch_deg + math.degrees(math.atan2(dy, math.hypot(1.0, dx)))))
    return {"azimuth_deg": round(az, 3), "elevation_deg": round(el, 3)}


def analyze_offline_telemetry(
    records: list[dict[str, Any]],
    *,
    infra_sites: list[dict[str, Any]] | None = None,
    proximity_threshold_m: float = 5_000.0,
    source_label: str = "<gev_telemetry>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Analyze offline ADS-B/AIS/infra telemetry JSONL records and flag inferred proximity hypotheses."""
    b = budgets or Budgets()
    valid_tracks: list[dict[str, Any]] = []
    rejected = 0

    for rec in records[: b.max_records]:
        try:
            lat = float(rec["lat"])
            lon = float(rec["lon"])
        except (KeyError, TypeError, ValueError):
            rejected += 1
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            rejected += 1
            continue
        valid_tracks.append({
            "track_id": str(rec.get("track_id") or rec.get("id") or f"trk-{len(valid_tracks) + 1}"),
            "kind": str(rec.get("kind") or "observation"),
            "lat": lat,
            "lon": lon,
            "timestamp_utc": rec.get("timestamp_utc") or rec.get("ts"),
            "source_mode": "offline_capture",
        })

    proximity_alerts: list[dict[str, Any]] = []
    for trk in valid_tracks:
        for site in infra_sites or []:
            slat = float(site["lat"])
            slon = float(site["lon"])
            dist = haversine_m(trk["lat"], trk["lon"], slat, slon)
            if dist <= proximity_threshold_m:
                proximity_alerts.append({
                    "track_id": trk["track_id"],
                    "site_id": str(site.get("site_id") or site.get("name") or "infra"),
                    "distance_m": round(dist, 2),
                    "threshold_m": proximity_threshold_m,
                    "inferred": True,
                    "note": "Spatial proximity correlation is an analytical hypothesis, not confirmed intent.",
                })

    cov = CoverageDeclaration.partial(omitted_count=rejected, scope="telemetry") if rejected else CoverageDeclaration.complete("telemetry")
    facets = {
        "telemetry_observations": make_facet(
            "telemetry_observations",
            {
                "track_count": len(valid_tracks),
                "rejected_count": rejected,
                "tracks": valid_tracks,
            },
            coverage=cov,
            item_count=len(valid_tracks),
        ),
        "proximity_hypotheses": make_facet(
            "proximity_hypotheses",
            {
                "alert_count": len(proximity_alerts),
                "inferred": True,
                "alerts": proximity_alerts,
            },
            coverage=cov,
            item_count=len(proximity_alerts),
        ),
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="gev_telemetry",
        facets=facets,
        signatures=[make_signature("gev_telemetry", "offline_tracks", {"tracks": len(valid_tracks), "alerts": len(proximity_alerts)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(valid_tracks, sort_keys=True)),
    )


def analyze_telemetry_jsonl(
    path: str | Path,
    *,
    infra_sites: list[dict[str, Any]] | None = None,
    proximity_threshold_m: float = 5_000.0,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="analyze_telemetry_jsonl")
    records: list[dict[str, Any]] = []
    for idx, line in enumerate(text.splitlines(), 1):
        clean = line.strip()
        if not clean:
            continue
        try:
            obj = json.loads(clean)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid JSONL line {idx}: {exc}", operation="analyze_telemetry_jsonl", path=path, format="jsonl") from exc
        if isinstance(obj, dict):
            records.append(obj)
    return analyze_offline_telemetry(
        records,
        infra_sites=infra_sites,
        proximity_threshold_m=proximity_threshold_m,
        source_label=str(path),
        budgets=b,
    )
