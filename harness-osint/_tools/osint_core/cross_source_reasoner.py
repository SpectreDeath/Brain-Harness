"""Layer 4: Read-only cross-source analytical reasoning, pivot synthesis & timeline builder (stdlib only)."""

from __future__ import annotations

from collections import defaultdict
import html
from pathlib import Path
import re
from typing import Any, Sequence

from .case_manager import load_verified_case
from .entity_pivots import extract_indicators_from_bytes
from .entity_resolution import normalize_org_name
from .envelope import (
    CoverageDeclaration,
    build_envelope,
    canonical_json,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, redact_sensitive_text, sanitize_path

PLUGIN = "osint_core.cross_source_reasoner"
CROSS_SOURCE_SCHEMA = "osint_core.cross_source_reasoning/1"

_LOOSE_EXTENSIONS = frozenset({".json", ".txt", ".eml", ".csv", ".tsv", ".log", ".md", ".jsonl"})
_SKIP_DIR_NAMES = frozenset({"exports", "_records", "__pycache__", ".git", ".pytest_cache"})
_BARE_DOMAIN_RX = re.compile(r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|net|org|io|dev|gov|edu|mil|info|biz|co|uk|de|fr|ru|cn|xyz|onion|me|ai|app|cloud)\b", re.IGNORECASE)
_SHA256_RX = re.compile(r"\b[a-f0-9]{64}\b", re.IGNORECASE)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "what", "which", "where",
    "when", "how", "are", "all", "across", "sources", "source", "cases", "case", "between",
    "link", "links", "connected", "about", "there", "have", "does", "any",
})

_STRONG_LINK_TYPES = frozenset({"domain", "ip", "hash", "email", "handle", "cloud_uri", "artifact_sha256", "org_norm", "url", "person"})


def _tokenize_question(question: str) -> list[str]:
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9._:/@-]{2,64}", question or "")]
    return [t for t in tokens if t not in _STOPWORDS]


def _add_occurrence(
    index: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    key_type: str,
    key_value: str,
    source_id: str,
    source_label: str,
    container_id: str,
    container_kind: str,
    relation: str,
    confidence: float,
    provenance: str,
) -> None:
    clean_val = key_value.strip()
    if not clean_val or len(clean_val) < 2:
        return
    norm_val = clean_val.lower() if key_type in {"domain", "ip", "hash", "email", "handle", "artifact_sha256", "org_norm", "cloud_uri", "tag"} else clean_val
    index[(key_type, norm_val)].append({
        "source_id": source_id,
        "source_label": source_label,
        "container_id": container_id,
        "container_kind": container_kind,
        "relation": relation,
        "raw_value": clean_val,
        "confidence": round(float(confidence), 3),
        "provenance": provenance,
    })


def _extract_text_signals(
    raw: bytes,
    *,
    source_id: str,
    source_label: str,
    container_id: str,
    container_kind: str,
    relation: str,
    provenance: str,
    index: dict[tuple[str, str], list[dict[str, Any]]],
    budgets: Budgets,
) -> None:
    ind_env = extract_indicators_from_bytes(raw, target_label=provenance, budgets=budgets)
    ind_data = ind_env["facets"]["osint_indicators"]["data"]
    for dom in ind_data.get("domains") or []:
        _add_occurrence(index, key_type="domain", key_value=dom, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.82, provenance=provenance)
    for ip_str in ind_data.get("ipv4_addresses") or []:
        _add_occurrence(index, key_type="ip", key_value=ip_str, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.85, provenance=provenance)
    for email in ind_data.get("emails") or []:
        _add_occurrence(index, key_type="email", key_value=email, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.85, provenance=provenance)
    for url_str in ind_data.get("urls") or []:
        _add_occurrence(index, key_type="url", key_value=url_str, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.78, provenance=provenance)
    for h_obj in ind_data.get("social_handles") or []:
        handle_val = f"{h_obj['platform']}:{h_obj['handle']}"
        _add_occurrence(index, key_type="handle", key_value=handle_val, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.84, provenance=provenance)

    decoded, _ = redact_sensitive_text(raw[: budgets.max_bytes].decode("utf-8", errors="replace"))
    for dom_m in sorted({m.group(0).lower() for m in _BARE_DOMAIN_RX.finditer(decoded)})[:200]:
        if "@" in dom_m:
            continue
        _add_occurrence(index, key_type="domain", key_value=dom_m, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.75, provenance=provenance)
    for h_m in sorted({m.group(0).lower() for m in _SHA256_RX.finditer(decoded)})[:200]:
        _add_occurrence(index, key_type="hash", key_value=h_m, source_id=source_id, source_label=source_label, container_id=container_id, container_kind=container_kind, relation=relation, confidence=0.88, provenance=provenance)


