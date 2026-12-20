"""Convention-first capability catalog builder and agent task router for spawned harnesses."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_guard import ComposeFailure, bounded_read_json, bounded_read_text, canonical_json, discover_harness_dirs, sha256_hex, tokenize_term_set

_STOPWORDS = frozenset({"and", "the", "for", "with", "into", "from", "then", "that", "this", "using", "across"})
_CONTRACTS_FILE = Path(__file__).resolve().parent / "port_contracts.json"


def parse_dock_yaml_basic(text: str) -> dict[str, Any]:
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
        elif mode == "tools" and line.lstrip().startswith("- "):
            tools.append(line.lstrip()[2:].strip().strip("'\""))
        elif line and not line[0].isspace():
            mode = ""
        elif mode == "description" and line.startswith("  "):
            description_lines.append(line.strip())

    return {"name": name, "description": " ".join(description_lines).strip(), "tools": sorted(tools)}


def parse_readme_summary(text: str) -> dict[str, Any]:
    """Parse title, Mission paragraph, Out of Scope bullets, and Use Cases bullets in one pass."""
    title = ""
    mission_lines: list[str] = []
    out_of_scope: list[str] = []
    use_cases: list[str] = []
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not title and stripped.startswith("# "):
            title = stripped[2:].strip()
            continue
        if stripped.startswith("## "):
            section = stripped[3:].strip().lower()
            continue
        if section == "mission" and stripped:
            mission_lines.append(stripped)
        elif section == "out of scope" and stripped.startswith("- "):
            out_of_scope.append(stripped[2:].strip())
        elif section == "use cases" and stripped.startswith("- "):
            use_cases.append(stripped[2:].strip())
    return {
        "title": title,
        "mission": " ".join(mission_lines),
        "out_of_scope": out_of_scope,
        "use_cases": use_cases,
    }


def parse_readme_sections(text: str) -> tuple[str, list[str]]:
    """Return ``(mission, out_of_scope)`` extracted cleanly via :func:`parse_readme_summary`."""
    summary = parse_readme_summary(text)
    return str(summary["mission"]), list(summary["out_of_scope"])


_parse_dock_yaml_basic = parse_dock_yaml_basic
_parse_readme_sections = parse_readme_sections


def _infer_harness_defaults(hdir: Path) -> dict[str, Any]:
    """Infer core package, CLI entrypoint, fixture manifest, and default ports by convention."""
    core_dirs = sorted(p for p in (hdir / "_tools").glob("*_core") if p.is_dir()) if (hdir / "_tools").is_dir() else []
    core_package = core_dirs[0].name if core_dirs else ""

    cli_candidates = sorted(p.relative_to(hdir).as_posix() for p in hdir.glob(".agents/skills/*/scripts/*_cli.py"))
    cli_rel = cli_candidates[0] if len(cli_candidates) == 1 else (cli_candidates[0] if cli_candidates else "")
    if core_package and len(cli_candidates) > 1:
        prefix = core_package.removesuffix("_core") + "_cli.py"
        preferred = [c for c in cli_candidates if c.endswith("/" + prefix)]
        if preferred:
            cli_rel = preferred[0]

    manifest_candidates = sorted(p.relative_to(hdir).as_posix() for p in hdir.glob("fixtures/*_manifest.json"))
    default_manifest = manifest_candidates[0] if manifest_candidates else None

    return {
        "cli": cli_rel,
        "core_package": core_package,
        "default_manifest": default_manifest,
        "consumes": ["json/any"],
        "produces": ["pipeline_report/1", "bundle/2", "kg_triples/1"],
        "domain_tags": sorted(_tokenize(hdir.name.removeprefix("harness-"))),
    }


def _load_contracts(contracts_path: Path | None = None) -> dict[str, Any]:
    path = contracts_path or _CONTRACTS_FILE
    if not path.is_file():
        return {}
    data = bounded_read_json(path, 1024 * 1024, operation="load_port_contracts")
    if not isinstance(data, dict):
        raise ComposeFailure("malformed", "port_contracts.json must be an object", operation="build_catalog", path=path)
    return data


def _resolve_contained_cli(harness_dir: Path, cli_rel: str, *, operation: str, label: str) -> Path:
    """Resolve a declared CLI path and refuse traversal/symlinks escaping ``harness_dir``."""
    raw = str(cli_rel or "").strip()
    if not raw or "\x00" in raw:
        raise ComposeFailure("access", f"Empty or invalid CLI entrypoint for {label}: {cli_rel!r}", operation=operation)
    rel_path = Path(raw)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ComposeFailure("access", f"CLI entrypoint escapes harness root for {label}: {cli_rel!r}", operation=operation)
    hdir_resolved = harness_dir.resolve()
    cli_path = (hdir_resolved / rel_path).resolve()
    if cli_path == hdir_resolved or not cli_path.is_relative_to(hdir_resolved):
        raise ComposeFailure("access", f"CLI entrypoint escapes harness root for {label}: {cli_rel!r}", operation=operation, path=cli_path)
    if not cli_path.is_file():
        raise ComposeFailure("access", f"Declared CLI entrypoint missing for {label}: {cli_rel}", operation=operation, path=cli_path)
    return cli_path


def _assert_contained_non_symlink_file(base_dir: Path, rel_path: str | Path, *, operation: str, label: str) -> Path:
    base_resolved = base_dir.resolve()
    cand = base_resolved / rel_path
    cur = cand
    while cur != base_resolved and cur.is_relative_to(base_resolved):
        if cur.is_symlink():
            raise ComposeFailure("access", f"Refusing symlinked file for {label}: {rel_path}", operation=operation, path=cur)
        cur = cur.parent
    resolved = cand.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise ComposeFailure("access", f"Path escapes harness root for {label}: {rel_path}", operation=operation, path=resolved)
    return resolved


def resolve_harness_cli(
    workspace_root: str | Path,
    harness_name: str,
    *,
    catalog: dict[str, Any] | None = None,
    contracts_path: Path | None = None,
) -> Path:
    """Resolve the authoritative CLI entrypoint for one spawned harness without scanning the whole fleet."""
    root = Path(workspace_root).resolve()
    clean = harness_name.strip()
    if (
        not clean
        or not clean.startswith("harness-")
        or clean in {".", ".."}
        or "/" in clean
        or "\\" in clean
        or ".." in clean
        or "\x00" in clean
        or Path(clean).is_absolute()
    ):
        raise ComposeFailure("selection", f"Invalid harness name {harness_name!r}", operation="resolve_harness_cli")

    raw_hdir = root / clean
    if raw_hdir.is_symlink():
        raise ComposeFailure("access", f"Harness directory must not be a symlink: {clean!r}", operation="resolve_harness_cli", path=raw_hdir)
    hdir = raw_hdir.resolve()
    if hdir.parent != root:
        raise ComposeFailure("access", f"Harness directory escapes workspace root {root}: {clean!r}", operation="resolve_harness_cli", path=hdir)

    if catalog is not None:
        entry = next((h for h in (catalog.get("harnesses") or []) if h.get("harness") == clean), None)
        if entry is None:
            raise ComposeFailure("selection", f"Unknown harness {clean!r}", operation="resolve_harness_cli")
        cli_rel = str(entry.get("cli") or "")
        return _resolve_contained_cli(hdir, cli_rel, operation="resolve_harness_cli", label=clean)

    if not hdir.is_dir():
        raise ComposeFailure("access", f"{clean} directory missing under {root}", operation="resolve_harness_cli", path=hdir)

    inferred = _infer_harness_defaults(hdir)
    contracts = _load_contracts(contracts_path)
    override = contracts.get(clean)
    if override is not None and not isinstance(override, dict):
        raise ComposeFailure("malformed", f"Port contract override for {clean} must be an object", operation="resolve_harness_cli")
    spec = {**inferred, **(override or {})}
    cli_rel = str(spec.get("cli") or "")
    if not cli_rel:
        raise ComposeFailure("unsupported", f"Could not resolve CLI entrypoint for {clean}", operation="resolve_harness_cli")
    return _resolve_contained_cli(hdir, cli_rel, operation="resolve_harness_cli", label=clean)


def build_catalog(workspace_root: str | Path, *, contracts_path: Path | None = None) -> dict[str, Any]:
    """Discover spawned harnesses via conventions, merge optional port overrides, and compute edges."""
    root = Path(workspace_root).resolve()
    contracts = _load_contracts(contracts_path)

    harness_dirs = discover_harness_dirs(root, require_non_empty=True, operation="build_catalog")

    entries: list[dict[str, Any]] = []
    for hdir in harness_dirs:
        inferred = _infer_harness_defaults(hdir)
        override = contracts.get(hdir.name)
        if override is not None and not isinstance(override, dict):
            raise ComposeFailure("malformed", f"Port contract override for {hdir.name} must be an object", operation="build_catalog")
        spec = {**inferred, **(override or {})}

        core_pkg = str(spec.get("core_package") or "")
        cli_rel = str(spec.get("cli") or "")
        if not core_pkg or not cli_rel:
            raise ComposeFailure("unsupported", f"Could not resolve core package or CLI for {hdir.name}", operation="build_catalog")

        _resolve_contained_cli(hdir, cli_rel, operation="build_catalog", label=hdir.name)

        default_manifest = spec.get("default_manifest")
        if default_manifest:
            dm_path = _assert_contained_non_symlink_file(hdir, str(default_manifest), operation="build_catalog", label=f"{hdir.name}:{default_manifest}")
            if not dm_path.is_file():
                raise ComposeFailure("access", f"Declared fixture manifest missing for {hdir.name}: {default_manifest}", operation="build_catalog")

        dock_path = _assert_contained_non_symlink_file(hdir, "dock.yaml", operation="build_catalog", label=f"{hdir.name}:dock.yaml")
        readme_path = _assert_contained_non_symlink_file(hdir, "README.md", operation="build_catalog", label=f"{hdir.name}:README.md")
        mk_candidate = hdir / "microkernel.json"
        if mk_candidate.exists() or mk_candidate.is_symlink():
            _assert_contained_non_symlink_file(hdir, "microkernel.json", operation="build_catalog", label=f"{hdir.name}:microkernel.json")

        dock_meta = parse_dock_yaml_basic(bounded_read_text(dock_path, 512 * 1024, operation="read_dock"))
        readme_mission, out_of_scope = parse_readme_sections(bounded_read_text(readme_path, 512 * 1024, operation="read_readme"))

        entries.append({
            "harness": hdir.name,
            "core_package": core_pkg,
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
    return tokenize_term_set(text, stopwords=_STOPWORDS)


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
