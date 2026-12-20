"""Pure-stdlib Recipe Governance, Deduplication, Freshness Audit & Learning Loop for ``_compose``."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile
from typing import Any, Sequence

from .catalog import build_catalog
from .dag_runner import execute_and_record, validate_recipe
from .decision_engine import synthesize_recipe
from .io_guard import ComposeFailure, atomic_write_json as _atomic_write_json, canonical_json, parse_iso_utc as _parse_iso_utc, recipe_content_sha256, sha256_hex, utc_now_iso
from .landscape_kg import WorkspaceSnapshot, compile_landscape_graph, load_recipes_dir
from .opinions import from_evidence, gate_opinion, vacuous_discount
from .runtime_settings import SettingsRegistry
from .snap_memory import ebbinghaus_retention, load_snap_memory

RECIPE_AUDIT_SCHEMA = "compose_core.recipe_audit/1"
RECIPE_REFRESH_SCHEMA = "compose_core.recipe_refresh/1"
RECIPE_PROMOTE_SCHEMA = "compose_core.recipe_promote/1"
VALID_RECIPE_TIERS = frozenset({"canonical", "mission", "experimental", "deprecated"})
_FILE_ARG_EXTS = (".json", ".yaml", ".yml", ".csv", ".tsv", ".jsonl", ".sqlite", ".db", ".md")
_REAL_RECEIPT_RE = re.compile(r"^compb:[0-9a-f]{64}$")
_SAFE_RECIPE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def load_recipes_map(recipes_dir: Path, *, max_bytes: int | None = None) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Load all ``recipes/*.json`` files indexed by ``recipe_id``."""
    return load_recipes_dir(recipes_dir, max_bytes=max_bytes)


_load_recipes_map = load_recipes_map


def validate_recipe_meta(meta: Any, *, recipe_id: str) -> list[str]:
    """Validate optional standardized ``meta`` header on a ``compose_core.recipe/1`` document."""
    del recipe_id
    issues: list[str] = []
    if not isinstance(meta, dict):
        return ["'meta' must be an object"]

    tier = meta.get("tier")
    if tier not in VALID_RECIPE_TIERS:
        issues.append(f"meta.tier must be one of {sorted(VALID_RECIPE_TIERS)}, got {tier!r}")

    for req_str in ("version", "intent", "owner"):
        val = meta.get(req_str)
        if not isinstance(val, str) or not val.strip():
            issues.append(f"meta.{req_str} must be a non-empty string")

    tags = meta.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        issues.append("meta.tags must be a list of non-empty strings")

    last_ver = meta.get("last_verified_utc")
    if last_ver is not None:
        if not isinstance(last_ver, str) or not last_ver.strip():
            issues.append("meta.last_verified_utc must be an ISO-8601 string or null")
        else:
            try:
                _parse_iso_utc(last_ver)
            except ValueError:
                issues.append(f"meta.last_verified_utc is invalid ISO-8601: {last_ver!r}")

    last_rec = meta.get("last_receipt_id")
    if last_rec is not None and (not isinstance(last_rec, str) or not last_rec.startswith("compb:")):
        issues.append("meta.last_receipt_id must start with 'compb:' or be null")

    supersedes = meta.get("supersedes")
    if supersedes is not None and (not isinstance(supersedes, str) or not supersedes.strip()):
        issues.append("meta.supersedes must be a non-empty string or null")

    return issues


