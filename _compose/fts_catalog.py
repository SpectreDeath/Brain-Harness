"""Pure-stdlib SQLite FTS5 catalog compiler, parity verifier & context-lean query API for ``_compose``.

Modeled on Markdown-as-truth -> compiled read-only SQLite FTS5 index with strict parity tests:
- Canonical sources: ``cards/<harness>.md``, ``<harness>/microkernel.json``, and ``build_catalog``.
- Compiled output: untracked ``.compose_state/catalog.sqlite`` (atomically built via ``.tmp`` rename).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any

from .io_guard import Budgets, ComposeFailure, bounded_read_text, sha256_hex
from .landscape_kg import WorkspaceSnapshot, load_workspace_snapshot

FTS_CATALOG_SCHEMA = "compose_core.fts_catalog/1"
DEFAULT_FTS_RELPATH = Path(".compose_state") / "catalog.sqlite"
_WORD_RX = re.compile(r"[A-Za-z0-9_/-]+")


def _resolve_db_path(workspace_root: Path, db_path: str | Path | None) -> Path:
    if db_path is not None:
        return Path(db_path).resolve()
    return (Path(workspace_root).resolve() / DEFAULT_FTS_RELPATH).resolve()


def _collect_canonical_records(
    workspace_root: str | Path,
    *,
    snapshot: WorkspaceSnapshot | None = None,
    budgets: Budgets | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    b = budgets or Budgets()
    snap = snapshot or load_workspace_snapshot(workspace_root, include_memory=False, budgets=b)
    root = snap.root
    graph = snap.graph
    microkernels = snap.microkernels
    catalog = snap.catalog
    cat_by_name = {h["harness"]: h for h in catalog["harnesses"]}
    cards_dir = root / "cards"

    records: list[dict[str, Any]] = []
    for hname in sorted(microkernels):
        mk = microkernels[hname]
        hmeta = graph["harnesses"][hname]
        c_entry = cat_by_name[hname]
        card_path = cards_dir / f"{hname}.md"
        if not card_path.is_file():
            raise ComposeFailure("integrity", f"Missing mirrored card: {card_path}", operation="build_fts_catalog", path=card_path)
        card_md = bounded_read_text(card_path, b.max_bytes, operation="build_fts_catalog")
        card_sha = sha256_hex(card_md)

        metadata = {
            "harness": hname,
            "domain": mk["charter"]["domain"],
            "icm_form": mk["charter"]["icm_form"],
            "purpose": mk["charter"]["purpose"],
            "epistemic_stance": mk["charter"]["epistemic_stance"],
            "capabilities": list(mk["capabilities"]),
            "requires_ports": list(mk["snap_protocol"]["requires"]),
            "provides_ports": list(mk["snap_protocol"]["provides"]),
            "cli": c_entry["cli"],
            "cli_commands": list(hmeta["cli_commands"]),
            "domain_tags": list(hmeta["domain_tags"]),
        }
        records.append({
            "harness": hname,
            "domain": metadata["domain"],
            "icm_form": metadata["icm_form"],
            "purpose": metadata["purpose"],
            "epistemic_stance": metadata["epistemic_stance"],
            "card_sha256": card_sha,
            "metadata": metadata,
            "card_markdown": card_md,
        })

    counts = {
        "harness_count": len(records),
        "declared_capability_count": int(graph["declared_capability_count"]),
        "unique_declared_capability_count": int(graph["unique_declared_capability_count"]),
        "ontology_capability_count": int(graph["ontology_capability_count"]),
    }
    return records, counts


def build_fts_catalog(
    workspace_root: str | Path,
    *,
    db_path: str | Path | None = None,
    snapshot: WorkspaceSnapshot | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Compile canonical cards and microkernels into a read-only-ready SQLite FTS5 catalog."""
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    target = _resolve_db_path(root, db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    records, counts = _collect_canonical_records(root, snapshot=snapshot, budgets=budgets)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)

        with contextlib.closing(sqlite3.connect(str(tmp_path))) as conn:
            conn.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE harnesses (
                    harness TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    icm_form TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    epistemic_stance TEXT NOT NULL,
                    card_sha256 TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    card_markdown TEXT NOT NULL
                );
                CREATE INDEX harnesses_domain ON harnesses(domain);
                CREATE TABLE harness_facets (
                    harness TEXT NOT NULL REFERENCES harnesses(harness),
                    kind TEXT NOT NULL CHECK (kind IN ('capability', 'requires_port', 'provides_port', 'cli_command', 'domain_tag')),
                    value TEXT NOT NULL COLLATE NOCASE,
                    PRIMARY KEY (harness, kind, value)
                );
                CREATE INDEX harness_facets_lookup ON harness_facets(kind, value);
                CREATE VIRTUAL TABLE harness_fts USING fts5(
                    harness UNINDEXED,
                    domain,
                    purpose,
                    facets,
                    body,
                    tokenize = 'porter unicode61 remove_diacritics 2'
                );
                """
            )
            with conn:
                for k, v in counts.items():
                    conn.execute("INSERT INTO meta VALUES (?, ?)", (k, str(v)))
                conn.execute("INSERT INTO meta VALUES (?, ?)", ("schema", FTS_CATALOG_SCHEMA))

                for rec in records:
                    meta = rec["metadata"]
                    conn.execute(
                        "INSERT INTO harnesses VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            rec["harness"],
                            rec["domain"],
                            rec["icm_form"],
                            rec["purpose"],
                            rec["epistemic_stance"],
                            rec["card_sha256"],
                            json.dumps(meta, sort_keys=True, ensure_ascii=False),
                            rec["card_markdown"],
                        ),
                    )
                    facet_rows: list[tuple[str, str, str]] = []
                    for cap in meta["capabilities"]:
                        facet_rows.append((rec["harness"], "capability", cap))
                    for rp in meta["requires_ports"]:
                        facet_rows.append((rec["harness"], "requires_port", rp))
                    for pp in meta["provides_ports"]:
                        facet_rows.append((rec["harness"], "provides_port", pp))
                    for cmd in meta["cli_commands"]:
                        facet_rows.append((rec["harness"], "cli_command", cmd))
                    for tag in meta["domain_tags"]:
                        facet_rows.append((rec["harness"], "domain_tag", tag))
                    conn.executemany("INSERT OR IGNORE INTO harness_facets VALUES (?, ?, ?)", facet_rows)

                    facets_text = " ".join(v for _, _, v in facet_rows)
                    conn.execute(
                        "INSERT INTO harness_fts VALUES (?, ?, ?, ?, ?)",
                        (rec["harness"], rec["domain"], rec["purpose"], facets_text, rec["card_markdown"]),
                    )

        tmp_path.replace(target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return {
        "schema": FTS_CATALOG_SCHEMA,
        "db_path": str(target),
        **counts,
        "cards": {rec["harness"]: rec["card_sha256"] for rec in records},
    }


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise ComposeFailure("selection", f"FTS catalog SQLite file not found: {db_path}", operation="open_fts_catalog", path=db_path)
    return sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)


def verify_fts_catalog_parity(
    workspace_root: str | Path,
    *,
    db_path: str | Path | None = None,
    snapshot: WorkspaceSnapshot | None = None,
) -> dict[str, Any]:
    """Assert the compiled SQLite FTS5 catalog exactly matches live cards/*.md and microkernels."""
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    target = _resolve_db_path(root, db_path)
    records, counts = _collect_canonical_records(root, snapshot=snapshot)
    expected_by_name = {r["harness"]: r for r in records}

    mismatches: list[str] = []
    with contextlib.closing(_open_readonly(target)) as conn:
        rows = conn.execute("SELECT harness, card_sha256, metadata, card_markdown FROM harnesses").fetchall()
        seen: set[str] = set()
        for hname, db_sha, db_meta_raw, db_md in rows:
            seen.add(hname)
            exp = expected_by_name.get(hname)
            if exp is None:
                mismatches.append(f"extra_harness_in_db:{hname}")
                continue
            if db_sha != exp["card_sha256"] or db_md != exp["card_markdown"]:
                mismatches.append(f"card_drift:{hname}")
            if json.loads(db_meta_raw) != exp["metadata"]:
                mismatches.append(f"metadata_drift:{hname}")
        for missing in sorted(set(expected_by_name) - seen):
            mismatches.append(f"missing_harness_in_db:{missing}")

    if mismatches:
        raise ComposeFailure(
            "integrity",
            f"FTS catalog out of parity with canonical Markdown/microkernels: {mismatches[:6]}",
            operation="verify_fts_catalog_parity",
            path=target,
        )
    return {
        "schema": "compose_core.fts_parity/1",
        "verified": True,
        "db_path": str(target),
        **counts,
        "mismatches": [],
    }


def get_fts_meta(
    db_path: str | Path,
    *,
    include_cards: bool = False,
) -> dict[str, Any]:
    """Return context-lean facet metadata (domains, ports, capabilities) without dumping full cards by default."""
    target = Path(db_path).resolve()
    with contextlib.closing(_open_readonly(target)) as conn:
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        domains = [r[0] for r in conn.execute("SELECT DISTINCT domain FROM harnesses ORDER BY domain").fetchall()]
        ports = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT value FROM harness_facets WHERE kind IN ('requires_port', 'provides_port') ORDER BY value"
            ).fetchall()
        ]
        capabilities = [
            r[0]
            for r in conn.execute("SELECT DISTINCT value FROM harness_facets WHERE kind = 'capability' ORDER BY value").fetchall()
        ]
        payload: dict[str, Any] = {
            "schema": "compose_core.fts_meta/1",
            "harness_count": int(meta_rows.get("harness_count", 0)),
            "declared_capability_count": int(meta_rows.get("declared_capability_count", 0)),
            "unique_declared_capability_count": int(meta_rows.get("unique_declared_capability_count", 0)),
            "ontology_capability_count": int(meta_rows.get("ontology_capability_count", 0)),
            "domains": domains,
            "ports": ports,
            "capabilities": capabilities,
        }
        if include_cards:
            payload["harnesses"] = [
                {"harness": r[0], "domain": r[1], "card_sha256": r[2], "metadata": json.loads(r[3])}
                for r in conn.execute("SELECT harness, domain, card_sha256, metadata FROM harnesses ORDER BY harness").fetchall()
            ]
        return payload


def _build_fts_expr(query: str, mode: str) -> str:
    tokens = [tok.replace('"', "") for tok in _WORD_RX.findall(query) if tok.strip()]
    if not tokens:
        return ""
    if mode == "literal":
        escaped = query.replace('"', '""')
        return f'"{escaped}"'
    joiner = " AND " if mode == "all" else " OR "
    return joiner.join(f'"{tok}"' for tok in tokens)


def query_fts_catalog(
    db_path: str | Path,
    query: str = "",
    *,
    domain: str | None = None,
    port: str | None = None,
    capability: str | None = None,
    match: str = "auto",
    limit: int = 20,
) -> dict[str, Any]:
    """Query the SQLite FTS5 catalog with explicit match modes (auto|all|any|literal) and facet filters."""
    if match not in ("auto", "all", "any", "literal"):
        raise ComposeFailure("selection", f"Invalid match mode {match!r}; expected auto|all|any|literal", operation="query_fts_catalog")
    lim = max(1, min(100, int(limit)))
    target = Path(db_path).resolve()

    def _run_search(active_mode: str) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        join_fts = False

        if query.strip():
            if active_mode == "literal":
                where.append("(LOWER(h.purpose) LIKE ? OR LOWER(h.card_markdown) LIKE ?)")
                like_q = f"%{query.strip().lower()}%"
                params.extend([like_q, like_q])
            else:
                fts_expr = _build_fts_expr(query, active_mode)
                if fts_expr:
                    join_fts = True
                    where.append("harness_fts MATCH ?")
                    params.append(fts_expr)

        if domain:
            where.append("LOWER(h.domain) = LOWER(?)")
            params.append(domain.strip())
        if port:
            where.append(
                "EXISTS (SELECT 1 FROM harness_facets f WHERE f.harness = h.harness AND f.kind IN ('requires_port', 'provides_port') AND LOWER(f.value) = LOWER(?))"
            )
            params.append(port.strip())
        if capability:
            where.append(
                "EXISTS (SELECT 1 FROM harness_facets f WHERE f.harness = h.harness AND f.kind = 'capability' AND LOWER(f.value) = LOWER(?))"
            )
            params.append(capability.strip())

        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        if join_fts:
            sql = (
                "SELECT h.harness, h.domain, h.purpose, h.card_sha256, h.metadata, "
                "bm25(harness_fts, 0.0, 2.0, 4.0, 3.0, 1.0) AS rank "
                f"FROM harness_fts JOIN harnesses h ON h.harness = harness_fts.harness {where_sql} "
                "ORDER BY rank ASC, h.harness ASC LIMIT ?"
            )
        else:
            sql = (
                "SELECT h.harness, h.domain, h.purpose, h.card_sha256, h.metadata, 0.0 AS rank "
                f"FROM harnesses h {where_sql} ORDER BY h.harness ASC LIMIT ?"
            )
        params.append(lim)

        with contextlib.closing(_open_readonly(target)) as conn:
            rows = conn.execute(sql, params).fetchall()
        out_items: list[dict[str, Any]] = []
        for r in rows:
            meta = json.loads(r[4])
            out_items.append({
                "harness": r[0],
                "domain": r[1],
                "purpose": r[2],
                "card_sha256": r[3],
                "rank": round(float(r[5]), 6),
                "capabilities": meta["capabilities"],
                "provides_ports": meta["provides_ports"],
                "requires_ports": meta["requires_ports"],
            })
        return out_items

    if match == "auto" and query.strip():
        items = _run_search("all")
        mode_used = "all"
        if not items:
            items = _run_search("any")
            mode_used = "any"
    else:
        mode_used = match if query.strip() else "filter_only"
        items = _run_search(match)

    return {
        "schema": "compose_core.fts_search/1",
        "query": query,
        "match_requested": match,
        "match_mode_used": mode_used,
        "total": len(items),
        "items": items,
    }
