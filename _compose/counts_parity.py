"""Single canonical derived-count source of truth across registries, docs, cards, and landscape.

Pure stdlib. Zero hand-maintained duplicate counters:
- Every count is derived directly from actual entries on disk (``recipes/*.json``,
  ``connections.json["connections"]``, ``catalog.json``, ``cards/landscape_graph.json``,
  ``cards/benchmarks/landscape_scenarios.json``).
- Verifies header parity (``connection_count``, ``root_count``, ``harness_count``,
  ``capability_count``, ``declared_capability_count``, ``unique_declared_capability_count``,
  ``ontology_capability_count``, ``snap_edge_count``, ``delegation_count``, ``triple_count``),
  cross-document parity (``recipes/*.json`` vs ``landscape_graph.json["recipes"]``,
  ``catalog.json`` vs ``landscape_graph.json``), SHA-256 digests (``catalog_sha256``,
  ``landscape_sha256``), and doc/card prose counts.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]

RECIPE_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+multi-harness\s+recipes\b", re.IGNORECASE),
    re.compile(r"\bacross\s+all\s+`(\d+)`\s+recipes\b", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+multi-harness\s+recipes\b", re.IGNORECASE),
)
CONNECTION_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+`connections\.json`\s+bindings\b", re.IGNORECASE),
    re.compile(r"`connections\.json`\s+holds\s+`(\d+)`\s+entries\b", re.IGNORECASE),
)
EDGE_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+typed\s+snap\s+edges\s+in\s+`catalog\.json`", re.IGNORECASE),
)
HARNESS_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\ball\s+(\d+)\s+`harness-\*`\s+workspaces\b", re.IGNORECASE),
    re.compile(r"\beach\s+of\s+the\s+`(\d+)`\s+harnesses\b", re.IGNORECASE),
)
SCENARIO_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(\d+)-scenario\b", re.IGNORECASE),
)
AGENTS_BREAKDOWN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"`root_count:\s*(\d+)`"), "connections_roots"),
    (re.compile(r"`(\d+)`\s+hash-verified\s+local\s+bindings"), "connections_hash_verified"),
    (re.compile(r"`(\d+)`\s+existence-only"), "connections_existence_only"),
    (re.compile(r"`(\d+)`\s+external\s+in-place\s+gateways"), "connections_external"),
)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".counts_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, str(path))
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _strict_int_equal(declared: Any, actual: int) -> bool:
    return type(declared) is int and declared == actual


def verify_connections_header_parity(doc: Mapping[str, Any], *, label: str = "connections.json") -> list[str]:
    """Check ``connection_count`` and ``root_count`` headers against actual list lengths."""
    stale: list[str] = []
    conns = doc.get("connections")
    if not isinstance(conns, list):
        return [f"{label}: connections must be a list"]
    if "connection_count" in doc and not _strict_int_equal(doc["connection_count"], len(conns)):
        stale.append(
            f"{label}: connection_count={doc['connection_count']!r} != len(connections)={len(conns)}"
        )
    roots = doc.get("roots")
    if roots is not None:
        if not isinstance(roots, list):
            stale.append(f"{label}: roots must be a list")
        elif "root_count" in doc and not _strict_int_equal(doc["root_count"], len(roots)):
            stale.append(
                f"{label}: root_count={doc['root_count']!r} != len(roots)={len(roots)}"
            )
    elif "root_count" in doc and not _strict_int_equal(doc["root_count"], 0):
        stale.append(f"{label}: root_count={doc['root_count']!r} != 0 (roots absent)")
    return stale


def verify_catalog_header_parity(doc: Mapping[str, Any], *, label: str = "catalog.json") -> list[str]:
    """Check ``catalog.json`` header counts and ``catalog_sha256``."""
    stale: list[str] = []
    harnesses = doc.get("harnesses")
    conns = doc.get("connections")
    if not isinstance(harnesses, list) or not isinstance(conns, list):
        return [f"{label}: harnesses and connections must be lists"]
    if not _strict_int_equal(doc.get("harness_count"), len(harnesses)):
        stale.append(f"{label}: harness_count={doc.get('harness_count')!r} != len(harnesses)={len(harnesses)}")
    if not _strict_int_equal(doc.get("connection_count"), len(conns)):
        stale.append(f"{label}: connection_count={doc.get('connection_count')!r} != len(connections)={len(conns)}")
    declared_sha = doc.get("catalog_sha256")
    if isinstance(declared_sha, str):
        body = {k: v for k, v in doc.items() if k != "catalog_sha256"}
        expected_sha = _sha256_hex(_canonical_json(body))
        if declared_sha != expected_sha:
            stale.append(f"{label}: catalog_sha256={declared_sha} != derived={expected_sha}")
    else:
        stale.append(f"{label}: missing or non-string catalog_sha256")
    return stale


def verify_landscape_header_and_hash_parity(
    doc: Mapping[str, Any],
    *,
    label: str = "cards/landscape_graph.json",
    expected_recipe_count: int | None = None,
    expected_catalog_edge_count: int | None = None,
    expected_harness_count: int | None = None,
) -> list[str]:
    """Check all declared count fields, cross-file counts, and ``landscape_sha256``."""
    stale: list[str] = []
    harnesses = doc.get("harnesses")
    caps = doc.get("capabilities")
    snap_edges = doc.get("snap_edges")
    delegations = doc.get("delegations")
    triples = doc.get("triples")
    recipes = doc.get("recipes")

    if not isinstance(harnesses, Mapping):
        return [f"{label}: harnesses must be a mapping"]
    if not isinstance(caps, Mapping):
        return [f"{label}: capabilities must be a mapping"]
    for name, val in (
        ("snap_edges", snap_edges),
        ("delegations", delegations),
        ("triples", triples),
        ("recipes", recipes),
    ):
        if not isinstance(val, list):
            stale.append(f"{label}: {name} must be a list")
    if stale:
        return stale

    declared_caps_total = sum(
        len(h.get("capabilities") or []) for h in harnesses.values() if isinstance(h, Mapping)
    )
    declared_caps_unique = len(
        {
            c
            for h in harnesses.values()
            if isinstance(h, Mapping)
            for c in (h.get("capabilities") or [])
        }
    )

    checks = (
        ("harness_count", len(harnesses)),
        ("capability_count", len(caps)),
        ("declared_capability_count", declared_caps_total),
        ("unique_declared_capability_count", declared_caps_unique),
        ("ontology_capability_count", len(caps)),
        ("snap_edge_count", len(snap_edges)),
        ("delegation_count", len(delegations)),
        ("triple_count", len(triples)),
    )
    for field, actual in checks:
        if not _strict_int_equal(doc.get(field), actual):
            stale.append(f"{label}: {field}={doc.get(field)!r} != derived={actual}")

    if expected_recipe_count is not None and len(recipes) != expected_recipe_count:
        stale.append(f"{label}: len(recipes)={len(recipes)} != recipes/*.json count={expected_recipe_count}")
    if expected_catalog_edge_count is not None and len(snap_edges) != expected_catalog_edge_count:
        stale.append(
            f"{label}: len(snap_edges)={len(snap_edges)} != catalog.json connections={expected_catalog_edge_count}"
        )
    if expected_harness_count is not None and len(harnesses) != expected_harness_count:
        stale.append(
            f"{label}: len(harnesses)={len(harnesses)} != catalog.json harnesses={expected_harness_count}"
        )

    declared_sha = doc.get("landscape_sha256")
    if isinstance(declared_sha, str):
        body = {k: v for k, v in doc.items() if k != "landscape_sha256"}
        expected_sha = _sha256_hex(_canonical_json(body))
        if declared_sha != expected_sha:
            stale.append(f"{label}: landscape_sha256={declared_sha} != derived={expected_sha}")
    else:
        stale.append(f"{label}: missing or non-string landscape_sha256")
    return stale


def derive_fleet_counts(repo_root: Path | None = None) -> dict[str, int]:
    """Derive every canonical fleet count from actual entries on disk."""
    root = (repo_root or _DEFAULT_REPO_ROOT).resolve()
    recipes = sorted((root / "recipes").glob("*.json"))
    conns_doc = json.loads((root / "connections.json").read_text(encoding="utf-8"))
    conns_list = conns_doc["connections"]
    roots_list = conns_doc.get("roots") or []
    cat_doc = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    lg_doc = json.loads((root / "cards" / "landscape_graph.json").read_text(encoding="utf-8"))
    scenarios_doc = json.loads(
        (root / "cards" / "benchmarks" / "landscape_scenarios.json").read_text(encoding="utf-8")
    )
    return {
        "recipes": len(recipes),
        "connections": len(conns_list),
        "connections_header": int(conns_doc["connection_count"]),
        "connections_roots": len(roots_list),
        "connections_roots_header": int(conns_doc.get("root_count", len(roots_list))),
        "connections_hash_verified": sum(
            1 for x in conns_list if x.get("expected_sha256") and x.get("vendored", True)
        ),
        "connections_existence_only": sum(
            1 for x in conns_list if x.get("expected_sha256") is None and x.get("vendored", True)
        ),
        "connections_external": sum(1 for x in conns_list if not x.get("vendored", True)),
        "catalog_edges": len(cat_doc["connections"]),
        "harnesses": len(cat_doc["harnesses"]),
        "landscape_recipes": len(lg_doc.get("recipes") or []),
        "landscape_snap_edges": len(lg_doc.get("snap_edges") or []),
        "landscape_triples": len(lg_doc.get("triples") or []),
        "scenarios": len(scenarios_doc.get("scenarios") or []),
    }


def scan_text_for_stale_counts(label: str, text: str, derived: Mapping[str, int]) -> list[str]:
    """Scan any Markdown/JSON text surface for stale count references."""
    stale: list[str] = []
    checks = (
        ("recipes", RECIPE_COUNT_PATTERNS),
        ("connections", CONNECTION_COUNT_PATTERNS),
        ("catalog_edges", EDGE_COUNT_PATTERNS),
        ("harnesses", HARNESS_COUNT_PATTERNS),
        ("scenarios", SCENARIO_COUNT_PATTERNS),
    )
    for line_no, line in enumerate(text.splitlines(), start=1):
        for key, patterns in checks:
            expected = derived[key]
            for rx in patterns:
                for m in rx.finditer(line):
                    found = int(m.group(1))
                    if found != expected:
                        stale.append(
                            f"{label}:{line_no}: {key} found={found} expected={expected} snippet={m.group(0)!r}"
                        )
    return stale


def scan_agents_breakdown_counts(text: str, derived: Mapping[str, int], *, label: str = "AGENTS.md") -> list[str]:
    stale: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rx, key in AGENTS_BREAKDOWN_PATTERNS:
            for m in rx.finditer(line):
                found = int(m.group(1))
                expected = derived[key]
                if found != expected:
                    stale.append(
                        f"{label}:{line_no}: {key} found={found} expected={expected} snippet={m.group(0)!r}"
                    )
    return stale


def iter_count_surfaces(repo_root: Path | None = None) -> list[Path]:
    root = (repo_root or _DEFAULT_REPO_ROOT).resolve()
    paths: list[Path] = [
        root / "AGENTS.md",
        root / "_compose" / "ARCHITECTURE.md",
        root / "_compose" / "CLI_REFERENCE.md",
        root / "cards" / "landscape_graph.json",
    ]
    paths.extend(sorted((root / "cards").glob("*.md")))
    paths.extend(sorted(root.glob("harness-*/CARD.md")))
    return [p for p in paths if p.exists()]


def check_all_count_surfaces(repo_root: Path | None = None) -> list[str]:
    """Return every stale/mismatched count or digest across the entire workspace."""
    root = (repo_root or _DEFAULT_REPO_ROOT).resolve()
    issues: list[str] = []

    conns_doc = json.loads((root / "connections.json").read_text(encoding="utf-8"))
    cat_doc = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    lg_doc = json.loads((root / "cards" / "landscape_graph.json").read_text(encoding="utf-8"))
    derived = derive_fleet_counts(root)

    issues.extend(verify_connections_header_parity(conns_doc, label="connections.json"))
    issues.extend(verify_catalog_header_parity(cat_doc, label="catalog.json"))
    issues.extend(
        verify_landscape_header_and_hash_parity(
            lg_doc,
            label="cards/landscape_graph.json",
            expected_recipe_count=derived["recipes"],
            expected_catalog_edge_count=derived["catalog_edges"],
            expected_harness_count=derived["harnesses"],
        )
    )

    for path in iter_count_surfaces(root):
        rel = path.relative_to(root).as_posix()
        txt = path.read_text(encoding="utf-8", errors="replace")
        issues.extend(scan_text_for_stale_counts(rel, txt, derived))

    agents_path = root / "AGENTS.md"
    if agents_path.exists():
        issues.extend(scan_agents_breakdown_counts(agents_path.read_text(encoding="utf-8"), derived))

    # Cross-check recipe names in landscape_graph.json match recipes/*.json on disk.
    disk_recipe_ids = sorted(p.stem for p in (root / "recipes").glob("*.json"))
    lg_recipe_ids = sorted(str(r.get("recipe_id") or "") for r in (lg_doc.get("recipes") or []) if isinstance(r, Mapping))
    if disk_recipe_ids != lg_recipe_ids:
        missing = sorted(set(disk_recipe_ids) - set(lg_recipe_ids))
        extra = sorted(set(lg_recipe_ids) - set(disk_recipe_ids))
        issues.append(f"cards/landscape_graph.json: recipe_id mismatch missing={missing} extra={extra}")

    # Cross-check live-compiled landscape_sha256 against disk so stale hand-edited graphs fail at build/parity time.
    from .landscape_kg import compile_landscape_graph

    live_lg = compile_landscape_graph(root)
    disk_sha = lg_doc.get("landscape_sha256")
    live_sha = live_lg.get("landscape_sha256")
    if disk_sha != live_sha:
        issues.append(
            f"cards/landscape_graph.json: stale landscape_sha256={disk_sha!r} != live-compiled={live_sha!r}"
        )

    return issues


def reconcile_connections_json(repo_root: Path | None = None) -> dict[str, int]:
    """Rewrite ``connections.json`` header counts strictly from its actual entries."""
    root = (repo_root or _DEFAULT_REPO_ROOT).resolve()
    path = root / "connections.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    conns = doc.get("connections")
    roots = doc.get("roots") or []
    if not isinstance(conns, list) or not isinstance(roots, list):
        raise ValueError("connections.json connections and roots must be lists")
    reconciled = {
        **doc,
        "root_count": len(roots),
        "connection_count": len(conns),
    }
    _atomic_write_json(path, reconciled)
    return {"root_count": len(roots), "connection_count": len(conns)}