def recipe_structural_signature(recipe: dict[str, Any]) -> dict[str, Any]:
    """Compute structural topology signature and deduplication hash for a recipe."""
    steps = recipe.get("steps") or []
    step_harness = {str(s.get("id") or ""): str(s.get("harness") or "") for s in steps if isinstance(s, dict)}
    harnesses = sorted({h for h in step_harness.values() if h})

    step_ops: list[str] = []
    edges: list[str] = []
    for st in steps:
        if not isinstance(st, dict):
            continue
        hname = str(st.get("harness") or "")
        args = st.get("args") or []
        subcmd = str(args[0]) if args and not str(args[0]).startswith("-") else str(st.get("stdout_port") or "step")
        step_ops.append(f"{hname}:{subcmd}")
        for spec in (st.get("inputs") or {}).values():
            if isinstance(spec, dict) and "." in str(spec.get("from") or ""):
                src_sid = str(spec["from"]).split(".", 1)[0]
                src_h = step_harness.get(src_sid, src_sid)
                port = str(spec.get("port") or "json/any")
                edges.append(f"{src_h}->{hname}:{port}")

    uniq_ops = sorted(set(step_ops))
    uniq_edges = sorted(set(edges))
    tokens = sorted({*(f"h:{h}" for h in harnesses), *(f"op:{o}" for o in uniq_ops), *(f"edge:{e}" for e in uniq_edges)})
    exact_hash = sha256_hex(canonical_json({"step_ops": step_ops, "edges": sorted(edges)}))
    return {
        "harnesses": harnesses,
        "step_ops": uniq_ops,
        "edges": uniq_edges,
        "similarity_tokens": tokens,
        "exact_hash": exact_hash,
    }


def compute_recipe_similarity(sig_a: dict[str, Any], sig_b: dict[str, Any]) -> float:
    """Compute Jaccard similarity in ``[0.0, 1.0]`` over structural recipe tokens."""
    tok_a = set(sig_a.get("similarity_tokens") or [])
    tok_b = set(sig_b.get("similarity_tokens") or [])
    if not tok_a and not tok_b:
        return 1.0
    union = tok_a | tok_b
    if not union:
        return 0.0
    return round(len(tok_a & tok_b) / len(union), 4)


