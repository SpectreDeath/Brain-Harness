"""Exploratory data analysis, correlation discovery & multi-format chart synthesis (100% pure stdlib)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .charts import (
    fmt,
    render_html_report,
    svg_bar,
    svg_heatmap,
    svg_histogram,
    svg_line,
    svg_scatter,
    vl_bar,
    vl_heatmap,
    vl_histogram,
    vl_line,
    vl_scatter,
)
from .envelope import make_envelope, make_facet
from .io_guard import Budgets, TargetFailure
from .stats import (
    chi_square_independence,
    describe_numeric,
    fisher_ci,
    histogram,
    linear_fit,
    pearson,
    spearman,
    value_counts,
)
from .tabular import BOOLEAN, CATEGORICAL, DATETIME, NUMERIC, TEXT, Table, load_table, to_number, to_timestamp


def _paired_numeric(xs_raw: list[Any], ys_raw: list[Any]) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    for xv, yv in zip(xs_raw, ys_raw):
        xn, yn = to_number(xv), to_number(yv)
        if xn is not None and yn is not None:
            pairs.append((xn, yn))
    return pairs


def _paired_time_series(ts_raw: list[Any], ys_raw: list[Any]) -> tuple[list[tuple[float, float]], list[str]]:
    triples: list[tuple[float, float, str]] = []
    for tv, yv in zip(ts_raw, ys_raw):
        ts = to_timestamp(tv)
        yn = to_number(yv)
        if ts is not None and yn is not None:
            triples.append((ts, yn, str(tv).strip()[:19]))
    triples.sort(key=lambda item: item[0])
    return [(t, y) for t, y, _ in triples], [lbl for _, _, lbl in triples]


def summarize_table(table: Table, *, source_path: str | None = None, budgets: Budgets | None = None) -> dict[str, Any]:
    """Compute column-level schemas, distributions, missingness, and outlier telemetry."""
    del budgets
    col_profiles: dict[str, dict[str, Any]] = {}
    outlier_columns: list[str] = []
    histograms: dict[str, dict[str, Any]] = {}

    for col in table.columns:
        vals = table.column(col)
        ltype = table.types.get(col, TEXT)
        missing_count = sum(1 for v in vals if v is None or (isinstance(v, str) and not v.strip()))
        prof: dict[str, Any] = {
            "logical_type": ltype,
            "non_null_count": table.row_count - missing_count,
            "missing_count": missing_count,
            "missing_rate": round(missing_count / max(1, table.row_count), 6),
        }
        if ltype == NUMERIC:
            nums = table.numeric_values(col)
            desc = describe_numeric(nums)
            prof["stats"] = desc
            histograms[col] = histogram(nums)
            if desc.get("iqr_outlier_count", 0) > 0:
                outlier_columns.append(col)
        elif ltype in (CATEGORICAL, BOOLEAN):
            non_null = [v for v in vals if v is not None and (not isinstance(v, str) or v.strip())]
            prof["distribution"] = value_counts(non_null, top_k=10)
        elif ltype == DATETIME:
            stamps = sorted((to_timestamp(v), str(v).strip()) for v in vals if to_timestamp(v) is not None)
            if stamps:
                prof["min_iso"] = stamps[0][1]
                prof["max_iso"] = stamps[-1][1]
        else:
            distinct = len({str(v).strip() for v in vals if v is not None and str(v).strip()})
            prof["distinct_count"] = distinct
        col_profiles[col] = prof

    facet_data = {
        "dataset": table.name,
        "row_count": table.row_count,
        "column_count": len(table.columns),
        "truncated": table.truncated,
        "columns": col_profiles,
        "outlier_columns": outlier_columns,
        "histograms": histograms,
    }
    return make_envelope(
        target_path=source_path or table.name,
        detected_kind="viz_eda_summary",
        facets={"eda_summary": make_facet(facet_data)},
    )


def analyze_correlations(table: Table, *, source_path: str | None = None) -> dict[str, Any]:
    """Compute numeric Pearson/Spearman correlation matrices, linear fits & categorical chi-square tests."""
    num_cols = table.columns_of(NUMERIC)[:12]
    n = len(num_cols)
    pearson_mat: list[list[float | None]] = [[None] * n for _ in range(n)]
    spearman_mat: list[list[float | None]] = [[None] * n for _ in range(n)]
    top_pairs: list[dict[str, Any]] = []

    for i in range(n):
        pearson_mat[i][i] = 1.0
        spearman_mat[i][i] = 1.0
        for j in range(i + 1, n):
            pairs = _paired_numeric(table.column(num_cols[i]), table.column(num_cols[j]))
            if len(pairs) < 2:
                continue
            xs = [p[0] for p in pairs]
            ys = [p[1] for p in pairs]
            rp = pearson(xs, ys)
            rs = spearman(xs, ys)
            pr_r = round(rp, 6) if rp is not None else None
            sr_r = round(rs, 6) if rs is not None else None
            pearson_mat[i][j] = pearson_mat[j][i] = pr_r
            spearman_mat[i][j] = spearman_mat[j][i] = sr_r
            fit = linear_fit(xs, ys)
            ci = fisher_ci(rp, len(pairs)) if rp is not None else None
            if rp is not None:
                top_pairs.append({
                    "x": num_cols[i],
                    "y": num_cols[j],
                    "n": len(pairs),
                    "pearson_r": pr_r,
                    "spearman_rho": sr_r,
                    "ci_95": ci,
                    "linear_fit": fit,
                })

    top_pairs.sort(key=lambda item: (-abs(float(item["pearson_r"] or 0.0)), item["x"], item["y"]))

    cat_cols = table.columns_of(CATEGORICAL)[:6]
    chi_tests: list[dict[str, Any]] = []
    for i in range(len(cat_cols)):
        for j in range(i + 1, len(cat_cols)):
            pairs_c = [
                (str(a).strip(), str(b).strip())
                for a, b in zip(table.column(cat_cols[i]), table.column(cat_cols[j]))
                if a is not None and b is not None and str(a).strip() and str(b).strip()
            ]
            res = chi_square_independence(pairs_c)
            if res is not None:
                chi_tests.append({"x": cat_cols[i], "y": cat_cols[j], **res})
    chi_tests.sort(key=lambda item: (float(item["p_value"]), item["x"], item["y"]))

    facet_data = {
        "dataset": table.name,
        "numeric_columns": num_cols,
        "pearson_matrix": pearson_mat,
        "spearman_matrix": spearman_mat,
        "top_pairs": top_pairs,
        "chi_square_tests": chi_tests,
    }
    return make_envelope(
        target_path=source_path or table.name,
        detected_kind="viz_correlations",
        facets={"correlations": make_facet(facet_data)},
    )


def build_visual_artifacts(
    table: Table,
    eda_env: dict[str, Any],
    corr_env: dict[str, Any],
    *,
    source_path: str | None = None,
    budgets: Budgets | None = None,
) -> tuple[dict[str, Any], dict[str, str], str]:
    """Generate SVG charts, Vega-Lite v5 specs, and a CSP-safe offline HTML report."""
    b = budgets or Budgets()
    eda = eda_env["facets"]["eda_summary"]["data"]
    corr = corr_env["facets"]["correlations"]["data"]

    chart_specs: list[dict[str, Any]] = []
    svgs: dict[str, str] = {}

    def _add_chart(cid: str, kind: str, title: str, svg_text: str, vl_spec: dict[str, Any]) -> None:
        if len(chart_specs) >= b.max_charts:
            return
        svgs[cid] = svg_text
        chart_specs.append({"id": cid, "kind": kind, "title": title, "vega_lite": vl_spec, "svg_bytes": len(svg_text.encode("utf-8"))})

    # 1. Numeric distributions (histograms)
    for col in table.columns_of(NUMERIC)[:3]:
        h = eda["histograms"].get(col) or {}
        if h.get("counts"):
            title = f"{table.name}: Distribution of {col}"
            cid = f"hist_{col}"
            _add_chart(
                cid,
                "histogram",
                title,
                svg_histogram(title, col, h["edges"], h["counts"]),
                vl_histogram(title, col, h["edges"], h["counts"]),
            )

    # 2. Categorical frequencies (bar charts)
    for col in table.columns_of(CATEGORICAL)[:3]:
        dist = (eda["columns"].get(col) or {}).get("distribution") or {}
        top = dist.get("top") or []
        if top:
            title = f"{table.name}: {col} Breakdown"
            cid = f"bar_{col}"
            labels = [str(item[0]) for item in top]
            counts = [float(item[1]) for item in top]
            _add_chart(cid, "bar", title, svg_bar(title, col, labels, counts), vl_bar(title, col, top))

    # 3. Time series (line chart) when datetime + numeric exist
    dt_cols = table.columns_of(DATETIME)
    num_cols = table.columns_of(NUMERIC)
    if dt_cols and num_cols:
        tcol, ycol = dt_cols[0], num_cols[0]
        pts, x_labels = _paired_time_series(table.column(tcol), table.column(ycol))
        if len(pts) >= 2:
            title = f"{table.name}: {ycol} over {tcol}"
            cid = f"line_{tcol}_{ycol}"
            vl_pts = list(zip(x_labels, [p[1] for p in pts]))
            _add_chart(
                cid,
                "line",
                title,
                svg_line(title, tcol, ycol, pts, x_labels=x_labels),
                vl_line(title, tcol, ycol, vl_pts),
            )

    # 4. Strongest numeric scatter + OLS trendline
    for pair in (corr.get("top_pairs") or [])[:2]:
        pts = _paired_numeric(table.column(pair["x"]), table.column(pair["y"]))
        if len(pts) >= 2:
            title = f"{table.name}: {pair['y']} vs {pair['x']} (r={fmt(pair['pearson_r'])})"
            cid = f"scatter_{pair['x']}_{pair['y']}"
            _add_chart(
                cid,
                "scatter",
                title,
                svg_scatter(title, pair["x"], pair["y"], pts, fit=pair.get("linear_fit"), max_points=b.max_scatter_points),
                vl_scatter(title, pair["x"], pair["y"], pts, max_points=b.max_scatter_points),
            )

    # 5. Correlation matrix heatmap
    if len(corr.get("numeric_columns") or []) >= 2:
        title = f"{table.name}: Pearson Correlation Matrix"
        _add_chart(
            "corr_heatmap",
            "heatmap",
            title,
            svg_heatmap(title, corr["numeric_columns"], corr["pearson_matrix"]),
            vl_heatmap(title, corr["numeric_columns"], corr["pearson_matrix"]),
        )

    summary_rows = [
        ("Dataset", table.name),
        ("Rows", str(table.row_count)),
        ("Columns", str(len(table.columns))),
        ("Numeric Columns", ", ".join(num_cols) or "none"),
        ("Outlier Columns", ", ".join(eda["outlier_columns"]) or "none"),
        ("Charts Generated", str(len(chart_specs))),
    ]
    notes = [
        f"Outliers detected (1.5*IQR): {', '.join(eda['outlier_columns'])}" if eda["outlier_columns"] else "No 1.5*IQR numeric outliers flagged."
    ]
    if corr.get("top_pairs"):
        top_p = corr["top_pairs"][0]
        notes.append(f"Top numeric correlation: {top_p['x']} vs {top_p['y']} (r={top_p['pearson_r']}, rho={top_p['spearman_rho']})")

    html_doc = render_html_report(
        f"Exploratory Analysis & Visualizations: {table.name}",
        summary_rows,
        [(spec["title"], svgs[spec["id"]]) for spec in chart_specs],
        notes=notes,
    )

    chart_env = make_envelope(
        target_path=source_path or table.name,
        detected_kind="viz_charts",
        facets={
            "charts": make_facet({
                "dataset": table.name,
                "chart_count": len(chart_specs),
                "charts": chart_specs,
                "html_bytes": len(html_doc.encode("utf-8")),
            })
        },
    )
    return chart_env, svgs, html_doc


def profile_dataset_file(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    tbl = load_table(path, budgets=b)
    return summarize_table(tbl, source_path=Path(path).name, budgets=b)


def correlate_dataset_file(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    tbl = load_table(path, budgets=b)
    return analyze_correlations(tbl, source_path=Path(path).name)


def render_charts_file(
    path: str | Path,
    *,
    html_out: str | Path | None = None,
    svg_dir: str | Path | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    tbl = load_table(p, budgets=b)
    eda_env = summarize_table(tbl, source_path=p.name, budgets=b)
    corr_env = analyze_correlations(tbl, source_path=p.name)
    chart_env, svgs, html_doc = build_visual_artifacts(tbl, eda_env, corr_env, source_path=p.name, budgets=b)
    write_artifacts(svgs, chart_env["facets"]["charts"]["data"]["charts"], html_doc, html_out=html_out, svg_dir=svg_dir)
    return chart_env


def write_artifacts(
    svgs: dict[str, str],
    chart_specs: list[dict[str, Any]],
    html_doc: str,
    *,
    html_out: str | Path | None = None,
    svg_dir: str | Path | None = None,
) -> None:
    """Persist standalone HTML report, SVG charts & Vega-Lite JSON specs when requested."""
    import json

    if html_out is not None:
        hp = Path(html_out)
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_text(html_doc, encoding="utf-8")
    if svg_dir is not None:
        sdir = Path(svg_dir)
        sdir.mkdir(parents=True, exist_ok=True)
        spec_by_id = {c["id"]: c["vega_lite"] for c in chart_specs}
        for cid, svg_text in svgs.items():
            (sdir / f"{cid}.svg").write_text(svg_text, encoding="utf-8")
            if cid in spec_by_id:
                (sdir / f"{cid}.vl.json").write_text(json.dumps(spec_by_id[cid], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


__all__ = [
    "TargetFailure",
    "analyze_correlations",
    "build_visual_artifacts",
    "correlate_dataset_file",
    "profile_dataset_file",
    "render_charts_file",
    "summarize_table",
    "write_artifacts",
]
