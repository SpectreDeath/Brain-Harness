"""Declarative DAG validator, dependency-injected executor, and SHA-256 integrity receipt builder for ``_compose``."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

from .blood_effects import (
    BloodEffectsFailure,
    assert_no_fake_on_prod,
    check_recipe_effects,
    coerce_service_handler,
    evaluate_property_gate,
    is_fake_callable,
    map_blood_failure_to_compose,
    require_exact_bool,
    validate_surface,
)
from .call_trace import ComposeCallTrace
from .catalog import _resolve_contained_cli, build_catalog, resolve_harness_cli
from .contracts import parse_strict_bool
from .io_guard import (
    Budgets,
    ComposeFailure,
    assert_confined_path,
    atomic_write_json,
    bounded_read_json,
    canonical_json,
    parse_json_stdout,
    recipe_content_sha256,
    sha256_hex,
    utc_now_iso,
)
from .ports import extract_port_payload, ports_compatible, verify_artifact_schema
from .runtime_settings import SettingsRegistry
from .shell_env import build_subprocess_env, run_lifecycle_hooks
from .snap_memory import record_episode

RECIPE_SCHEMA = "compose_core.recipe/1"
RECEIPT_SCHEMA = "compose_core.receipt/1"
MIN_STEP_TIMEOUT_SECONDS = 1
MAX_STEP_TIMEOUT_SECONDS = 3600
_REF_RE = re.compile(r"\$\{steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)\}")
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_step_timeout(timeout_seconds: Any) -> int:
    """Validate bounded step timeout before launching any subprocess."""
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
        raise ComposeFailure(
            "selection",
            f"Step timeout must be an integer in [{MIN_STEP_TIMEOUT_SECONDS}, {MAX_STEP_TIMEOUT_SECONDS}], got {timeout_seconds!r}",
            operation="run_recipe",
        )
    if timeout_seconds < MIN_STEP_TIMEOUT_SECONDS or timeout_seconds > MAX_STEP_TIMEOUT_SECONDS:
        raise ComposeFailure(
            "selection",
            f"Step timeout {timeout_seconds} outside safe bounds [{MIN_STEP_TIMEOUT_SECONDS}, {MAX_STEP_TIMEOUT_SECONDS}]",
            operation="run_recipe",
        )
    return timeout_seconds

StepExecutor = Callable[[Path, list[str], Path, dict[str, str], int], tuple[int, str, str]]


def _receipt_checksum(core_body: dict[str, Any]) -> str:
    return "compb:" + sha256_hex(canonical_json(core_body))


def _run_subprocess_step(
    cli_path: Path,
    cmd_args: list[str],
    workdir: Path,
    env: dict[str, str],
    timeout_seconds: int,
    *,
    stdin_text: str | None = None,
) -> tuple[int, str, str]:
    bounded_timeout = validate_step_timeout(timeout_seconds)
    try:
        proc = subprocess.run(
            [sys.executable, str(cli_path), *cmd_args],
            cwd=workdir,
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=bounded_timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        raise ComposeFailure("io", f"Step CLI {cli_path.name} timed out after {timeout_seconds}s", operation="run_recipe") from exc


def invoke_harness_cli(
    workspace_root: str | Path,
    harness_name: str,
    cmd_args: Sequence[str],
    *,
    cli_path: Path | None = None,
    catalog: dict[str, Any] | None = None,
    budgets: Budgets | None = None,
    settings: SettingsRegistry | None = None,
    env_policy: dict[str, Any] | None = None,
    executor: StepExecutor | None = None,
    stdin_text: str | None = None,
    operation: str = "invoke_harness_cli",
    label: str | None = None,
) -> Any:
    """Resolve one harness CLI, build sanitized env, enforce timeout bounds, and parse JSON stdout."""
    root = Path(workspace_root).resolve()
    b = SettingsRegistry.coerce_policy(settings, budgets=budgets).budgets
    bounded_timeout = validate_step_timeout(b.step_timeout_seconds)
    resolved_cli = Path(cli_path).resolve() if cli_path is not None else resolve_harness_cli(root, harness_name, catalog=catalog)
    clean_hname = harness_name.strip()
    if (
        not clean_hname
        or not clean_hname.startswith("harness-")
        or clean_hname in {".", ".."}
        or "/" in clean_hname
        or "\\" in clean_hname
        or ".." in clean_hname
        or "\x00" in clean_hname
        or Path(clean_hname).is_absolute()
    ):
        raise ComposeFailure("access", f"Invalid harness name {harness_name!r}", operation=operation)
    raw_hdir = root / clean_hname
    if raw_hdir.is_symlink():
        raise ComposeFailure("access", f"Harness directory must not be a symlink: {clean_hname!r}", operation=operation, path=raw_hdir)
    hdir = raw_hdir.resolve()
    if hdir.parent != root or not hdir.is_dir():
        raise ComposeFailure("access", f"Harness directory missing or outside workspace root: {clean_hname!r}", operation=operation, path=hdir)
    if not resolved_cli.is_relative_to(hdir):
        raise ComposeFailure("access", f"CLI entrypoint {resolved_cli} escapes harness root {hdir}", operation=operation, path=resolved_cli)
    workdir = hdir
    env = build_subprocess_env(root, env_policy)
    args_list = [str(a) for a in cmd_args]
    if executor is not None:
        returncode, stdout_raw, stderr_raw = executor(resolved_cli, args_list, workdir, env, bounded_timeout)
    else:
        returncode, stdout_raw, stderr_raw = _run_subprocess_step(
            resolved_cli,
            args_list,
            workdir,
            env,
            bounded_timeout,
            stdin_text=stdin_text,
        )
    if returncode != 0:
        err_tail = (stderr_raw or stdout_raw or "").strip()[-800:]
        raise ComposeFailure("io", f"{resolved_cli.name} exited {returncode}: {err_tail}", operation=operation)
    return parse_json_stdout(stdout_raw, label=label or harness_name, operation=operation)


def validate_recipe(
    recipe: dict[str, Any],
    catalog: dict[str, Any],
    *,
    strict_effects: bool = False,
    surface: str = "prod",
) -> dict[str, Any]:
    """Validate step references, port compatibility, declared effects, and DAG acyclicity via Kahn's sort."""
    try:
        strict_val = require_exact_bool(strict_effects, field="strict_effects")
        surf = validate_surface(surface)
    except BloodEffectsFailure as exc:
        raise map_blood_failure_to_compose(exc, operation="validate_recipe") from exc
    if not isinstance(recipe, dict) or recipe.get("schema") != RECIPE_SCHEMA:
        raise ComposeFailure("malformed", f"Recipe must have schema={RECIPE_SCHEMA!r}", operation="validate_recipe")

    steps = recipe.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ComposeFailure("selection", "Recipe requires a non-empty 'steps' list", operation="validate_recipe")

    harnesses = {h["harness"]: h for h in (catalog.get("harnesses") or [])}
    by_id: dict[str, dict[str, Any]] = {}
    for st in steps:
        if not isinstance(st, dict) or not st.get("id") or not st.get("harness"):
            raise ComposeFailure("malformed", "Every step requires 'id' and 'harness'", operation="validate_recipe")
        sid = str(st["id"])
        if not _SAFE_IDENT_RE.match(sid):
            raise ComposeFailure("access", f"Unsafe step id {sid!r}; only [A-Za-z0-9_-]+ allowed", operation="validate_recipe")
        if sid in by_id:
            raise ComposeFailure("conflict", f"Duplicate step id {sid!r}", operation="validate_recipe")
        hname = str(st["harness"])
        if not _SAFE_IDENT_RE.match(hname) and (
            hname in {".", ".."} or "/" in hname or "\\" in hname or ".." in hname or "\x00" in hname or Path(hname).is_absolute()
        ):
            raise ComposeFailure("access", f"Unsafe harness name {hname!r} in step {sid!r}", operation="validate_recipe")
        if hname not in harnesses:
            raise ComposeFailure("selection", f"Unknown harness {hname!r} in step {sid!r}", operation="validate_recipe")
        extract_map = st.get("extract")
        if extract_map is not None:
            if not isinstance(extract_map, dict):
                raise ComposeFailure("malformed", f"Step {sid!r} 'extract' must be an object", operation="validate_recipe")
            for ext_key in extract_map:
                if not _SAFE_IDENT_RE.match(str(ext_key)):
                    raise ComposeFailure("access", f"Unsafe extract key {ext_key!r} in step {sid!r}", operation="validate_recipe")
        stdout_port = str(st.get("stdout_port") or "json/any")
        if stdout_port != "json/any" and stdout_port not in harnesses[hname]["produces"]:
            raise ComposeFailure(
                "conflict",
                f"Harness {hname!r} does not declare stdout_port {stdout_port!r} in produces",
                operation="validate_recipe",
            )
        by_id[sid] = st

    adj: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {sid: 0 for sid in by_id}
    edges: list[dict[str, str]] = []

    for sid, st in by_id.items():
        dst_harness = harnesses[str(st["harness"])]
        args = [] if st.get("args") is None else st["args"]
        if not isinstance(args, list):
            raise ComposeFailure("malformed", f"Step {sid!r} 'args' must be a list", operation="validate_recipe")

        explicit_inputs = {} if st.get("inputs") is None else st["inputs"]
        if not isinstance(explicit_inputs, dict):
            raise ComposeFailure("malformed", f"Step {sid!r} 'inputs' must be an object", operation="validate_recipe")

        deps: set[str] = set()
        for arg in args:
            for src_id, out_name in _REF_RE.findall(str(arg)):
                if src_id not in by_id:
                    raise ComposeFailure("selection", f"Step {sid!r} references unknown upstream step {src_id!r}", operation="validate_recipe")
                if src_id == sid:
                    raise ComposeFailure("conflict", f"Self-cycle detected in step {sid!r}", operation="validate_recipe")
                src_step = by_id[src_id]
                src_extract = src_step.get("extract") or {}
                if out_name == "stdout":
                    src_port = str(src_step.get("stdout_port") or "json/any")
                elif out_name in src_extract:
                    src_port = str(src_extract[out_name].get("port") or "json/any")
                else:
                    raise ComposeFailure("selection", f"Step {sid!r} references missing output {out_name!r} on step {src_id!r}", operation="validate_recipe")

                typed_consumes = [p for p in dst_harness["consumes"] if p != "json/any"]
                candidate_ports = (
                    dst_harness["consumes"]
                    if src_step["harness"] == st["harness"] or not typed_consumes
                    else typed_consumes
                )
                if not any(ports_compatible(src_port, dst_port) for dst_port in candidate_ports):
                    raise ComposeFailure(
                        "conflict",
                        f"Incompatible port {src_port!r} from {src_id}.{out_name} to {dst_harness['harness']}",
                        operation="validate_recipe",
                    )
                deps.add(src_id)
                edges.append({"from_step": src_id, "output": out_name, "to_step": sid, "port": src_port})

        for alias, spec in explicit_inputs.items():
            if not isinstance(spec, dict) or "." not in str(spec.get("from") or ""):
                raise ComposeFailure("malformed", f"Input {alias!r} in step {sid!r} requires 'from: <step>.<out>'", operation="validate_recipe")
            src_id, out_name = str(spec["from"]).split(".", 1)
            if src_id not in by_id:
                raise ComposeFailure("selection", f"Input {alias!r} references unknown step {src_id!r}", operation="validate_recipe")
            req_port = str(spec.get("port") or "json/any")
            src_step = by_id[src_id]
            src_extract = src_step.get("extract") or {}
            src_port = str(src_step.get("stdout_port") or "json/any") if out_name == "stdout" else str((src_extract.get(out_name) or {}).get("port") or "")
            if not src_port or not ports_compatible(src_port, req_port):
                raise ComposeFailure("conflict", f"Port mismatch on input {alias!r}: {src_port!r} != {req_port!r}", operation="validate_recipe")
            typed_consumes = [p for p in dst_harness["consumes"] if p != "json/any"]
            candidate_ports = (
                dst_harness["consumes"]
                if src_step["harness"] == st["harness"] or not typed_consumes
                else typed_consumes
            )
            if not any(ports_compatible(req_port, dst_port) for dst_port in candidate_ports):
                raise ComposeFailure(
                    "conflict",
                    f"Input {alias!r} port {req_port!r} incompatible with {dst_harness['harness']} consumes",
                    operation="validate_recipe",
                )
            if src_id not in deps:
                deps.add(src_id)
                edges.append({"from_step": src_id, "output": out_name, "to_step": sid, "port": src_port})

        for up in sorted(deps):
            adj[up].append(sid)
            indegree[sid] += 1

    step_order_rank = {str(st["id"]): idx for idx, st in enumerate(steps)}
    ready: deque[str] = deque(sorted((sid for sid, deg in indegree.items() if deg == 0), key=lambda s: step_order_rank[s]))
    order: list[str] = []
    indeg = dict(indegree)
    while ready:
        u = ready.popleft()
        order.append(u)
        newly_ready: list[str] = []
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                newly_ready.append(v)
        for v in sorted(newly_ready, key=lambda s: step_order_rank[s]):
            ready.append(v)

    if len(order) != len(by_id):
        raise ComposeFailure("conflict", "Cycle detected in composition recipe steps", operation="validate_recipe")

    # Every non-terminal step must have at least one downstream consumer.
    # A multi-step DAG with >1 sink is rejected unless the extra sink(s) opt in with "terminal": true.
    sinks = [sid for sid in order if not adj[sid]]
    if len(sinks) > 1:
        unmarked_sinks = []
        for sid in sinks:
            raw_term = by_id[sid].get("terminal")
            if raw_term is not None:
                is_term = parse_strict_bool(raw_term, default=False, field="terminal")
            else:
                is_term = False
            if not is_term:
                unmarked_sinks.append(sid)
        if unmarked_sinks:
            raise ComposeFailure(
                "conflict",
                f"Unconsumed dead-end step(s) in recipe DAG: {', '.join(unmarked_sinks)} (connect to a downstream step or set 'terminal': true)",
                operation="validate_recipe",
            )

    try:
        effects_audit = check_recipe_effects(recipe, strict=strict_val, surface=surf)
    except BloodEffectsFailure as exc:
        raise map_blood_failure_to_compose(exc, operation="validate_recipe") from exc

    return {
        "valid": True,
        "recipe_id": str(recipe.get("recipe_id") or "recipe-unnamed"),
        "step_count": len(order),
        "execution_order": order,
        "edges": edges,
        "terminal_steps": sinks,
        "effects_audit": effects_audit,
    }