def _mermaid_safe(text: str) -> str:
    cleaned = re.sub(r"[\[\]\"`<>|{}();]", " ", str(text or ""))
    return " ".join(cleaned.split())[:52] or "node"


def reason_across_sources(
    sources: Sequence[dict[str, Any]],
    *,
    question: str = "",
    seed_indicators: Sequence[str] | None = None,
    include_loose_files: bool = True,
    scan_case_evidence_files: bool = True,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read-only analytical synthesis across every connected external data source."""
    b = budgets or Budgets()
    clean_q = str(question or "").strip()
    q_tokens = _tokenize_question(clean_q)
    seeds = [str(s).strip() for s in (seed_indicators or ()) if str(s).strip()]

    key_index: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    containers: dict[str, dict[str, Any]] = {}
    timeline: list[dict[str, Any]] = []
    hypotheses: list[dict[str, Any]] = []
    open_tasks: list[dict[str, Any]] = []
    integrity_warnings: list[dict[str, Any]] = []
    source_summaries: list[dict[str, Any]] = []

    for src in sources:
        sid = str(src["source_id"])
        slabel = str(src.get("label") or sid)
        smode = str(src.get("mode") or "read_write")
        skind = str(src.get("kind") or "local_dir")
        root = Path(str(src["root_path"])).resolve()
        if not root.is_dir():
            source_summaries.append({"source_id": sid, "label": slabel, "mode": smode, "kind": skind, "available": False, "case_count": 0, "loose_file_count": 0})
            continue

        case_dirs = sorted(p for p in root.iterdir() if p.is_dir() and p.name not in _SKIP_DIR_NAMES and (p / "case.json").is_file())
        case_count = 0
        for cdir in case_dirs[: b.max_members]:
            cid = cdir.name
            node_id = f"{sid}/{cid}"
            try:
                record, case_file = load_verified_case(root, cid, budgets=b)
            except TargetFailure as exc:
                integrity_warnings.append({
                    "source_id": sid,
                    "case_id": cid,
                    "node_id": node_id,
                    "code": exc.code,
                    "category": exc.category,
                    "reason": exc.reason,
                })
                continue

            case_count += 1
            prov_case = f"{sid}:{sanitize_path(str(case_file), base_dir=root)}"
            searchable_blob_parts = [cid, record.get("title") or "", record.get("summary") or "", record.get("lead") or "", " ".join(record.get("tags") or [])]

            # Track structured entities
            for ent in record.get("entities") or []:
                etype = str(ent.get("entity_type") or "other")
                eval_str = str(ent.get("value") or "")
                conf = float(ent.get("confidence", 1.0))
                searchable_blob_parts.extend([eval_str, str(ent.get("notes") or "")])
                if etype == "org":
                    norm_org = normalize_org_name(eval_str)
                    if norm_org:
                        _add_occurrence(key_index, key_type="org_norm", key_value=norm_org, source_id=sid, source_label=slabel, container_id=node_id, container_kind="case", relation="entity_org", confidence=conf * 0.85, provenance=prov_case)
                _add_occurrence(index=key_index, key_type=etype, key_value=eval_str, source_id=sid, source_label=slabel, container_id=node_id, container_kind="case", relation="tracked_entity", confidence=conf, provenance=prov_case)

            # Track tags & cloud links
            for tag in record.get("tags") or []:
                _add_occurrence(key_index, key_type="tag", key_value=str(tag), source_id=sid, source_label=slabel, container_id=node_id, container_kind="case", relation="case_tag", confidence=0.6, provenance=prov_case)
            for cl in record.get("cloud_links") or []:
                curi = str(cl.get("canonical_uri") or cl.get("remote_uri") or "")
                searchable_blob_parts.extend([curi, str(cl.get("label") or "")])
                if curi:
                    _add_occurrence(key_index, key_type="cloud_uri", key_value=curi, source_id=sid, source_label=slabel, container_id=node_id, container_kind="case", relation="cloud_link", confidence=0.95, provenance=prov_case)

            # Track evidence digests & optionally inspect external capture files inside the source
            for ev in record.get("evidence") or []:
                sha = str(ev.get("artifact_sha256") or "").strip().lower()
                ev_path_str = str(ev.get("path") or "")
                searchable_blob_parts.extend([str(ev.get("label") or ""), ev_path_str, str(ev.get("evidence_ref") or "")])
                if sha:
                    _add_occurrence(key_index, key_type="artifact_sha256", key_value=sha, source_id=sid, source_label=slabel, container_id=node_id, container_kind="case", relation="evidence_sha256", confidence=1.0, provenance=prov_case)
                if scan_case_evidence_files and ev_path_str:
                    candidate_fp = (root / ev_path_str).resolve()
                    if candidate_fp.is_file() and candidate_fp.suffix.lower() in _LOOSE_EXTENSIONS:
                        try:
                            raw_ev = bounded_read_bytes(candidate_fp, b.max_bytes, operation="reason_scan_evidence")
                            _extract_text_signals(
                                raw_ev,
                                source_id=sid,
                                source_label=slabel,
                                container_id=node_id,
                                container_kind="case",
                                relation="evidence_content",
                                provenance=f"{sid}:{sanitize_path(str(candidate_fp), base_dir=root)}",
                                index=key_index,
                                budgets=b,
                            )
                        except TargetFailure:
                            pass

            # Track notes, passive note indicators & hypotheses
            for note in record.get("notes") or []:
                ntext = str(note.get("text") or "")
                searchable_blob_parts.append(ntext)
                _extract_text_signals(
                    ntext.encode("utf-8"),
                    source_id=sid,
                    source_label=slabel,
                    container_id=node_id,
                    container_kind="case",
                    relation="case_note",
                    provenance=f"{prov_case}#{note.get('note_id')}",
                    index=key_index,
                    budgets=b,
                )
                if note.get("hypothesis_id"):
                    hypotheses.append({
                        "hypothesis_id": str(note["hypothesis_id"]),
                        "source_id": sid,
                        "case_id": cid,
                        "node_id": node_id,
                        "author": note.get("author") or "analyst",
                        "text": ntext,
                        "created_at_utc": note.get("created_at_utc") or "",
                    })

            # Track open/blocked tasks
            for t in record.get("tasks") or []:
                searchable_blob_parts.extend([str(t.get("title") or ""), str(t.get("outcome") or "")])
                if str(t.get("status") or "") in {"pending", "in_progress", "blocked"}:
                    open_tasks.append({
                        "node_id": node_id,
                        "source_id": sid,
                        "case_id": cid,
                        "task_id": t.get("task_id"),
                        "status": t.get("status"),
                        "priority": t.get("priority"),
                        "title": t.get("title"),
                        "assignee": t.get("assignee"),
                    })

            # Merge custody timeline events
            for ev in record.get("events") or []:
                timeline.append({
                    "timestamp_utc": str(ev.get("timestamp_utc") or ""),
                    "source_id": sid,
                    "source_label": slabel,
                    "case_id": cid,
                    "node_id": node_id,
                    "seq": ev.get("seq"),
                    "kind": ev.get("kind"),
                    "summary": ev.get("summary"),
                })

            containers[node_id] = {
                "node_id": node_id,
                "source_id": sid,
                "source_label": slabel,
                "source_mode": smode,
                "container_kind": "case",
                "case_id": cid,
                "title": record.get("title") or cid,
                "status": record.get("status") or "open",
                "entity_count": len(record.get("entities") or []),
                "evidence_count": len(record.get("evidence") or []),
                "_search_text": " ".join(searchable_blob_parts).lower(),
            }

        # Scan loose/raw non-case artifacts directly under this connected external folder
        loose_count = 0
        if include_loose_files:
            loose_files = sorted(
                fp
                for fp in root.iterdir()
                if fp.is_file()
                and fp.name != "index.json"
                and fp.suffix.lower() in _LOOSE_EXTENSIONS
            )
            for fp in loose_files[: b.max_members]:
                try:
                    raw = bounded_read_bytes(fp, b.max_bytes, operation="reason_scan_loose")
                except TargetFailure:
                    continue
                loose_count += 1
                node_id = f"{sid}/{fp.name}"
                prov_fp = f"{sid}:{fp.name}"
                sha = sha256_hex(raw)
                _add_occurrence(key_index, key_type="artifact_sha256", key_value=sha, source_id=sid, source_label=slabel, container_id=node_id, container_kind="loose_file", relation="file_sha256", confidence=1.0, provenance=prov_fp)
                _extract_text_signals(
                    raw,
                    source_id=sid,
                    source_label=slabel,
                    container_id=node_id,
                    container_kind="loose_file",
                    relation="loose_artifact",
                    provenance=prov_fp,
                    index=key_index,
                    budgets=b,
                )
                decoded_preview = raw[:4096].decode("utf-8", errors="replace").lower()
                containers[node_id] = {
                    "node_id": node_id,
                    "source_id": sid,
                    "source_label": slabel,
                    "source_mode": smode,
                    "container_kind": "loose_file",
                    "case_id": fp.name,
                    "title": f"Raw Artifact: {fp.name}",
                    "status": "unassigned",
                    "entity_count": 0,
                    "evidence_count": 1,
                    "_search_text": f"{fp.name.lower()} {decoded_preview}",
                }

        source_summaries.append({
            "source_id": sid,
            "label": slabel,
            "mode": smode,
            "kind": skind,
            "available": True,
            "case_count": case_count,
            "loose_file_count": loose_count,
        })

    # Seed indicators are recorded as focal targets for matching bridges
    seed_keys = {s.lower() for s in seeds}

    # Build cross-source bridges (observed across >=2 distinct sources) & multi-container bridges
    cross_source_bridges: list[dict[str, Any]] = []
    cross_container_bridges: list[dict[str, Any]] = []
    uf_parent: dict[str, str] = {nid: nid for nid in containers}

    def _find(x: str) -> str:
        while uf_parent[x] != x:
            uf_parent[x] = uf_parent[uf_parent[x]]
            x = uf_parent[x]
        return x

    def _union(a: str, b_node: str) -> None:
        ra, rb = _find(a), _find(b_node)
        if ra != rb:
            uf_parent[rb] = ra

    for (ktype, kval), occs in sorted(key_index.items()):
        distinct_containers = sorted({o["container_id"] for o in occs})
        distinct_sources = sorted({o["source_id"] for o in occs})
        if len(distinct_containers) < 2 and kval not in seed_keys:
            continue

        # Dedup occurrence summaries by container
        dedup_occs: list[dict[str, Any]] = []
        seen_c: set[tuple[str, str]] = set()
        for o in occs:
            sig = (o["container_id"], o["relation"])
            if sig not in seen_c:
                seen_c.add(sig)
                dedup_occs.append(o)

        if ktype in _STRONG_LINK_TYPES and len(distinct_containers) >= 2:
            anchor = distinct_containers[0]
            for other in distinct_containers[1:]:
                _union(anchor, other)

        bridge = {
            "entity_type": ktype,
            "value": kval,
            "source_count": len(distinct_sources),
            "container_count": len(distinct_containers),
            "sources": distinct_sources,
            "containers": distinct_containers,
            "cross_source": len(distinct_sources) >= 2,
            "matches_seed": kval in seed_keys,
            "occurrences": dedup_occs[:25],
            "inferred": True,
            "analytical_judgment": True,
        }
        if len(distinct_sources) >= 2:
            cross_source_bridges.append(bridge)
        if len(distinct_containers) >= 2:
            cross_container_bridges.append(bridge)

    cross_source_bridges.sort(key=lambda r: (-r["source_count"], -r["container_count"], r["entity_type"], r["value"]))
    cross_container_bridges.sort(key=lambda r: (-r["source_count"], -r["container_count"], r["entity_type"], r["value"]))

    # Transitive clusters linking cases / artifacts across connected sources
    grouped_nodes: dict[str, list[str]] = defaultdict(list)
    for nid in sorted(containers):
        grouped_nodes[_find(nid)].append(nid)

    clusters: list[dict[str, Any]] = []
    cluster_idx = 0
    for root_id, members in sorted(grouped_nodes.items()):
        if len(members) < 2:
            continue
        cluster_idx += 1
        member_sources = sorted({containers[m]["source_id"] for m in members})
        shared_reasons = [
            {"entity_type": br["entity_type"], "value": br["value"], "source_count": br["source_count"]}
            for br in cross_container_bridges
            if len([c for c in br["containers"] if c in members]) >= 2
        ][:20]
        clusters.append({
            "cluster_id": f"XSRC-{cluster_idx:02d}",
            "cross_source": len(member_sources) >= 2,
            "source_count": len(member_sources),
            "sources": member_sources,
            "member_count": len(members),
            "members": [
                {k: v for k, v in containers[m].items() if k != "_search_text"}
                for m in members
            ],
            "shared_bridges": shared_reasons,
            "inferred": True,
            "analytical_judgment": True,
        })
    clusters.sort(key=lambda c: (-c["source_count"], -c["member_count"], c["cluster_id"]))

    # Question-focused ranking & open-lead gaps across sources
    scored_containers: list[dict[str, Any]] = []
    focus_terms = sorted(set(q_tokens) | seed_keys)
    for nid, cmeta in sorted(containers.items()):
        blob = cmeta["_search_text"]
        matched_terms = [tok for tok in focus_terms if tok in blob]
        bridge_hits = [br["value"] for br in cross_source_bridges if nid in br["containers"] and (not focus_terms or br["value"] in focus_terms or any(t in br["value"] for t in focus_terms))]
        score = len(matched_terms) * 2 + len(bridge_hits) * 3
        if score > 0 or not focus_terms:
            row = {k: v for k, v in cmeta.items() if k != "_search_text"}
            row["relevance_score"] = score
            row["matched_terms"] = matched_terms
            row["cross_source_bridge_hits"] = bridge_hits[:12]
            scored_containers.append(row)
    scored_containers.sort(key=lambda r: (-r["relevance_score"], r["node_id"]))

    # Recommend actionable next pivots without modifying read-only or repo data
    recommended_actions: list[dict[str, Any]] = []
    clustered_nodes = {m["node_id"] for cl in clusters for m in cl["members"]}
    for task in open_tasks:
        if task["node_id"] in clustered_nodes or (focus_terms and any(t in str(task["title"] or "").lower() for t in focus_terms)):
            recommended_actions.append({
                "kind": "open_task_in_cluster",
                "priority": task["priority"],
                "node_id": task["node_id"],
                "task_id": task["task_id"],
                "summary": f"Resolve {task['task_id']} ({task['status']}) in {task['node_id']}: {task['title']}",
            })
    for br in cross_source_bridges[:10]:
        if br["entity_type"] in {"domain", "ip", "hash", "url"}:
            recommended_actions.append({
                "kind": "cross_source_ioc_enrichment",
                "priority": "high",
                "entity_type": br["entity_type"],
                "value": br["value"],
                "summary": f"Enrich shared {br['entity_type']} '{br['value']}' observed across {br['source_count']} source(s) ({', '.join(br['sources'])})",
            })

    timeline.sort(key=lambda e: (e["timestamp_utc"], e["source_id"], e["case_id"], int(e.get("seq") or 0)))

    # Build Mermaid pivot graph across sources
    m_lines = ["flowchart LR"]
    for ssum in source_summaries:
        if ssum["available"]:
            sid_m = f"src_{re.sub(r'[^A-Za-z0-9_]', '_', ssum['source_id'])}"
            m_lines.append(f'  {sid_m}["Source: {_mermaid_safe(ssum["source_id"])} ({ssum["mode"]})"]')
    for cl in clusters[:8]:
        for mem in cl["members"]:
            sid_m = f"src_{re.sub(r'[^A-Za-z0-9_]', '_', mem['source_id'])}"
            nid_m = f"node_{re.sub(r'[^A-Za-z0-9_]', '_', mem['node_id'])}"
            m_lines.append(f'  {nid_m}["{_mermaid_safe(mem["case_id"])}"]')
            m_lines.append(f"  {sid_m} --> {nid_m}")
        for br in cl["shared_bridges"][:6]:
            bid_m = f"br_{sha256_hex(br['entity_type'] + ':' + br['value'])[:10]}"
            m_lines.append(f'  {bid_m}(("{_mermaid_safe(br["entity_type"] + ": " + br["value"])}"))')
            for mem in cl["members"]:
                nid_m = f"node_{re.sub(r'[^A-Za-z0-9_]', '_', mem['node_id'])}"
                # Link nodes that directly carry this bridge key
                if any(o["container_id"] == mem["node_id"] for o in key_index[(br["entity_type"], br["value"])]):
                    m_lines.append(f"  {nid_m} -. shared .-> {bid_m}")
    mermaid_graph = "\n".join(m_lines)

    # Human-readable narrative briefing
    md = [
        "# Cross-Source OSINT Reasoning Brief",
        "",
        "- **Storage Policy:** `in_place_read_only_synthesis` (0 bytes copied/imported into repository)",
        f"- **Connected Sources Evaluated:** {len(sources)} (`{sum(1 for s in source_summaries if s['available'])}` available)",
        f"- **Cases & Loose Artifacts Analyzed:** {len(containers)} (`{sum(1 for c in containers.values() if c['container_kind'] == 'case')}` cases, `{sum(1 for c in containers.values() if c['container_kind'] == 'loose_file')}` loose artifacts)",
        f"- **Cross-Source Indicator/Entity Bridges:** {len(cross_source_bridges)}",
        f"- **Multi-Source Clusters (Inferred):** {len(clusters)}",
        f"- **Focus Question:** {clean_q or '(Fleet-wide open synthesis)'}",
        "",
        "## Cross-Source Bridges (Shared Across >= 2 Sources)",
        "",
    ]
    if cross_source_bridges:
        for br in cross_source_bridges[:20]:
            md.append(f"- **`{br['entity_type']}` `{br['value']}`** — {br['source_count']} source(s) (`{', '.join(br['sources'])}`) across `{', '.join(br['containers'])}` *(inferred link)*")
    else:
        md.append("_No shared identifiers found spanning multiple distinct connected sources yet._")

    md.extend(["", "## Inferred Multi-Source Clusters", ""])
    if clusters:
        for cl in clusters:
            m_str = ", ".join(m["node_id"] for m in cl["members"])
            b_str = ", ".join(f"{b_item['entity_type']}:{b_item['value']}" for b_item in cl["shared_bridges"][:5])
            md.append(f"- **{cl['cluster_id']}** ({cl['source_count']} source(s): `{m_str}`) — bridges: `{b_str}`")
    else:
        md.append("_No transitive clusters detected._")

    if recommended_actions:
        md.extend(["", "## Recommended Next Actions", ""])
        for act in recommended_actions[:12]:
            md.append(f"- **[{act['priority']}]** {act['summary']}")

    if integrity_warnings:
        md.extend(["", "## Integrity Warnings", ""])
        for w in integrity_warnings:
            md.append(f"- **{w['node_id']}**: `{w['code']}` — {w['reason']}")

    summary_markdown = "\n".join(md) + "\n"

    data = {
        "schema": CROSS_SOURCE_SCHEMA,
        "storage_policy": "in_place_read_only_synthesis",
        "question": clean_q,
        "seed_indicators": seeds,
        "source_count": len(sources),
        "container_count": len(containers),
        "cross_source_bridge_count": len(cross_source_bridges),
        "cross_container_bridge_count": len(cross_container_bridges),
        "cluster_count": len(clusters),
        "sources": source_summaries,
        "cross_source_bridges": cross_source_bridges[:150],
        "cross_container_bridges": cross_container_bridges[:150],
        "clusters": clusters[:50],
        "question_matches": scored_containers[:50] if focus_terms else scored_containers[:25],
        "hypotheses": hypotheses[:100],
        "open_tasks": open_tasks[:100],
        "recommended_actions": recommended_actions[:50],
        "integrity_warnings": integrity_warnings,
        "timeline": timeline[-150:],
        "mermaid_graph": mermaid_graph,
        "summary_markdown": summary_markdown,
        "epistemic_note": html.unescape("Cross-source links and clusters are analytical judgments inferred from co-occurring verified/passive indicators and never copy source files."),
    }
    raw_bytes = canonical_json(data).encode("utf-8")
    return build_envelope(
        artifact=make_artifact(
            "<cross_source_reasoning>",
            sha256_hex(raw_bytes),
            len(raw_bytes),
            "osint_cross_source_reasoning",
            f"Reasoned across {len(sources)} sources ({len(cross_source_bridges)} cross-source bridges, {len(clusters)} clusters)",
        ),
        facets={
            "cross_source_reasoning": make_facet(
                "cross_source_reasoning",
                data,
                coverage=CoverageDeclaration.complete("records"),
                item_count=len(cross_source_bridges) + len(clusters),
            )
        },
        signatures=[
            make_signature(
                "cross_source_reasoning",
                f"{len(sources)}_sources",
                {"bridges": len(cross_source_bridges), "clusters": len(clusters), "warnings": len(integrity_warnings)},
            )
        ],
        tool="osint_cross_source_reason",
        plugin=PLUGIN,
        source_provenance=make_source_provenance(source_mode="offline_capture"),
        budgets=b,
    )
