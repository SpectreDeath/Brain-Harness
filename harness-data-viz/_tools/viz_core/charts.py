"""Deterministic, dependency-free SVG charts, Vega-Lite v5 specs & offline HTML report rendering.

Every user-controlled string (column names, category labels, titles) is HTML/XML-escaped before it is
interpolated, so charts and reports are safe to open from untrusted datasets.
"""

from __future__ import annotations

import html
import math
from typing import Any, Sequence

VEGA_LITE_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
WIDTH, HEIGHT = 640, 400
_LEFT, _RIGHT, _TOP, _BOTTOM = 68, 24, 48, 70
_PW, _PH = WIDTH - _LEFT - _RIGHT, HEIGHT - _TOP - _BOTTOM
_INK, _GRID, _BAR, _ACCENT = "#1f2937", "#e5e7eb", "#3b82f6", "#ef4444"


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def fmt(value: float) -> str:
    return f"{value:.4g}"


def _short(label: str, limit: int = 16) -> str:
    return label if len(label) <= limit else label[: limit - 1] + "\u2026"


def nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    """Round, human-friendly tick positions covering ``[lo, hi]``."""
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        lo, hi = lo - 1.0, hi + 1.0
    raw = (hi - lo) / max(1, count)
    mag = 10 ** math.floor(math.log10(raw))
    norm = raw / mag
    step = next((m for m in (1.0, 2.0, 5.0, 10.0) if norm <= m), 10.0) * mag
    start = math.floor(lo / step) * step
    ticks: list[float] = []
    t = start
    while t <= hi + step * 1e-9 and len(ticks) < 50:
        ticks.append(round(t, 12))
        t += step
    return ticks


def _frame(title: str, desc: str, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" '
        f'role="img" aria-labelledby="t d" font-family="Helvetica, Arial, sans-serif" font-size="11">'
        f'<title id="t">{esc(title)}</title><desc id="d">{esc(desc)}</desc>'
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>'
        f'<text x="{WIDTH / 2}" y="26" text-anchor="middle" font-size="15" font-weight="bold" fill="{_INK}">{esc(title)}</text>'
        f"{body}</svg>"
    )


def _axes(xlabel: str, ylabel: str, x_ticks: list[tuple[float, str]], y_ticks: list[tuple[float, str]]) -> str:
    parts = [
        f'<line x1="{_LEFT}" y1="{_TOP + _PH}" x2="{_LEFT + _PW}" y2="{_TOP + _PH}" stroke="{_INK}"/>',
        f'<line x1="{_LEFT}" y1="{_TOP}" x2="{_LEFT}" y2="{_TOP + _PH}" stroke="{_INK}"/>',
    ]
    for pos, label in y_ticks:
        parts.append(f'<line x1="{_LEFT}" y1="{pos:.2f}" x2="{_LEFT + _PW}" y2="{pos:.2f}" stroke="{_GRID}"/>')
        parts.append(f'<text x="{_LEFT - 6}" y="{pos + 4:.2f}" text-anchor="end" fill="{_INK}">{esc(label)}</text>')
    for pos, label in x_ticks:
        parts.append(f'<line x1="{pos:.2f}" y1="{_TOP + _PH}" x2="{pos:.2f}" y2="{_TOP + _PH + 4}" stroke="{_INK}"/>')
        parts.append(f'<text x="{pos:.2f}" y="{_TOP + _PH + 18}" text-anchor="middle" fill="{_INK}">{esc(label)}</text>')
    parts.append(f'<text x="{_LEFT + _PW / 2}" y="{HEIGHT - 12}" text-anchor="middle" fill="{_INK}">{esc(xlabel)}</text>')
    parts.append(
        f'<text transform="translate(16 {_TOP + _PH / 2}) rotate(-90)" text-anchor="middle" fill="{_INK}">{esc(ylabel)}</text>'
    )
    return "".join(parts)


def _scale(value: float, lo: float, hi: float, span: float) -> float:
    return (value - lo) / (hi - lo) * span if hi > lo else span / 2.0


