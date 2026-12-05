"""Auto-discovery capability catalog builder and agent task router for spawned harnesses."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .io_guard import ComposeFailure, bounded_read_json, bounded_read_text, canonical_json, sha256_hex

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({"and", "the", "for", "with", "into", "from", "then", "that", "this", "using", "across"})
_CONTRACTS_FILE = Path(__file__).resolve().parent / "port_contracts.json"


def _parse_dock_yaml_basic(text: str) -> dict[str, Any]:
    """Extract name, description, and tools list from dock.yaml using pure stdlib."""
    name = ""
    description_lines: list[str] = []
    tools: list[str] = []
    mode = ""

    for line in text.splitlines():
        if line.startswith("name:"):
            name = line.split(":", 1)[1].strip().strip("'\"")
            mode = ""
        elif line.startswith("description:"):
            val = line.split(":", 1)[1].strip()
            if val:
                description_lines.append(val)
            mode = "description"
        elif line.startswith("tools:"):
            mode = "tools"
        elif line and not line[0].isspace():
            mode = ""
        elif mode == "description" and line.startswith("  "):
            description_lines.append(line.strip())
        elif mode == "tools" and line.lstrip().startswith("- "):
            tools.append(line.lstrip()[2:].strip().strip("'\""))

    return {"name": name, "description": " ".join(description_lines).strip(), "tools": sorted(tools)}


def _parse_readme_sections(text: str) -> tuple[str, list[str]]:
    mission_lines: list[str] = []
    out_of_scope: list[str] = []
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            section = stripped[3:].strip().lower()
            continue
        if section == "mission" and stripped:
            mission_lines.append(stripped)
        elif section == "out of scope" and stripped.startswith("- "):
            out_of_scope.append(stripped[2:].strip())
    return " ".join(mission_lines), out_of_scope


def build_catalog(workspace_root: str | Path) -> dict[str, Any]:
    """Discover all spawned harnesses, merge port contracts, and compute snap-together edges."""
    root = Path(workspace_root).resolve()
    contracts = bounded_read_json(_CONTRACTS_FILE, 1024 * 1024, operation="load_port_contracts")
    if not isinstance(contracts, dict):
        raise ComposeFailure("malformed", "port_contracts.json must be an object", operation="build_catalog", path=_CONTRACTS_FILE)

    harness_dirs = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("harness-"))
    if not harness_dirs:
        raise ComposeFailure("access", f"No harness-* directories found under {root}", operation="build_catalog", path=root)

    entries: list[dict[str, Any]] = []
    for hdir in harness_dirs:
        spec = contracts.get(hdir.name)
        if not isinstance(spec, dict):
            raise ComposeFailure("unsupported", f"Missing port contract entry for {hdir.name}", operation="build_catalog")

        cli_rel = str(spec.get("cli") or "")
        cli_path = (hdir / cli_rel).resolve()
        if not cli_path.is_file():
            raise ComposeFailure("access", f"Declared CLI entrypoint missing for {hdir.name}: {cli_rel}", operation="build_catalog", path=cli_path)

        default_manifest = spec.get("default_manifest")
        if default_manifest and not (hdir / str(default_manifest)).is_file():
            raise ComposeFailure("access", f"Declared fixture manifest missing for {hdir.name}: {default_manifest}", operation="build_catalog")

        dock_meta = _parse_dock_yaml_basic(bounded_read_text(hdir / "dock.yaml", 512 * 1024, operation="read_dock"))
        readme_mission, out_of_scope = _parse_readme_sections(bounded_read_text(hdir / "README.md", 512 * 1024, operation="read_readme"))

        entries.append({
            "harness": hdir.name,
            "core_package": str(spec["core_package"]),
            "cli": cli_rel,
            "default_manifest": default_manifest,
            "mission": readme_mission or dock_meta["description"],
            "tools": dock_meta["tools"],
            "out_of_scope": out_of_scope,
            "domain_tags": list(spec.get("domain_tags") or []),
            "consumes": list(spec.get("consumes") or ["json/any"]),
            "produces": list(spec.get("produces") or []),
        })

    connections: list[dict[str, str]] = []
    for src in entries:
        for dst in entries:
            if src["harness"] == dst["harness"]:
                continue
            shared_ports = [p for p in src["produces"] if p != "json/any" and p in dst["consumes"]]
            for port in shared_ports:
                connections.append({"from": src["harness"], "to": dst["harness"], "port": port})

    body = {
        "schema": "compose_core.catalog/1",
        "harness_count": len(entries),
        "connection_count": len(connections),
        "harnesses": entries,
        "connections": connections,
    }
    return {**body, "catalog_sha256": sha256_hex(canonical_json(body))}


def _tokenize(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS and len(tok) > 1}


def route_task(query: str, catalog: dict[str, Any], *, top_k: int = 5) -> dict[str, Any]:
    """Rank harnesses for a natural-language goal and suggest snap-together connections."""
    q_tokens = _tokenize(query)
    if not q_tokens:
        raise ComposeFailure("selection", "Routing query must contain at least one search token", operation="route_task")

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in catalog.get("harnesses") or []:
        name_toks = _tokenize(item["harness"])
        tag_toks = _tokenize(" ".join(item.get("domain_tags") or []))
        tool_toks = _tokenize(" ".join(item.get("tools") or []))
        mission_toks = _tokenize(item.get("mission") or "")
        oos_toks = _tokenize(" ".join(item.get("out_of_scope") or []))

        hits_tags = sorted(q_tokens & (tag_toks | name_toks))
        hits_tools = sorted(q_tokens & tool_toks)
        hits_mission = sorted(q_tokens & mission_toks)
        oos_hits = sorted(q_tokens & oos_toks)

        score = (3.0 * len(hits_tags)) + (2.0 * len(hits_tools)) + (1.0 * len(hits_mission)) - (1.5 * len(oos_hits))
        if score > 0:
            scored.append((
                round(score, 2),
                {
                    "harness": item["harness"],
                    "score": round(score, 2),
                    "cli": item["cli"],
                    "matched_terms": sorted(set(hits_tags) | set(hits_tools) | set(hits_mission)),
                    "produces": item["produces"],
                    "consumes": item["consumes"],
                },
            ))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["harness"]))
    matches = [entry for _, entry in scored[: max(1, top_k)]]
    matched_names = {m["harness"] for m in matches}
    suggested_edges = [
        conn
        for conn in (catalog.get("connections") or [])
        if conn["from"] in matched_names and conn["to"] in matched_names
    ]
    return {
        "schema": "compose_core.route/1",
        "query": query,
        "match_count": len(matches),
        "matches": matches,
        "suggested_edges": suggested_edges,
    }
