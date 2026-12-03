"""Shared XSS-safe dark-mode HTML + Mermaid visual brief renderer (stdlib only)."""

from __future__ import annotations

import html
import re
from typing import Any, Iterable

_CSS = """
body { background:#0d1117; color:#c9d1d9; font-family:system-ui,sans-serif; margin:2rem auto; max-width:1100px; padding:0 1rem; }
h1,h2 { color:#f0f6fc; border-bottom:1px solid #30363d; padding-bottom:.4rem; }
.meta { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:.8rem; margin:1rem 0; }
.card { background:#161b22; border:1px solid #30363d; border-radius:8px; padding:.9rem; margin:.6rem 0; }
.row { display:flex; align-items:center; gap:.75rem; margin:.35rem 0; }
.lbl { width:140px; font-family:monospace; font-size:.9rem; }
.bar-wrap { flex:1; background:#21262d; height:14px; border-radius:4px; overflow:hidden; }
.bar { background:#238636; height:100%; }
.val { width:32px; text-align:right; font-family:monospace; }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:.6rem; }
.cell { background:#161b22; border:1px solid #30363d; border-radius:6px; padding:.6rem; }
.cell.active { border-color:#238636; background:#122117; }
.cname { font-family:monospace; font-size:.85rem; color:#8b949e; }
.cval { font-size:1.2rem; font-weight:700; color:#f0f6fc; }
table { width:100%; border-collapse:collapse; margin-top:1rem; font-size:.9rem; }
th,td { border:1px solid #30363d; padding:.5rem; text-align:left; }
th { background:#161b22; }
.ok { color:#3fb950; } .warn { color:#d29922; }
"""
_MERMAID_UNSAFE = re.compile(r'["\[\]{}()<>`|\r\n]')


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def mermaid_label(text: Any, max_len: int = 80) -> str:
    """Neutralize characters that could break out of a quoted Mermaid node label."""
    cleaned = _MERMAID_UNSAFE.sub(" ", str(text)).replace("#", " ").strip()
    return cleaned[:max_len]


def section(title: str, body_html: str) -> str:
    return f"<h2>{esc(title)}</h2>\n{body_html}\n"


def meta_grid(items: Iterable[tuple[str, Any]]) -> str:
    cards = "".join(f"<div class='card'><strong>{esc(k)}</strong><br>{esc(v)}</div>" for k, v in items)
    return f"<div class='meta'>{cards}</div>"


def bar_chart(counts: dict[str, int]) -> str:
    total = max(sum(counts.values()), 1)
    rows = "".join(
        f"<div class='row'><span class='lbl'>{esc(k)}</span>"
        f"<div class='bar-wrap'><div class='bar' style='width:{(v / total) * 100:.1f}%'></div></div>"
        f"<span class='val'>{int(v)}</span></div>"
        for k, v in counts.items()
    )
    return f"<div class='card'>{rows}</div>"


def heat_grid(counts: dict[str, int]) -> str:
    cells = "".join(
        f"<div class='cell {'active' if v > 0 else ''}'><div class='cname'>{esc(k)}</div><div class='cval'>{int(v)}</div></div>"
        for k, v in counts.items()
    )
    return f"<div class='grid'>{cells}</div>"


def table(headers: list[str], rows: Iterable[list[Any]], *, code_columns: frozenset[int] = frozenset()) -> str:
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(
            f"<td><code>{esc(c)}</code></td>" if i in code_columns else f"<td>{esc(c)}</td>" for i, c in enumerate(row)
        ) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def mermaid_block(source: str) -> str:
    return f"<div class='card'><div class='mermaid'>{esc(source)}</div></div>"


def render_page(title: str, *, heading: str | None = None, sections: list[str], mermaid: bool = False) -> str:
    script = (
        "<script src=\"https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js\"></script>\n"
        "<script>mermaid.initialize({startOnLoad:true, theme:'dark'});</script>\n"
        if mermaid else ""
    )
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"UTF-8\">\n"
        f"<title>{esc(title)}</title>\n{script}<style>{_CSS}</style>\n</head>\n<body>\n"
        f"<h1>{esc(heading or title)}</h1>\n" + "\n".join(sections) + "\n</body>\n</html>\n"
    )