def svg_histogram(title: str, column: str, edges: Sequence[float], counts: Sequence[int]) -> str:
    peak = max(max(counts), 1)
    y_ticks_v = nice_ticks(0, peak, 5)
    y_hi = max(y_ticks_v[-1], peak)
    lo, hi = edges[0], edges[-1]
    bars = []
    for i, c in enumerate(counts):
        x0 = _LEFT + _scale(edges[i], lo, hi, _PW)
        x1 = _LEFT + _scale(edges[i + 1], lo, hi, _PW)
        h = _scale(c, 0, y_hi, _PH)
        bars.append(
            f'<rect x="{x0:.2f}" y="{_TOP + _PH - h:.2f}" width="{max(x1 - x0 - 1, 1):.2f}" height="{h:.2f}" fill="{_BAR}">'
            f"<title>{esc(fmt(edges[i]))} to {esc(fmt(edges[i + 1]))}: {c}</title></rect>"
        )
    x_ticks = [(_LEFT + _scale(t, lo, hi, _PW), fmt(t)) for t in nice_ticks(lo, hi, 6) if lo <= t <= hi]
    y_ticks = [(_TOP + _PH - _scale(t, 0, y_hi, _PH), fmt(t)) for t in y_ticks_v]
    body = _axes(column, "count", x_ticks, y_ticks) + "".join(bars)
    return _frame(title, f"Histogram of {column} across {sum(counts)} values in {len(counts)} bins", body)


def svg_bar(title: str, column: str, labels: Sequence[str], values: Sequence[float]) -> str:
    peak = max(max(values), 1)
    y_ticks_v = nice_ticks(0, peak, 5)
    y_hi = max(y_ticks_v[-1], peak)
    slot = _PW / max(1, len(labels))
    bars, x_ticks = [], []
    for i, (label, v) in enumerate(zip(labels, values)):
        h = _scale(v, 0, y_hi, _PH)
        x = _LEFT + slot * i + slot * 0.15
        bars.append(
            f'<rect x="{x:.2f}" y="{_TOP + _PH - h:.2f}" width="{slot * 0.7:.2f}" height="{h:.2f}" fill="{_BAR}">'
            f"<title>{esc(label)}: {esc(fmt(v))}</title></rect>"
        )
        x_ticks.append((x + slot * 0.35, _short(label, 12)))
    y_ticks = [(_TOP + _PH - _scale(t, 0, y_hi, _PH), fmt(t)) for t in y_ticks_v]
    body = _axes(column, "count", x_ticks, y_ticks) + "".join(bars)
    return _frame(title, f"Bar chart of {column} with {len(labels)} categories", body)


def _sample(points: Sequence[tuple[float, float]], limit: int) -> list[tuple[float, float]]:
    if len(points) <= limit:
        return list(points)
    stride = len(points) / limit
    return [points[int(i * stride)] for i in range(limit)]


def svg_scatter(
    title: str,
    xcol: str,
    ycol: str,
    points: Sequence[tuple[float, float]],
    *,
    fit: dict[str, float] | None = None,
    max_points: int = 500,
) -> str:
    shown = _sample(points, max_points)
    xs = [p[0] for p in shown]
    ys = [p[1] for p in shown]
    xt = nice_ticks(min(xs), max(xs), 6)
    yt = nice_ticks(min(ys), max(ys), 5)
    x_lo, x_hi, y_lo, y_hi = xt[0], xt[-1], yt[0], yt[-1]
    dots = "".join(
        f'<circle cx="{_LEFT + _scale(x, x_lo, x_hi, _PW):.2f}" cy="{_TOP + _PH - _scale(y, y_lo, y_hi, _PH):.2f}" r="3" '
        f'fill="{_BAR}" fill-opacity="0.65"/>'
        for x, y in shown
    )
    line = ""
    if fit is not None:
        ya, yb = fit["slope"] * x_lo + fit["intercept"], fit["slope"] * x_hi + fit["intercept"]
        ya, yb = max(y_lo, min(y_hi, ya)), max(y_lo, min(y_hi, yb))
        line = (
            f'<line x1="{_LEFT}" y1="{_TOP + _PH - _scale(fit["slope"] * x_lo + fit["intercept"], y_lo, y_hi, _PH):.2f}" '
            f'x2="{_LEFT + _PW}" y2="{_TOP + _PH - _scale(fit["slope"] * x_hi + fit["intercept"], y_lo, y_hi, _PH):.2f}" '
            f'stroke="{_ACCENT}" stroke-width="2" clip-path="url(#plot)"/>'
        )
    clip = f'<clipPath id="plot"><rect x="{_LEFT}" y="{_TOP}" width="{_PW}" height="{_PH}"/></clipPath>'
    x_ticks = [(_LEFT + _scale(t, x_lo, x_hi, _PW), fmt(t)) for t in xt]
    y_ticks = [(_TOP + _PH - _scale(t, y_lo, y_hi, _PH), fmt(t)) for t in yt]
    body = clip + _axes(xcol, ycol, x_ticks, y_ticks) + dots + line
    desc = f"Scatter plot of {ycol} versus {xcol} with {len(shown)} of {len(points)} points"
    if fit is not None:
        desc += f"; OLS slope {fmt(fit['slope'])}, R squared {fmt(fit['r2'])}"
    return _frame(title, desc, body)