_TEXT_EXTS = frozenset({".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".py", ".yaml", ".yml", ".har", ".dialog"})
_SKIP_TREE_DIRS = frozenset({".git", "__pycache__", ".venv", "node_modules"})


def _file_sha256(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in _TEXT_EXTS:
        raw = raw.replace(b"\r\n", b"\n")
    return sha256_hex(raw)


def _dir_tree_sha256(dir_path: Path) -> str:
    """Deterministic SHA-256 over sorted relative POSIX file paths and per-file digests.

    Empty subdirectories are excluded (file-content tree digest only).
    """
    entries: list[list[str]] = []
    for fp in sorted(dir_path.rglob("*")):
        if any(part in _SKIP_TREE_DIRS for part in fp.relative_to(dir_path).parts):
            continue
        if not fp.is_file():
            continue
        entries.append([fp.relative_to(dir_path).as_posix(), _file_sha256(fp)])
    entries.sort(key=lambda pair: pair[0])
    return sha256_hex(canonical_json(entries))


def _load_connections_map(root: Path, *, connections_path: str | Path | None = None) -> tuple[dict[str, dict[str, Any]], dict[str, Path]]:
    conn_file = Path(connections_path) if connections_path is not None else (root / "connections.json")
    if not conn_file.is_file():
        return {}, {}
    doc = bounded_read_json(conn_file, 2 * 1024 * 1024, operation="load_connections")
    if not isinstance(doc, dict) or doc.get("schema") != "portal_core.connections/1":
        raise ComposeFailure("malformed", f"Invalid connections.json schema in {conn_file}", operation="load_connections")
    from .counts_parity import verify_connections_header_parity

    hdr_errs = verify_connections_header_parity(doc, label=str(conn_file))
    if hdr_errs:
        raise ComposeFailure("malformed", "; ".join(hdr_errs), operation="load_connections")
    conns: dict[str, dict[str, Any]] = {}
    for entry in doc.get("connections") or []:
        if isinstance(entry, dict) and entry.get("name"):
            name = str(entry["name"])
            conns[f"conn:{name}"] = entry
    roots_map: dict[str, Path] = {}
    for ritem in doc.get("roots") or []:
        if isinstance(ritem, dict) and ritem.get("root_id") and ritem.get("path"):
            roots_map[str(ritem["root_id"])] = Path(os.path.realpath(str(ritem["path"])))
    return conns, roots_map


def _resolve_args(
    raw_args: list[Any],
    outputs: dict[str, dict[str, Path]],
    run_dir: Path,
    *,
    root: Path | None = None,
    hdir: Path | None = None,
    conns_map: dict[str, dict[str, Any]] | None = None,
    roots_map: dict[str, Path] | None = None,
    step_conns: list[dict[str, Any]] | None = None,
    step_ext_roots: dict[str, Path] | None = None,
) -> list[str]:
    resolved: list[str] = []
    for item in raw_args:
        text = str(item).replace("${run_dir}", str(run_dir))

        def _sub(match: re.Match[str]) -> str:
            src_id, out_name = match.group(1), match.group(2)
            return str(outputs[src_id][out_name])

        text = _REF_RE.sub(_sub, text)
        if text.startswith("conn:"):
            if conns_map is None or text not in conns_map or root is None:
                raise ComposeFailure("selection", f"Unbound connection reference: {text}", operation="run_recipe")
            entry = conns_map[text]
            if entry.get("kind") == "mcp_gateway":
                raise ComposeFailure(
                    "selection",
                    f"External MCP gateway connection {text} is not a local file path; access it via portal-hub MCP tools",
                    operation="run_recipe",
                )
            rel_path = str(entry.get("path") or "").strip()
            rid = str(entry["root_id"]) if entry.get("root_id") else None
            if rid is not None:
                if roots_map is None or rid not in roots_map:
                    raise ComposeFailure("selection", f"Declared external root {rid!r} missing for {text}", operation="run_recipe")
                base_root = roots_map[rid]
            else:
                base_root = Path(os.path.realpath(str(root)))
            cand_raw = Path(rel_path)
            target = Path(os.path.realpath(str(cand_raw if cand_raw.is_absolute() else (base_root / cand_raw))))
            assert_confined_path(target, allowed_root=base_root, operation="run_recipe")
            if not target.exists():
                raise ComposeFailure("selection", f"Bound connection target missing: {text} -> {rel_path}", operation="run_recipe")
            if target.is_file():
                actual_sha: str | None = _file_sha256(target)
                dir_hashes: dict[str, str] | None = None
            else:
                actual_sha = _dir_tree_sha256(target)
                dir_hashes = {
                    fp.relative_to(target).as_posix(): _file_sha256(fp)
                    for fp in sorted(target.rglob("*"))
                    if fp.is_file() and not any(part in _SKIP_TREE_DIRS for part in fp.relative_to(target).parts)
                }
            expected_sha = entry.get("expected_sha256")
            if expected_sha and actual_sha != expected_sha:
                raise ComposeFailure("integrity", f"SHA-256 mismatch for {text}", operation="run_recipe")
            conn_rec: dict[str, Any] = {"ref": text, "root_id": rid, "path": rel_path, "sha256": actual_sha}
            if dir_hashes is not None:
                conn_rec["file_hashes"] = dir_hashes
            if step_conns is not None:
                step_conns.append(conn_rec)
            if hdir is not None and target.is_relative_to(hdir):
                text = target.relative_to(hdir).as_posix()
            else:
                text = str(target)
            if rid is not None and step_ext_roots is not None:
                step_ext_roots[text] = base_root
        resolved.append(text)
    return resolved


def parse_step_stdout_json(stdout_raw: str, *, step_id: str) -> Any:
    """Parse canonical JSON stdout, salvaging leading log chatter or markdown fences deterministically."""
    return parse_json_stdout(stdout_raw, label=step_id, operation="run_recipe")


_parse_step_stdout_json = parse_step_stdout_json


def _materialize_step_outputs(
    sid: str,
    step: dict[str, Any],
    stdout_payload: Any,
    work_dir: Path,
) -> tuple[dict[str, Path], dict[str, Any]]:
    step_out_dir = work_dir / sid
    step_out_dir.mkdir(parents=True, exist_ok=True)
    stdout_file = step_out_dir / "stdout.json"
    stdout_file.write_text(json.dumps(stdout_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stdout_port = str(step.get("stdout_port") or "json/any")
    stdout_meta = verify_artifact_schema(stdout_payload, stdout_port, source_label=f"{sid}:stdout")
    stdout_meta["path"] = f"{sid}/stdout.json"
    outputs_meta: dict[str, Any] = {"stdout": stdout_meta}
    paths: dict[str, Path] = {"stdout": stdout_file}

    for ext_name, ext_spec in (step.get("extract") or {}).items():
        ext_val = extract_port_payload(stdout_payload, str(ext_spec["path"]))
        ext_port = str(ext_spec.get("port") or "json/any")
        ext_file = step_out_dir / f"{ext_name}.json"
        ext_file.write_text(json.dumps(ext_val, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths[ext_name] = ext_file
        ext_meta = verify_artifact_schema(ext_val, ext_port, source_label=f"{sid}:{ext_name}")
        ext_meta["path"] = f"{sid}/{ext_name}.json"
        outputs_meta[ext_name] = ext_meta

    return paths, outputs_meta


def _collect_action_proposals_for_step(
    st: dict[str, Any],
    steps_by_id: dict[str, dict[str, Any]],
    materialized: dict[str, dict[str, Path]],
    max_bytes: int,
) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []
    seen_paths: set[Path] = set()
    for _alias, spec in (st.get("inputs") or {}).items():
        if isinstance(spec, dict) and spec.get("port") == "action_proposal/1" and "." in str(spec.get("from") or ""):
            src_id, out_name = str(spec["from"]).split(".", 1)
            art_path = (materialized.get(src_id) or {}).get(out_name)
            if art_path is not None and art_path not in seen_paths:
                seen_paths.add(art_path)
                val = bounded_read_json(art_path, max_bytes, operation="approval_gate_read")
                if isinstance(val, dict):
                    proposals.append(val)
    for arg in st.get("args") or ():
        for src_id, out_name in _REF_RE.findall(str(arg)):
            src_step = steps_by_id.get(src_id) or {}
            port = (
                str(src_step.get("stdout_port") or "json/any")
                if out_name == "stdout"
                else str(((src_step.get("extract") or {}).get(out_name) or {}).get("port") or "json/any")
            )
            if port == "action_proposal/1":
                art_path = (materialized.get(src_id) or {}).get(out_name)
                if art_path is not None and art_path not in seen_paths:
                    seen_paths.add(art_path)
                    val = bounded_read_json(art_path, max_bytes, operation="approval_gate_read")
                    if isinstance(val, dict):
                        proposals.append(val)
    if isinstance(st.get("action_call"), dict):
        proposals.append(dict(st["action_call"]))
    return proposals


def run_recipe(
    recipe_path: Mapping[str, Any] | str | Path,
    *,
    workspace_root: str | Path,
    run_dir: str | Path | None = None,
    dry_run: bool = False,
    budgets: Budgets | None = None,
    settings: SettingsRegistry | None = None,
    catalog: dict[str, Any] | None = None,
    executor: StepExecutor | None = None,
    env_policy: dict[str, Any] | None = None,
    hooks_config: dict[str, Any] | None = None,
    hooks_trusted_origin: str | None = None,
    trace_dir: str | Path | None = None,
    approval_store: Any | None = None,
    connections_path: str | Path | None = None,
    strict_effects: bool = False,
    surface: str = "prod",
    provide_handlers: Mapping[str, Any] | None = None,
    property_gate: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and execute a multi-harness recipe (mapping or JSON path) via isolated subprocess or injected executor."""
    try:
        strict_val = require_exact_bool(strict_effects, field="strict_effects")
        surf = validate_surface(surface)
        if executor is not None and is_fake_callable(executor, field="executor.__blood_fake__") and surf == "prod":
            raise BloodEffectsFailure(
                "fake_leak_to_prod",
                "Fake executor callable cannot leak onto surface='prod' (run_recipe)",
                field="executor",
            )
        assert_no_fake_on_prod(provide_handlers, surface=surf, context="run_recipe")
    except BloodEffectsFailure as exc:
        raise map_blood_failure_to_compose(exc, operation="run_recipe") from exc
    b = SettingsRegistry.coerce_policy(settings, budgets=budgets).budgets
    root = Path(workspace_root).resolve()
    if isinstance(recipe_path, Mapping):
        recipe = dict(recipe_path)
    else:
        rpath = assert_confined_path(Path(recipe_path).resolve(), operation="run_recipe")
        recipe = bounded_read_json(rpath, b.max_bytes, operation="run_recipe")
    cat = catalog if catalog is not None else build_catalog(root)
    plan = validate_recipe(recipe, cat, strict_effects=strict_val, surface=surf)
    try:
        effects_audit = check_recipe_effects(
            recipe,
            strict=strict_val,
            surface=surf,
            hooks_active=bool(hooks_config),
        )
    except BloodEffectsFailure as exc:
        raise map_blood_failure_to_compose(exc, operation="run_recipe") from exc

    if len(plan["execution_order"]) > b.max_steps:
        raise ComposeFailure("truncated", f"Recipe steps {len(plan['execution_order'])} exceed budget {b.max_steps}", operation="run_recipe")

    if dry_run:
        return {"schema": RECEIPT_SCHEMA, "dry_run": True, "plan": plan}

    work_dir = Path(run_dir) if run_dir is not None else Path(tempfile.mkdtemp(prefix="compose_run_"))
    work_dir = assert_confined_path(work_dir, operation="run_recipe")
    work_dir.mkdir(parents=True, exist_ok=True)

    run_step = executor or _run_subprocess_step
    harnesses = {h["harness"]: h for h in cat["harnesses"]}
    steps_by_id = {str(st["id"]): st for st in recipe["steps"]}
    materialized: dict[str, dict[str, Path]] = {}
    step_records: list[dict[str, Any]] = []

    env = build_subprocess_env(root, env_policy)
    tracer = ComposeCallTrace(trace_dir, work_dir=work_dir) if trace_dir is not None else None
    trace_history: list[dict[str, Any]] = []

    run_lifecycle_hooks(
        "on_recipe_start",
        {"recipe_id": plan["recipe_id"], "run_dir": str(work_dir)},
        hooks_config,
        cwd=root,
        blocking=False,
        env=env,
        trusted_origin=hooks_trusted_origin,
    )

    conns_map, roots_map = _load_connections_map(root, connections_path=connections_path)
    for sid in plan["execution_order"]:
        st = steps_by_id[sid]
        hmeta = harnesses[str(st["harness"])]
        hname = str(hmeta["harness"]).strip()
        if (
            not hname
            or not hname.startswith("harness-")
            or hname in {".", ".."}
            or "/" in hname
            or "\\" in hname
            or ".." in hname
            or "\x00" in hname
            or Path(hname).is_absolute()
        ):
            raise ComposeFailure("access", f"Unsafe harness name {hname!r} in catalog", operation="run_recipe")
        raw_hdir = root / hname
        if raw_hdir.is_symlink():
            raise ComposeFailure("access", f"Harness directory must not be a symlink: {hname!r}", operation="run_recipe", path=raw_hdir)
        hdir = raw_hdir.resolve()
        if hdir.parent != root or not hdir.is_dir():
            raise ComposeFailure("access", f"Harness directory escapes workspace root {root}: {hname!r}", operation="run_recipe", path=hdir)
        cli_path = _resolve_contained_cli(hdir, str(hmeta["cli"]), operation="run_recipe", label=hname)
        step_conns: list[dict[str, Any]] = []
        step_ext_roots: dict[str, Path] = {}
        cmd_args = _resolve_args(
            list(st.get("args") or []),
            materialized,
            work_dir,
            root=root,
            hdir=hdir,
            conns_map=conns_map,
            roots_map=roots_map,
            step_conns=step_conns,
            step_ext_roots=step_ext_roots,
        )
        step_input_sha256s: dict[str, str] = {}
        for arg in cmd_args:
            if not arg.startswith("-") and ("/" in arg or "\\" in arg) and "://" not in arg and not arg.lstrip().startswith(("{", "[")):
                cand = Path(arg)
                resolved_cand = Path(os.path.realpath(str(cand if cand.is_absolute() else (hdir / cand))))
                if arg in step_ext_roots:
                    allowed: Path | None = step_ext_roots[arg]
                elif cand.is_absolute() and resolved_cand.is_relative_to(work_dir):
                    allowed = None
                else:
                    allowed = root
                assert_confined_path(resolved_cand, allowed_root=allowed, operation="run_recipe")
                if resolved_cand.is_file() and not resolved_cand.is_relative_to(work_dir):
                    step_input_sha256s[arg] = _file_sha256(resolved_cand)

        if approval_store is not None:
            requires_app = parse_strict_bool(st.get("requires_approval"), default=False, field="requires_approval")
            is_policy_eval_only = (
                hmeta["harness"] == "harness-portal-hub"
                and bool(cmd_args)
                and cmd_args[0] == "eval-action"
                and not requires_app
            )
            proposals = _collect_action_proposals_for_step(st, steps_by_id, materialized, b.max_bytes)
            if requires_app and not proposals:
                raise ComposeFailure(
                    "access",
                    f"Step {sid!r} requires human approval but provides no action_proposal/1 or action_call",
                    operation="run_recipe",
                )
            if not is_policy_eval_only:
                for prop in proposals:
                    gate = approval_store.check_action_gate(prop)
                    if not gate.get("allowed"):
                        reasons = "; ".join(str(r) for r in (gate.get("reasons") or ())) or "human approval required"
                        raise ComposeFailure(
                            "access",
                            f"Step {sid!r} blocked by ApprovalStore ({gate.get('decision')}): {reasons}",
                            operation="run_recipe",
                        )

        block_reason = run_lifecycle_hooks(
            "pre_step",
            {"recipe_id": plan["recipe_id"], "step_id": sid, "harness": hmeta["harness"], "args": cmd_args},
            hooks_config,
            cwd=hdir,
            blocking=True,
            env=env,
            trusted_origin=hooks_trusted_origin,
        )
        if block_reason:
            raise ComposeFailure("selection", f"Lifecycle hook blocked step {sid!r}: {block_reason}", operation="run_recipe")

        bounded_timeout = validate_step_timeout(b.step_timeout_seconds)
        t0 = time.monotonic()
        returncode, stdout_raw, stderr_raw = run_step(cli_path, cmd_args, hdir, env, bounded_timeout)
        duration_ms = round((time.monotonic() - t0) * 1000, 2)
        run_lifecycle_hooks(
            "post_step",
            {"recipe_id": plan["recipe_id"], "step_id": sid, "harness": hmeta["harness"], "returncode": returncode, "duration_ms": duration_ms},
            hooks_config,
            cwd=hdir,
            blocking=False,
            env=env,
            trusted_origin=hooks_trusted_origin,
        )

        if returncode != 0:
            err_tail = (stderr_raw or stdout_raw or "").strip()[-800:]
            raise ComposeFailure("io", f"Step {sid!r} ({hmeta['harness']}) exited {returncode}: {err_tail}", operation="run_recipe")

        stdout_payload = parse_step_stdout_json(stdout_raw, step_id=sid)

        paths, step_outputs_meta = _materialize_step_outputs(sid, st, stdout_payload, work_dir)
        step_dir = work_dir / sid
        if stderr_raw and stderr_raw.strip():
            (step_dir / "stderr.log").write_text(stderr_raw, encoding="utf-8")
        (step_dir / "step_meta.json").write_text(
            json.dumps(
                {
                    "id": sid,
                    "harness": hmeta["harness"],
                    "args": cmd_args,
                    "returncode": returncode,
                    "duration_ms": duration_ms,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        materialized[sid] = paths
        if tracer is not None:
            trace_history.append({"step_id": sid, "harness": hmeta["harness"], "outputs": step_outputs_meta})
            tracer.record_step_call(
                step_id=sid,
                harness=hmeta["harness"],
                args=cmd_args,
                outputs=stdout_payload,
                history_items=trace_history,
            )
        step_records.append({
            "id": sid,
            "harness": hmeta["harness"],
            "cli": hmeta["cli"],
            "args": cmd_args,
            "input_sha256s": step_input_sha256s,
            "connections_used": step_conns,
            "returncode": returncode,
            "duration_ms": duration_ms,
            "outputs": step_outputs_meta,
        })

    all_conns_used = sorted({c["ref"] for sr in step_records for c in (sr.get("connections_used") or [])})
    all_roots_used = sorted({str(c["root_id"]) for sr in step_records for c in (sr.get("connections_used") or []) if c.get("root_id")})
    core_body = {
        "schema": RECEIPT_SCHEMA,
        "recipe_id": plan["recipe_id"],
        "recipe_sha256": recipe_content_sha256(recipe),
        "catalog_sha256": cat["catalog_sha256"],
        "connections_used": all_conns_used,
        "roots_used": all_roots_used,
        "created_at_utc": utc_now_iso(),
        "step_count": len(step_records),
        "edges": plan["edges"],
        "steps": step_records,
    }
    if effects_audit["any_declared"] or strict_val or surf == "test" or provide_handlers is not None:
        core_body["effects_surface"] = surf
        core_body["effects_audit"] = effects_audit
        if provide_handlers is not None:
            fake_svcs = sorted(
                str(svc)
                for svc, raw in provide_handlers.items()
                if coerce_service_handler(str(svc), raw).effective_is_fake
            )
            core_body["effects_boundary"] = {
                "surface": surf,
                "provided_services": sorted(str(svc) for svc in provide_handlers),
                "used_fakes": bool(fake_svcs),
                "fake_services": fake_svcs,
                "prod_eligible": surf == "prod" and not fake_svcs,
            }
    if property_gate is not None:
        try:
            pg_res = evaluate_property_gate(property_gate)
        except BloodEffectsFailure as exc:
            raise map_blood_failure_to_compose(exc, operation="run_recipe") from exc
        core_body["property_gate"] = {
            "property_count": pg_res["property_count"],
            "gate_passed": pg_res["gate_passed"],
            "failed_property_ids": list(pg_res["failed_property_ids"]),
            "replay_token_ids": list(pg_res["replay_token_ids"]),
            "replay_token_digests": dict(pg_res["replay_token_digests"]),
        }
    receipt = {**core_body, "receipt_id": _receipt_checksum(core_body)}
    if run_dir is not None:
        atomic_write_json(work_dir / "receipt.json", receipt)
    run_lifecycle_hooks(
        "post_recipe",
        {"recipe_id": plan["recipe_id"], "receipt_id": receipt["receipt_id"], "step_count": len(step_records)},
        hooks_config,
        cwd=root,
        blocking=False,
        env=env,
        trusted_origin=hooks_trusted_origin,
    )
    return receipt


def inspect_receipt(
    receipt: dict[str, Any],
    *,
    verify: bool = True,
    run_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Verify receipt checksum integrity, structure, and optional on-disk step artifacts."""
    if not isinstance(receipt, dict) or receipt.get("schema") != RECEIPT_SCHEMA:
        raise ComposeFailure("malformed", f"Not a {RECEIPT_SCHEMA} payload", operation="inspect_receipt")
    if verify:
        for req_str in ("recipe_id", "catalog_sha256"):
            val = receipt.get(req_str)
            if not isinstance(val, str) or not val.strip():
                raise ComposeFailure("malformed", f"Receipt missing required field {req_str!r}", operation="inspect_receipt")
        steps = receipt.get("steps")
        edges = receipt.get("edges")
        step_count = receipt.get("step_count")
        if not isinstance(steps, list) or not isinstance(edges, list) or isinstance(step_count, bool) or not isinstance(step_count, int):
            raise ComposeFailure("malformed", "Receipt missing valid steps/edges/step_count", operation="inspect_receipt")
        if step_count != len(steps):
            raise ComposeFailure("integrity", f"Receipt step_count={step_count} != len(steps)={len(steps)}", operation="inspect_receipt", integrity_check="step_count")
        for st in steps:
            if not isinstance(st, dict) or st.get("returncode") != 0:
                raise ComposeFailure("integrity", "Receipt contains non-zero or malformed step execution", operation="inspect_receipt", integrity_check="returncode")
        expected = _receipt_checksum({k: v for k, v in receipt.items() if k != "receipt_id"})
        if receipt.get("receipt_id") != expected:
            raise ComposeFailure("integrity", "Composition receipt checksum mismatch", operation="inspect_receipt", integrity_check="receipt_id")

    artifacts_verified = False
    if verify and run_dir is not None:
        base_dir = Path(run_dir).resolve()
        max_bytes = Budgets().max_bytes
        for st in receipt.get("steps") or []:
            outputs = st.get("outputs") if isinstance(st, dict) else None
            if not isinstance(outputs, dict):
                continue
            for out_name, out_meta in outputs.items():
                if not isinstance(out_meta, dict):
                    continue
                rel_path = out_meta.get("path")
                exp_sha = out_meta.get("sha256")
                if not rel_path or not exp_sha:
                    continue
                art_path = assert_confined_path(base_dir / str(rel_path), allowed_root=base_dir, operation="inspect_receipt")
                payload = bounded_read_json(art_path, max_bytes, operation="inspect_receipt")
                actual_sha = sha256_hex(canonical_json(payload))
                if actual_sha != exp_sha:
                    raise ComposeFailure(
                        "integrity",
                        f"Step artifact checksum mismatch for {st.get('id')}.{out_name} ({rel_path})",
                        operation="inspect_receipt",
                        path=art_path,
                        integrity_check="artifact_sha256",
                    )
        artifacts_verified = True

    return {
        "schema": RECEIPT_SCHEMA,
        "receipt_id": receipt.get("receipt_id"),
        "recipe_id": receipt.get("recipe_id"),
        "step_count": receipt.get("step_count"),
        "harnesses": [s.get("harness") for s in (receipt.get("steps") or [])],
        "edge_count": len(receipt.get("edges") or []),
        "verified": verify,
        "integrity_kind": "unkeyed_sha256_checksum",
        "artifacts_verified": artifacts_verified,
        "verification_scope": "full_artifacts" if artifacts_verified else "receipt_only",
        "recipe_sha256": receipt.get("recipe_sha256"),
        "connections_used": receipt.get("connections_used") or [],
    }


def _extract_receipt_ports(receipt: dict[str, Any]) -> list[str]:
    ports: set[str] = set()
    for step in receipt.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for out_meta in (step.get("outputs") or {}).values():
            if isinstance(out_meta, dict) and out_meta.get("port"):
                ports.add(str(out_meta["port"]))
    return sorted(ports)


def execute_and_record(
    recipe_source: Mapping[str, Any] | str | Path,
    *,
    workspace_root: str | Path,
    run_dir: str | Path | None = None,
    dry_run: bool = False,
    budgets: Budgets | None = None,
    settings: SettingsRegistry | None = None,
    catalog: dict[str, Any] | None = None,
    executor: StepExecutor | None = None,
    env_policy: dict[str, Any] | None = None,
    hooks_config: dict[str, Any] | None = None,
    trace_dir: str | Path | None = None,
    record_memory: bool = False,
    memory_file: str | Path | None = None,
    memory_query: str | None = None,
    memory_tags: Sequence[str] | None = None,
    approval_store: Any | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Execute a recipe (cleaning up ephemeral temp run dirs), verify its receipt, and optionally log to snap memory."""
    root = Path(workspace_root).resolve()
    b = SettingsRegistry.coerce_policy(settings, budgets=budgets).budgets
    if dry_run:
        receipt = run_recipe(
            recipe_source,
            workspace_root=root,
            run_dir=run_dir,
            dry_run=True,
            budgets=b,
            catalog=catalog,
            executor=executor,
            env_policy=env_policy,
            hooks_config=hooks_config,
            trace_dir=trace_dir,
            approval_store=approval_store,
        )
        return receipt, {"schema": RECEIPT_SCHEMA, "dry_run": True, "verified": False}

    if run_dir is not None:
        receipt = run_recipe(
            recipe_source,
            workspace_root=root,
            run_dir=run_dir,
            dry_run=False,
            budgets=b,
            catalog=catalog,
            executor=executor,
            env_policy=env_policy,
            hooks_config=hooks_config,
            trace_dir=trace_dir,
            approval_store=approval_store,
        )
        verified = inspect_receipt(receipt, verify=True, run_dir=run_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="compose_exec_") as tmpdir:
            temp_run = Path(tmpdir) / "run"
            receipt = run_recipe(
                recipe_source,
                workspace_root=root,
                run_dir=temp_run,
                dry_run=False,
                budgets=b,
                catalog=catalog,
                executor=executor,
                env_policy=env_policy,
                hooks_config=hooks_config,
                trace_dir=trace_dir,
                approval_store=approval_store,
            )
            verified = inspect_receipt(receipt, verify=True, run_dir=temp_run)
    if record_memory:
        chain = list(dict.fromkeys(str(s["harness"]) for s in (receipt.get("steps") or []) if isinstance(s, dict) and s.get("harness")))
        if chain:
            mem_target = Path(memory_file) if memory_file is not None else (root / "cards" / "snap_memory.json")
            query_text = memory_query
            if not query_text:
                if isinstance(recipe_source, Mapping):
                    query_text = str(recipe_source.get("description") or recipe_source.get("recipe_id") or receipt.get("recipe_id") or "")
                else:
                    loaded_rec = bounded_read_json(Path(recipe_source), b.max_bytes, operation="execute_and_record")
                    query_text = str(loaded_rec.get("description") or loaded_rec.get("recipe_id") or receipt.get("recipe_id") or Path(recipe_source).stem)
            tags = list(memory_tags) if memory_tags is not None else [str(receipt.get("recipe_id") or "recipe")]
            record_episode(
                mem_target,
                query=query_text,
                harness_chain=chain,
                ports_used=_extract_receipt_ports(receipt),
                tags=tags,
                outcome="ok",
                receipt_id=receipt.get("receipt_id"),
                recipe_id=receipt.get("recipe_id"),
                recipe_sha256=receipt.get("recipe_sha256"),
                budgets=b,
            )
    return receipt, verified


def build_dag_prefetch_plan(
    recipe: Mapping[str, Any],
    catalog: Mapping[str, Any],
    *,
    current_step_index: int = -1,
    lookahead_window: int = 1,
) -> list[dict[str, Any]]:
    """Build inert ``prefetch_staging.step/1`` lookahead specs from declared needs of next DAG step(s).

    Parses ``conn:`` references and declared ``inputs`` from validated recipe steps
    without executing any subprocess or widening confinement.
    """
    from .prefetch_staging import build_step_spec

    if isinstance(current_step_index, bool) or not isinstance(current_step_index, int):
        raise ComposeFailure("selection", "current_step_index must be a strict int", operation="build_dag_prefetch_plan")
    if isinstance(lookahead_window, bool) or not isinstance(lookahead_window, int) or lookahead_window < 1 or lookahead_window > 16:
        raise ComposeFailure("selection", "lookahead_window must be a strict int in [1, 16]", operation="build_dag_prefetch_plan")

    plan = validate_recipe(dict(recipe), dict(catalog))
    steps_by_id = {str(st["id"]): st for st in recipe["steps"]}
    order = list(plan["execution_order"])
    out: list[dict[str, Any]] = []
    for idx, sid in enumerate(order):
        st = steps_by_id[sid]
        needs_refs: list[str] = []
        for arg in st.get("args") or []:
            if isinstance(arg, str) and arg.startswith("conn:"):
                ref = arg.replace(":", "-")
                if ref not in needs_refs:
                    needs_refs.append(ref)
        for inp_val in (st.get("inputs") or {}).values():
            if isinstance(inp_val, Mapping) and isinstance(inp_val.get("from"), str):
                ref = "pipe-" + inp_val["from"].replace(".", "-")
                if ref not in needs_refs:
                    needs_refs.append(ref)
        is_next = (current_step_index < idx <= current_step_index + lookahead_window)
        out.append(
            build_step_spec(
                step_id=sid,
                step_index=idx,
                is_next_step=is_next,
                declared_needs=needs_refs,
                allowed_export_surface="internal_pipe",
                confinement_scope="workspace_read",
            )
        )
    return out
