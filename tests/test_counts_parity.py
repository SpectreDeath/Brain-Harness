"""Single canonical derived-count parity check across docs, cards, and landscape.

Adding or removing a recipe, connection, or catalog edge must fail ONLY this
test naming every stale ``path:line`` surface — never cascading across 45+
per-feature integration tests.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

_REPO_ROOT = Path(__file__).resolve().parents[1]

_RECIPE_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+multi-harness\s+recipes\b", re.IGNORECASE),
    re.compile(r"\bacross\s+all\s+`(\d+)`\s+recipes\b", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+multi-harness\s+recipes\b", re.IGNORECASE),
)
_CONNECTION_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+`connections\.json`\s+bindings\b", re.IGNORECASE),
    re.compile(r"`connections\.json`\s+holds\s+`(\d+)`\s+entries\b", re.IGNORECASE),
)
_EDGE_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"`(\d+)`\s+typed\s+snap\s+edges\s+in\s+`catalog\.json`", re.IGNORECASE),
)
_HARNESS_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\ball\s+(\d+)\s+`harness-\*`\s+workspaces\b", re.IGNORECASE),
    re.compile(r"\beach\s+of\s+the\s+`(\d+)`\s+harnesses\b", re.IGNORECASE),
)
_SCENARIO_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(\d+)-scenario\b", re.IGNORECASE),
)


def _derive_counts() -> dict[str, int]:
    recipes = sorted((_REPO_ROOT / "recipes").glob("*.json"))
    conns_doc = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    conns_list = conns_doc["connections"]
    cat_doc = json.loads((_REPO_ROOT / "catalog.json").read_text(encoding="utf-8"))
    scenarios_doc = json.loads(
        (_REPO_ROOT / "cards" / "benchmarks" / "landscape_scenarios.json").read_text(encoding="utf-8")
    )
    return {
        "recipes": len(recipes),
        "connections": len(conns_list),
        "connections_header": int(conns_doc["connection_count"]),
        "connections_hash_verified": sum(1 for x in conns_list if x.get("expected_sha256") and x.get("vendored", True)),
        "connections_existence_only": sum(1 for x in conns_list if x.get("expected_sha256") is None and x.get("vendored", True)),
        "connections_external": sum(1 for x in conns_list if not x.get("vendored", True)),
        "catalog_edges": len(cat_doc["connections"]),
        "harnesses": len(cat_doc["harnesses"]),
        "scenarios": len(scenarios_doc.get("scenarios") or []),
    }


def _scan_text_for_stale_counts(label: str, text: str, derived: dict[str, int]) -> list[str]:
    stale: list[str] = []
    checks = (
        ("recipes", _RECIPE_COUNT_PATTERNS),
        ("connections", _CONNECTION_COUNT_PATTERNS),
        ("catalog_edges", _EDGE_COUNT_PATTERNS),
        ("harnesses", _HARNESS_COUNT_PATTERNS),
        ("scenarios", _SCENARIO_COUNT_PATTERNS),
    )
    for line_no, line in enumerate(text.splitlines(), start=1):
        for key, patterns in checks:
            for rx in patterns:
                for m in rx.finditer(line):
                    found = int(m.group(1))
                    expected = derived[key]
                    if found != expected:
                        stale.append(f"{label}:{line_no}: {key} found={found} expected={expected} snippet={m.group(0)!r}")
    return stale


def _iter_count_surfaces() -> list[Path]:
    paths: list[Path] = [
        _REPO_ROOT / "AGENTS.md",
        _REPO_ROOT / "_compose" / "ARCHITECTURE.md",
        _REPO_ROOT / "_compose" / "CLI_REFERENCE.md",
        _REPO_ROOT / "cards" / "landscape_graph.json",
    ]
    paths.extend(sorted((_REPO_ROOT / "cards").glob("*.md")))
    paths.extend(sorted(_REPO_ROOT.glob("harness-*/CARD.md")))
    return [p for p in paths if p.exists()]


def test_all_doc_count_surfaces_match_derived() -> None:
    derived = _derive_counts()
    assert derived["connections_header"] == derived["connections"], (
        f"connections.json: connection_count={derived['connections_header']} != len(connections)={derived['connections']}"
    )
    stale: list[str] = []
    for path in _iter_count_surfaces():
        rel = path.relative_to(_REPO_ROOT).as_posix()
        txt = path.read_text(encoding="utf-8", errors="replace")
        stale.extend(_scan_text_for_stale_counts(rel, txt, derived))

    # Also verify AGENTS.md connection-breakdown sub-counts when present.
    agents_txt = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for pattern, key in (
        (re.compile(r"`(\d+)`\s+hash-verified\s+local\s+bindings"), "connections_hash_verified"),
        (re.compile(r"`(\d+)`\s+existence-only"), "connections_existence_only"),
        (re.compile(r"`(\d+)`\s+external\s+in-place\s+gateways"), "connections_external"),
    ):
        for m in pattern.finditer(agents_txt):
            found = int(m.group(1))
            if found != derived[key]:
                stale.append(f"AGENTS.md: {key} found={found} expected={derived[key]} snippet={m.group(0)!r}")

    assert not stale, "Stale hard-coded count surface(s) detected:\n" + "\n".join(stale)


def test_stale_count_scanner_catches_synthetic_second_count() -> None:
    derived = _derive_counts()
    wrong = derived["recipes"] - 1
    sample = (
        f"Line 1 has `{derived['recipes']}` multi-harness recipes.\n"
        f"Line 2 has stale text across all `{wrong}` recipes.\n"
    )
    stale = _scan_text_for_stale_counts("synthetic/ARCHITECTURE.md", sample, derived)
    assert len(stale) == 1
    assert "synthetic/ARCHITECTURE.md:2:" in stale[0]
    assert f"found={wrong}" in stale[0]
    assert f"expected={derived['recipes']}" in stale[0]