def svg_line(title: str, xcol: str, ycol: str, points: Sequence[tuple[float, float]], *, x_labels: Sequence[str] | None = None) -> str:
    ordered = sorted(points)
    xs = [p[0] for p in ordered]
    ys = [p[1] for p in ordered]
    xt = nice_ticks(min(xs), max(xs), 5)
    yt = nice_ticks(min(ys), max(ys), 5)
    x_lo, x_hi, y_lo, y_hi = min(xs), max(xs), yt[0], yt[-1]
    coords = " ".join(
        f"{_LEFT + _scale(x, x_lo, x_hi, _PW):.2f},{_TOP + _PH - _scale(y, y_lo, y_hi, _PH):.2f}" for x, y in ordered
    )
    if x_labels:
        idxs = sorted({0, len(ordered) // 2, len(ordered) - 1})
        x_ticks = [(_LEFT + _scale(ordered[i][0], x_lo, x_hi, _PW), x_labels[i]) for i in idxs]
    else:
        x_ticks = [(_LEFT + _scale(t, x_lo, x_hi, _PW), fmt(t)) for t in xt if x_lo <= t <= x_hi]
    y_ticks = [(_TOP + _PH - _scale(t, y_lo, y_hi, _PH), fmt(t)) for t in yt]
    body = _axes(xcol, ycol, x_ticks, y_ticks) + f'<polyline points="{coords}" fill="none" stroke="{_BAR}" stroke-width="2"/>'
    return _frame(title, f"Line chart of {ycol} over {xcol} with {len(ordered)} points", body)


def _heat_color(value: float) -> str:
    t = (max(-1.0, min(1.0, value)) + 1.0) / 2.0
    cold, mid, hot = (59, 130, 246), (255, 255, 255), (239, 68, 68)
    a, b, u = (cold, mid, t * 2.0) if t < 0.5 else (mid, hot, (t - 0.5) * 2.0)
    rgb = tuple(int(round(a[i] + (b[i] - a[i]) * u)) for i in range(3))
    return "#%02x%02x%02x" % rgb


def svg_heatmap(title: str, labels: Sequence[str], matrix: Sequence[Sequence[float | None]]) -> str:
    n = len(labels)
    cell = min(_PW, _PH) / max(1, n)
    left = _LEFT + 40
    cells, ticks = [], []
    for i in range(n):
        for j in range(n):
            v = matrix[i][j]
            fill = "#f3f4f6" if v is None else _heat_color(v)
            text = "n/a" if v is None else f"{v:.2f}"
            x, y = left + j * cell, _TOP + i * cell
            cells.append(
                f'<rect x="{x:.2f}" y="{y:.2f}" width="{cell:.2f}" height="{cell:.2f}" fill="{fill}" stroke="#ffffff">'
                f"<title>{esc(labels[i])} vs {esc(labels[j])}: {esc(text)}</title></rect>"
                f'<text x="{x + cell / 2:.2f}" y="{y + cell / 2 + 4:.2f}" text-anchor="middle" fill="{_INK}">{esc(text)}</text>'
            )
    for i, label in enumerate(labels):
        ticks.append(f'<text x="{left - 6}" y="{_TOP + i * cell + cell / 2 + 4:.2f}" text-anchor="end" fill="{_INK}">{esc(_short(label, 10))}</text>')
        ticks.append(
            f'<text transform="translate({left + i * cell + cell / 2:.2f} {_TOP + n * cell + 12}) rotate(35)" fill="{_INK}">{esc(_short(label, 10))}</text>'
        )
    return _frame(title, f"Correlation heatmap across {n} numeric columns", "".join(cells) + "".join(ticks))


def _vl_base(title: str, values: list[dict[str, Any]]) -> dict[str, Any]:
    return {"$schema": VEGA_LITE_SCHEMA, "title": title, "width": 480, "height": 300, "data": {"values": values}}


def vl_histogram(title: str, column: str, edges: Sequence[float], counts: Sequence[int]) -> dict[str, Any]:
    values = [{"bin_start": edges[i], "bin_end": edges[i + 1], "count": counts[i]} for i in range(len(counts))]
    spec = _vl_base(title, values)
    spec["mark"] = "bar"
    spec["encoding"] = {
        "x": {"field": "bin_start", "type": "quantitative", "title": column},
        "x2": {"field": "bin_end"},
        "y": {"field": "count", "type": "quantitative"},
    }
    return spec


def vl_bar(title: str, column: str, top: Sequence[Sequence[Any]]) -> dict[str, Any]:
    spec = _vl_base(title, [{"category": k, "count": c} for k, c in top])
    spec["mark"] = "bar"
    spec["encoding"] = {
        "x": {"field": "category", "type": "nominal", "sort": "-y", "title": column},
        "y": {"field": "count", "type": "quantitative"},
    }
    return spec


def vl_scatter(title: str, xcol: str, ycol: str, points: Sequence[tuple[float, float]], *, max_points: int = 500) -> dict[str, Any]:
    spec = _vl_base(title, [{"x": x, "y": y} for x, y in _sample(points, max_points)])
    spec["layer"] = [
        {"mark": {"type": "point", "filled": True, "opacity": 0.65}},
        {"mark": {"type": "line", "color": "#ef4444"}, "transform": [{"regression": "y", "on": "x"}]},
    ]
    spec["encoding"] = {
        "x": {"field": "x", "type": "quantitative", "title": xcol},
        "y": {"field": "y", "type": "quantitative", "title": ycol},
    }
    return spec


def vl_line(title: str, xcol: str, ycol: str, points: Sequence[tuple[str, float]]) -> dict[str, Any]:
    spec = _vl_base(title, [{"x": x, "y": y} for x, y in points])
    spec["mark"] = {"type": "line", "point": True}
    spec["encoding"] = {
        "x": {"field": "x", "type": "temporal", "title": xcol},
        "y": {"field": "y", "type": "quantitative", "title": ycol},
    }
    return spec


def vl_heatmap(title: str, labels: Sequence[str], matrix: Sequence[Sequence[float | None]]) -> dict[str, Any]:
    values = [
        {"row": labels[i], "col": labels[j], "r": matrix[i][j]}
        for i in range(len(labels))
        for j in range(len(labels))
        if matrix[i][j] is not None
    ]
    spec = _vl_base(title, values)
    spec["mark"] = "rect"
    spec["encoding"] = {
        "x": {"field": "col", "type": "nominal", "title": None},
        "y": {"field": "row", "type": "nominal", "title": None},
        "color": {"field": "r", "type": "quantitative", "scale": {"domain": [-1, 1], "scheme": "redblue", "reverse": True}},
    }
    return spec


def render_html_report(title: str, summary: Sequence[tuple[str, str]], charts: Sequence[tuple[str, str]], notes: Sequence[str] = ()) -> str:
    """Self-contained, script-free HTML report (strict CSP) embedding already-escaped SVG charts."""
    rows = "".join(f"<tr><th scope='row'>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in summary)
    figures = "".join(f"<figure><figcaption>{esc(name)}</figcaption>{svg}</figure>" for name, svg in charts)
    note_html = "".join(f"<li>{esc(n)}</li>" for n in notes)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">"
        f"<title>{esc(title)}</title>"
        "<style>body{font-family:Helvetica,Arial,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#1f2937}"
        "table{border-collapse:collapse}th,td{border:1px solid #e5e7eb;padding:.3rem .7rem;text-align:left}"
        "figure{margin:1.5rem 0}figcaption{font-weight:bold;margin-bottom:.4rem}svg{max-width:100%;height:auto}</style>"
        f"</head><body><h1>{esc(title)}</h1><table>{rows}</table>"
        f"{'<h2>Notes</h2><ul>' + note_html + '</ul>' if note_html else ''}"
        f"<h2>Charts</h2>{figures}</body></html>"
    )