def find_similar_recipes(
    candidate_recipe: dict[str, Any],
    existing_recipes: dict[str, dict[str, Any]],
    *,
    threshold: float = 0.70,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return existing recipes with structural similarity >= ``threshold``."""
    cand_sig = recipe_structural_signature(candidate_recipe)
    cand_h = set(cand_sig["harnesses"])
    matches: list[dict[str, Any]] = []
    for rid, doc in sorted(existing_recipes.items()):
        if exclude_id and rid == exclude_id:
            continue
        sig = recipe_structural_signature(doc)
        sim = compute_recipe_similarity(cand_sig, sig)
        exact = cand_sig["exact_hash"] == sig["exact_hash"]
        if exact or sim >= threshold:
            meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
            matches.append({
                "recipe_id": rid,
                "similarity": 1.0 if exact else sim,
                "exact_duplicate": exact,
                "shared_harnesses": sorted(cand_h & set(sig["harnesses"])),
                "tier": meta.get("tier") or "unclassified",
                "intent": meta.get("intent") or str(doc.get("description") or ""),
            })
    matches.sort(key=lambda m: (-float(m["similarity"]), str(m["recipe_id"])))
    return matches


def _find_missing_step_files(workspace_root: Path, recipe: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    conns_map: dict[str, dict[str, Any]] | None = None
    conn_file = workspace_root / "connections.json"
    if conn_file.is_file():
        try:
            cdoc = json.loads(conn_file.read_text(encoding="utf-8"))
            conns_map = {
                f"conn:{e['name']}": e
                for e in (cdoc.get("connections") or [])
                if isinstance(e, dict) and e.get("name")
            }
        except (OSError, json.JSONDecodeError):
            conns_map = {}

    for st in recipe.get("steps") or []:
        if not isinstance(st, dict):
            continue
        hdir = workspace_root / str(st.get("harness") or "")
        for raw_arg in st.get("args") or []:
            arg = str(raw_arg)
            if "${steps." in arg or arg.startswith("-"):
                continue
            if arg.startswith("conn:"):
                if conns_map is None or arg not in conns_map:
                    missing.append(f"{st.get('id')}:{arg}")
                else:
                    target = (workspace_root / str(conns_map[arg].get("path") or "")).resolve()
                    if not target.exists():
                        missing.append(f"{st.get('id')}:{arg}")
                continue
            if arg.lower().endswith(_FILE_ARG_EXTS) and not (hdir / arg).resolve().exists():
                missing.append(f"{st.get('id')}:{arg}")
    return missing


def audit_recipes(
    workspace_root: str | Path,
    *,
    stale_days: float = 30.0,
    aging_days: float = 14.0,
    dup_threshold: float = 0.80,
    min_promote_runs: int = 1,
    now_utc: str | None = None,
    recipes_dir: Path | None = None,
    memory_path: Path | None = None,
    snapshot: WorkspaceSnapshot | None = None,
    loaded_recipes: dict[str, tuple[Path, dict[str, Any]]] | None = None,
    settings: SettingsRegistry | None = None,
    half_life_days: float | None = None,
) -> dict[str, Any]:
    """Audit all recipes for DAG validity, meta coverage, freshness, duplication & memory promotion candidates."""
    policy = SettingsRegistry.coerce_policy(settings, half_life_days=half_life_days)
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    rdir = recipes_dir or (root / "recipes")
    mpath = memory_path or (root / "cards" / "snap_memory.json")
    now_dt = _parse_iso_utc(now_utc) if now_utc else datetime.now(timezone.utc)
    catalog = snapshot.catalog if snapshot is not None else build_catalog(root)
    if loaded_recipes is not None:
        loaded = loaded_recipes
    elif snapshot is not None and snapshot.recipes is not None and recipes_dir is None:
        loaded = snapshot.recipes
    else:
        loaded = load_recipes_dir(rdir, max_bytes=policy.budgets.max_bytes)
    if snapshot is not None and memory_path is None:
        mem_doc = snapshot.memory
    else:
        mem_doc = load_snap_memory(mpath, budgets=policy.budgets) if mpath.is_file() else {"episodes": []}

    counts_freshness = {"FRESH": 0, "AGING": 0, "STALE": 0, "BROKEN": 0}
    counts_tier: dict[str, int] = {}
    signatures: dict[str, dict[str, Any]] = {}
    docs_only: dict[str, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []
    meta_valid_count = 0
    mem_by_receipt: dict[str, dict[str, Any]] = {
        str(ep["receipt_id"]): ep
        for ep in (mem_doc.get("episodes") or [])
        if isinstance(ep, dict) and ep.get("receipt_id") and ep.get("outcome") == "ok"
    }

    for rid, (rpath, doc) in loaded.items():
        docs_only[rid] = doc
        sig = recipe_structural_signature(doc if isinstance(doc, dict) else {})
        signatures[rid] = sig

        validation_error: str | None = None
        try:
            validate_recipe(doc, catalog)
        except ComposeFailure as exc:
            validation_error = str(exc)

        missing_files = _find_missing_step_files(root, doc) if isinstance(doc, dict) else ["malformed_recipe"]
        raw_meta = doc.get("meta") if isinstance(doc, dict) else None
        meta_issues = ["Missing 'meta' block"] if raw_meta is None else validate_recipe_meta(raw_meta, recipe_id=rid)
        if raw_meta is not None and not meta_issues:
            meta_valid_count += 1

        tier = str(raw_meta.get("tier") or "unclassified") if isinstance(raw_meta, dict) else "unclassified"
        counts_tier[tier] = counts_tier.get(tier, 0) + 1

        last_ver = raw_meta.get("last_verified_utc") if isinstance(raw_meta, dict) else None
        last_rec = raw_meta.get("last_receipt_id") if isinstance(raw_meta, dict) else None

        if validation_error or missing_files:
            freshness = "BROKEN"
            age_days: float | None = None
            retention = 0.0
            freshness_basis = "validation_or_missing_files"
        elif (
            not isinstance(last_ver, str)
            or not last_ver.strip()
            or not isinstance(last_rec, str)
            or not _REAL_RECEIPT_RE.fullmatch(last_rec)
        ):
            freshness = "STALE"
            age_days = None
            retention = 0.0
            freshness_basis = "missing_or_invalid_receipt_checksum"
        elif last_rec not in mem_by_receipt:
            freshness = "STALE"
            age_days = None
            retention = 0.0
            freshness_basis = "unbacked_self_declared_receipt"
        else:
            ep = mem_by_receipt[last_rec]
            ep_chain = [str(h) for h in (ep.get("harness_chain") or []) if h]
            ep_rid = ep.get("recipe_id")
            ep_rsha = ep.get("recipe_sha256")
            q_str = str(ep.get("query") or "")
            recipe_chain = [str(s.get("harness") or "") for s in (doc.get("steps") or []) if isinstance(s, dict) and s.get("harness")]
            current_rsha = recipe_content_sha256(doc) if isinstance(doc, dict) else ""
            # Exact case-sensitive recipe binding (no generic tag collision)
            id_bound = (ep_rid == rid) or (ep_rid is None and q_str == f"studio:{rid}")
            # Exact ordered harness chain (deduplicated preserving order) matches recipe steps
            recipe_chain_dedup = list(dict.fromkeys(recipe_chain))
            chain_bound = bool(ep_chain) and bool(recipe_chain) and (ep_chain == recipe_chain or ep_chain == recipe_chain_dedup)
            sha_bound = bool(ep_rsha) and ep_rsha == current_rsha
            if not (id_bound and chain_bound):
                freshness = "STALE"
                age_days = None
                retention = 0.0
                freshness_basis = "receipt_recipe_mismatch"
            elif not sha_bound:
                freshness = "STALE"
                age_days = None
                retention = 0.0
                freshness_basis = "recipe_content_sha256_mismatch"
            else:
                ep_obs = str(ep.get("observed_at_utc") or "").strip()
                if not ep_obs:
                    freshness = "STALE"
                    age_days = None
                    retention = 0.0
                    freshness_basis = "backed_episode_missing_timestamp"
                else:
                    ver_dt = _parse_iso_utc(ep_obs)
                    if (ver_dt - now_dt).total_seconds() > 300:
                        freshness = "STALE"
                        age_days = None
                        retention = 0.0
                        freshness_basis = "future_timestamp_rejected"
                    else:
                        age_days = round(max(0.0, (now_dt - ver_dt).total_seconds() / 86400.0), 3)
                        retention = ebbinghaus_retention(age_days, stability_days=policy.half_life_days)
                        freshness_basis = "backed_by_snap_memory_episode"
                        if age_days <= aging_days:
                            freshness = "FRESH"
                        elif age_days <= stale_days:
                            freshness = "AGING"
                        else:
                            freshness = "STALE"

        counts_freshness[freshness] += 1

        # Build reliability opinion for this recipe and apply vacuous discounting by Ebbinghaus retention
        r_rec = 0.0
        s_rec = 0.0
        sig_chain = tuple(sig["harnesses"])
        for ep in mem_doc.get("episodes") or []:
            ep_tags = {str(t).lower() for t in (ep.get("tags") or [])}
            ep_chain = tuple(str(h) for h in (ep.get("harness_chain") or []) if h)
            q_str = str(ep.get("query") or "")
            if rid in ep_tags or q_str == f"studio:{rid}" or (sig_chain and ep_chain == sig_chain):
                if ep.get("outcome") == "ok":
                    r_rec += 1.0
                else:
                    s_rec += 1.0
        if r_rec == 0.0 and isinstance(last_rec, str) and _REAL_RECEIPT_RE.fullmatch(last_rec) and freshness != "BROKEN":
            r_rec = 1.0
        base_op = from_evidence(r_rec, s_rec, a=0.5, W=2.0, claim_type="recipe_reliability")
        decayed_op = vacuous_discount(base_op, retention)
        op_dict = decayed_op.to_dict()
        rel_gate = gate_opinion(decayed_op, b_min=0.45, u_max=0.55, p_max=0.35)

        records.append({
            "recipe_id": rid,
            "filename": rpath.name,
            "tier": tier,
            "freshness": freshness,
            "freshness_basis": freshness_basis,
            "age_days": age_days,
            "retention_weight": retention,
            "opinion": op_dict,
            "confidence_interval": op_dict["interval"],
            "reliability_gate": rel_gate,
            "step_count": len(doc.get("steps") or []) if isinstance(doc, dict) else 0,
            "harnesses": sig["harnesses"],
            "exact_hash": sig["exact_hash"],
            "meta": raw_meta,
            "meta_issues": meta_issues,
            "missing_files": missing_files,
            "validation_error": validation_error,
            "last_verified_utc": last_ver,
            "last_receipt_id": last_rec,
        })

    # Pairwise duplicate & near-duplicate detection
    rids = sorted(loaded.keys())
    exact_duplicates: list[dict[str, Any]] = []
    near_duplicates: list[dict[str, Any]] = []
    for i in range(len(rids)):
        for j in range(i + 1, len(rids)):
            a, b = rids[i], rids[j]
            sim = compute_recipe_similarity(signatures[a], signatures[b])
            exact = signatures[a]["exact_hash"] == signatures[b]["exact_hash"]
            if exact:
                exact_duplicates.append({"left": a, "right": b, "similarity": 1.0})
            elif sim >= dup_threshold:
                near_duplicates.append({
                    "left": a,
                    "right": b,
                    "similarity": sim,
                    "shared_harnesses": sorted(set(signatures[a]["harnesses"]) & set(signatures[b]["harnesses"])),
                })

    # Learning loop: surface unpromoted verified snap-memory episodes with interval gating
    chain_groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    all_chain_outcomes: dict[tuple[str, ...], list[float]] = {}
    for ep in mem_doc.get("episodes") or []:
        rec_id = str(ep.get("receipt_id") or "")
        chain = tuple(str(h) for h in (ep.get("harness_chain") or []) if h)
        if not chain:
            continue
        cnts = all_chain_outcomes.setdefault(chain, [0.0, 0.0])
        if ep.get("outcome") == "ok":
            cnts[0] += 1.0
        else:
            cnts[1] += 1.0
            continue
        if not _REAL_RECEIPT_RE.fullmatch(rec_id) or len(chain) < 2:
            continue
        tags = {str(t).lower() for t in (ep.get("tags") or [])}
        if tags & set(rids) or str(ep.get("query") or "").removeprefix("studio:") in rids:
            continue
        chain_groups.setdefault(chain, []).append(ep)

    existing_hsets = {rid: set(sig["harnesses"]) for rid, sig in signatures.items()}
    promotion_candidates: list[dict[str, Any]] = []
    for chain, eps in sorted(chain_groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(eps) < min_promote_runs:
            continue
        ep_hset = set(chain)
        max_h_jaccard = max(
            (len(ep_hset & hs) / len(ep_hset | hs) for hs in existing_hsets.values() if (ep_hset | hs)),
            default=0.0,
        )
        if max_h_jaccard >= dup_threshold:
            continue
        latest = eps[-1]
        ok_cnt, fail_cnt = all_chain_outcomes.get(chain, [float(len(eps)), 0.0])
        prom_op = from_evidence(ok_cnt, fail_cnt, a=0.5, W=2.0, claim_type="recipe_promotion")
        prom_gate = gate_opinion(prom_op, b_min=0.50, u_max=0.50, p_max=0.35)
        prom_op_dict = prom_op.to_dict()
        promotion_candidates.append({
            "episode_id": latest["episode_id"],
            "query": latest["query"],
            "harness_chain": list(chain),
            "verified_run_count": len(eps),
            "receipt_id": latest["receipt_id"],
            "max_existing_harness_overlap": round(max_h_jaccard, 4),
            "opinion": prom_op_dict,
            "confidence_interval": prom_op_dict["interval"],
            "promotion_gate": prom_gate,
            "promotable": prom_gate["decision"] == "ALLOW",
        })

    recipe_count = len(records)
    return {
        "schema": RECIPE_AUDIT_SCHEMA,
        "recipe_count": recipe_count,
        "meta_coverage": round(meta_valid_count / max(1, recipe_count), 4) if recipe_count else 1.0,
        "counts_by_freshness": counts_freshness,
        "counts_by_tier": counts_tier,
        "exact_duplicate_count": len(exact_duplicates),
        "near_duplicate_count": len(near_duplicates),
        "exact_duplicates": exact_duplicates,
        "near_duplicates": near_duplicates,
        "promotion_candidate_count": len(promotion_candidates),
        "promotion_candidates": promotion_candidates,
        "recipes": records,
    }


def _default_meta_for_recipe(rid: str, doc: dict[str, Any], *, receipt_id: str, verified_utc: str) -> dict[str, Any]:
    existing = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    tags = list(existing.get("tags") or [])
    if not tags:
        tags = sorted({
            str(s.get("harness") or "").removeprefix("harness-").split("-")[0]
            for s in (doc.get("steps") or [])
            if isinstance(s, dict) and s.get("harness")
        })
    tier = str(existing.get("tier") or ("mission" if "mission" in rid or "loop" in rid and "acme" in rid else "canonical"))
    if tier not in VALID_RECIPE_TIERS:
        tier = "canonical"
    return {
        "tier": tier,
        "version": str(existing.get("version") or "1.0.0"),
        "intent": str(existing.get("intent") or doc.get("description") or f"Multi-harness recipe {rid}"),
        "tags": tags,
        "owner": str(existing.get("owner") or "compose-fleet"),
        "last_verified_utc": verified_utc,
        "last_receipt_id": receipt_id,
        "supersedes": existing.get("supersedes"),
    }


def refresh_recipes(
    workspace_root: str | Path,
    *,
    recipe_ids: Sequence[str] | None = None,
    write_meta: bool = True,
    record_memory: bool = False,
    memory_path: Path | None = None,
    recipes_dir: Path | None = None,
    settings: SettingsRegistry | None = None,
) -> dict[str, Any]:
    """Execute recipes cleanly, verify ``compb:`` receipts, and optionally refresh standardized ``meta`` headers."""
    policy = SettingsRegistry.coerce_policy(settings)
    root = Path(workspace_root).resolve()
    rdir = recipes_dir or (root / "recipes")
    mpath = memory_path or (root / "cards" / "snap_memory.json")
    loaded = load_recipes_dir(rdir, max_bytes=policy.budgets.max_bytes)
    if recipe_ids:
        target_ids = [rid.removesuffix(".json") for rid in recipe_ids]
        unknown = [rid for rid in target_ids if rid not in loaded]
        if unknown:
            raise ComposeFailure("selection", f"Unknown recipe_id(s): {', '.join(unknown)}", operation="refresh_recipes")
    else:
        target_ids = sorted(loaded.keys())

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="compose_refresh_") as td:
        troot = Path(td)
        for rid in target_ids:
            rpath, doc = loaded[rid]
            receipt, verified = execute_and_record(
                doc,
                workspace_root=root,
                run_dir=troot / rid,
                budgets=policy.budgets,
                record_memory=record_memory,
                memory_file=mpath,
                memory_query=f"refresh:{rid}",
                memory_tags=["refresh", rid],
            )
            if not verified.get("verified") or not verified.get("artifacts_verified"):
                raise ComposeFailure("integrity", f"Recipe {rid!r} failed full artifact verification during refresh", operation="refresh_recipes")
            verified_utc = utc_now_iso()
            meta_updated = False
            if write_meta:
                updated_meta = _default_meta_for_recipe(
                    rid,
                    doc,
                    receipt_id=str(receipt["receipt_id"]),
                    verified_utc=verified_utc,
                )
                ordered_doc: dict[str, Any] = {
                    "schema": doc["schema"],
                    "recipe_id": doc["recipe_id"],
                    "description": doc.get("description") or updated_meta["intent"],
                    "meta": updated_meta,
                    "steps": doc["steps"],
                }
                for extra_k, extra_v in doc.items():
                    if extra_k not in ordered_doc:
                        ordered_doc[extra_k] = extra_v
                _atomic_write_json(rpath, ordered_doc)
                meta_updated = True

            results.append({
                "recipe_id": rid,
                "receipt_id": receipt["receipt_id"],
                "verified": bool(verified["verified"]),
                "step_count": receipt["step_count"],
                "last_verified_utc": verified_utc,
                "meta_updated": meta_updated,
            })

    return {
        "schema": RECIPE_REFRESH_SCHEMA,
        "refreshed_count": len(results),
        "write_meta": write_meta,
        "results": results,
    }


def promote_episode(
    workspace_root: str | Path,
    episode_id: str,
    *,
    recipe_id: str | None = None,
    tier: str = "experimental",
    force: bool = False,
    dup_threshold: float = 0.80,
    memory_path: Path | None = None,
    recipes_dir: Path | None = None,
    snapshot: WorkspaceSnapshot | None = None,
) -> dict[str, Any]:
    """Promote a verified snap_memory episode into a deduplicated, schema-valid recipe JSON file."""
    if tier not in VALID_RECIPE_TIERS:
        raise ComposeFailure("selection", f"Invalid recipe tier {tier!r}", operation="promote_episode")

    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    rdir = recipes_dir or (root / "recipes")
    mpath = memory_path or (root / "cards" / "snap_memory.json")
    mem_doc = snapshot.memory if (snapshot is not None and memory_path is None) else load_snap_memory(mpath)
    ep = next((item for item in (mem_doc.get("episodes") or []) if item.get("episode_id") == episode_id), None)
    if ep is None:
        raise ComposeFailure("selection", f"Episode {episode_id!r} not found in {mpath}", operation="promote_episode", path=mpath)

    chain = [str(h) for h in (ep.get("harness_chain") or []) if h]
    raw_rid = recipe_id if recipe_id is not None else f"promoted_{episode_id.removeprefix('ep:')}"
    rid = raw_rid.removesuffix(".json").strip()
    if not _SAFE_RECIPE_ID_RE.fullmatch(rid):
        raise ComposeFailure(
            "access",
            f"Unsafe recipe_id {rid!r}; only [A-Za-z0-9][A-Za-z0-9_-]{{0,127}} allowed",
            operation="promote_episode",
        )
    catalog = snapshot.catalog if snapshot is not None else build_catalog(root)
    graph = snapshot.graph if snapshot is not None else compile_landscape_graph(
        root,
        catalog=catalog,
        microkernels=snapshot.microkernels if snapshot is not None else None,
    )
    synthesized = synthesize_recipe(
        chain,
        graph,
        recipe_id=rid,
        description=f"Promoted from {episode_id}: {ep.get('query', '')}",
    )
    if synthesized is None:
        raise ComposeFailure("selection", f"Unable to synthesize recipe from episode {episode_id!r}", operation="promote_episode")

    validate_recipe(synthesized, catalog)

    existing = {k: v[1] for k, v in _load_recipes_map(rdir).items()}
    similar = find_similar_recipes(synthesized, existing, threshold=dup_threshold)
    if similar and not force:
        top = similar[0]
        raise ComposeFailure(
            "conflict",
            f"Episode {episode_id!r} overlaps existing recipe {top['recipe_id']!r} ({round(top['similarity'] * 100)}% similarity); pass --force to promote anyway",
            operation="promote_episode",
        )

    meta = {
        "tier": tier,
        "version": "1.0.0",
        "intent": str(ep.get("query") or f"Promoted from {episode_id}"),
        "tags": sorted({*(str(t) for t in (ep.get("tags") or [])), "promoted"}),
        "owner": "compose-fleet",
        "last_verified_utc": None,
        "last_receipt_id": None,
        "supersedes": None,
    }
    full_doc = {
        "schema": synthesized["schema"],
        "recipe_id": rid,
        "description": synthesized["description"],
        "meta": meta,
        "steps": synthesized["steps"],
    }
    rdir_resolved = rdir.resolve()
    out_path = (rdir_resolved / f"{rid}.json").resolve()
    if out_path.parent != rdir_resolved:
        raise ComposeFailure("access", f"Recipe output path escapes recipes dir: {rid!r}", operation="promote_episode")
    _atomic_write_json(out_path, full_doc)
    return {
        "schema": RECIPE_PROMOTE_SCHEMA,
        "episode_id": episode_id,
        "recipe_id": rid,
        "path": str(out_path),
        "tier": tier,
        "similar_recipes": similar,
        "recipe": full_doc,
    }
