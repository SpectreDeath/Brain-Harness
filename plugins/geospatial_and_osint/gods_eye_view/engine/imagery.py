"""Imagery rendering engine methods delegating to the Node CLI bridge."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..cli_bridge import NodeCliBridge
    from ..models import ImageryRenderResult


def _resolve_bridge() -> NodeCliBridge:
    from .resolvers import resolve_node_cli_bridge

    bridge: NodeCliBridge = resolve_node_cli_bridge()
    return bridge


async def render_sat_ortho(
    lat: float,
    lon: float,
    zoom: int = 21,
    size: int = 2048,
    outdir: str | None = None,
) -> ImageryRenderResult:
    """Stitch high-resolution satellite orthomosaic from 3D Map Tiles."""
    bridge = _resolve_bridge()
    return await bridge.render_sat_ortho(
        lat=lat, lon=lon, zoom=zoom, size=size, outdir=outdir
    )


async def capture_streetview_headings(
    lat: float,
    lon: float,
    fov: int = 90,
    pitch: int = 0,
    neighbors: bool = False,
    outdir: str | None = None,
) -> ImageryRenderResult:
    """Capture 8 compass headings (360 ground view) via Static Street View."""
    bridge = _resolve_bridge()
    return await bridge.capture_streetview_headings(
        lat=lat, lon=lon, fov=fov, pitch=pitch, neighbors=neighbors, outdir=outdir
    )


async def render_globe_snapshot(
    lat: float,
    lon: float,
    altitude_m: float = 1000.0,
    pitch: float = -45.0,
    heading: float = 0.0,
    style: str = "normal",
    outdir: str | None = None,
) -> ImageryRenderResult:
    """Render photorealistic 3D Cesium globe snapshots with post-processing shaders."""
    bridge = _resolve_bridge()
    return await bridge.render_globe_snapshot(
        lat=lat,
        lon=lon,
        altitude_m=altitude_m,
        pitch=pitch,
        heading=heading,
        style=style,
        outdir=outdir,
    )
