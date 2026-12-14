"""Declarative DAG validator, dependency-injected executor, and receipt signer for ``_compose``."""

from __future__ import annotations

from collections import defaultdict, deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

from .call_trace import ComposeCallTrace
from .catalog import build_catalog
from .io_guard import (
    Budgets,
    ComposeFailure,
    assert_confined_path,
    bounded_read_json,
    canonical_json,
    sha256_hex,
    utc_now_iso,
)
from .ports import extract_port_payload, ports_compatible, verify_artifact_schema
from .shell_env import filter_env, run_lifecycle_hooks

RECIPE_SCHEMA = "compose_core.recipe/1"
RECEIPT_SCHEMA = "compose_core.receipt/1"
MIN_STEP_TIMEOUT_SECONDS = 1
MAX_STEP_TIMEOUT_SECONDS = 3600
_REF_RE = re.compile(r"\$\{steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_-]+)\}")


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
) -> tuple[int, str, str]:
    bounded_timeout = validate_step_timeout(timeout_seconds)
    try:
        proc = subprocess.run(
            [sys.executable, str(cli_path), *cmd_args],
            cwd=workdir,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=bounded_timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        raise ComposeFailure("io", f"Step CLI {cli_path.name} timed out after {timeout_seconds}s", operation="run_recipe") from exc


def validate_recipe(recipe: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """Validate step references, port compatibility, and DAG acyclicity via Kahn's sort."""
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
        if sid in by_id:
            raise ComposeFailure("conflict", f"Duplicate step id {sid!r}", operation="validate_recipe")
        hname = str(st["harness"])
        if hname not in harnesses:
            raise ComposeFailure("selection", f"Unknown harness {hname!r} in step {sid!r}", operation="validate_recipe")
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

    return {
        "valid": True,
        "recipe_id": str(recipe.get("recipe_id") or "recipe-unnamed"),
        "step_count": len(order),
        "execution_order": order,
        "edges": edges,
    }


def _resolve_args(raw_args: list[Any], outputs: dict[str, dict[str, Path]], run_dir: Path) -> list[str]:
    resolved: list[str] = []
    for item in raw_args:
        text = str(item).replace("${run_dir}", str(run_dir))

        def _sub(match: re.Match[str]) -> str:
            src_id, out_name = match.group(1), match.group(2)
            return str(outputs[src_id][out_name])

        resolved.append(_REF_RE.sub(_sub, text))
    return resolved


def _parse_step_stdout_json(stdout_raw: str, *, step_id: str) -> Any:
    """Parse canonical JSON stdout, salvaging leading log chatter or markdown fences deterministically."""
    text = stdout_raw.strip()
    if not text:
        raise ComposeFailure("malformed", f"Step {step_id!r} emitted empty stdout", operation="run_recipe")
    try:
        return json.loads(text)
    except Exception:
        pass
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        candidate = fence.group(1).strip()
        try:
            return json.loads(candidate)
        except Exception:
            pass
    for idx, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.loads(text[idx:])
            except Exception:
                continue
    raise ComposeFailure("malformed", f"Step {step_id!r} did not emit valid JSON on stdout", operation="run_recipe")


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
    outputs_meta: dict[str, Any] = {"stdout": verify_artifact_schema(stdout_payload, stdout_port, source_label=f"{sid}:stdout")}
    paths: dict[str, Path] = {"stdout": stdout_file}

    for ext_name, ext_spec in (step.get("extract") or {}).items():
        ext_val = extract_port_payload(stdout_payload, str(ext_spec["path"]))
        ext_port = str(ext_spec.get("port") or "json/any")
        ext_file = step_out_dir / f"{ext_name}.json"
        ext_file.write_text(json.dumps(ext_val, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths[ext_name] = ext_file
        outputs_meta[ext_name] = verify_artifact_schema(ext_val, ext_port, source_label=f"{sid}:{ext_name}")

    return paths, outputs_meta


def run_recipe(
    recipe_path: str | Path,
    *,
    workspace_root: str | Path,
    run_dir: str | Path | None = None,
    dry_run: bool = False,
    budgets: Budgets | None = None,
    catalog: dict[str, Any] | None = None,
    executor: StepExecutor | None = None,
    env_policy: dict[str, Any] | None = None,
    hooks_config: dict[str, Any] | None = None,
    trace_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate and execute a multi-harness recipe via isolated subprocess or injected executor."""
    b = budgets or Budgets()
    root = Path(workspace_root).resolve()
    rpath = Path(recipe_path).resolve()
    recipe = bounded_read_json(rpath, b.max_bytes, operation="run_recipe")
    cat = catalog if catalog is not None else build_catalog(root)
    plan = validate_recipe(recipe, cat)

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

    raw_env = dict(os.environ)
    raw_env["PYTHONIOENCODING"] = "utf-8"
    env = filter_env(raw_env, env_policy)
    tracer = ComposeCallTrace(trace_dir, work_dir=work_dir) if trace_dir is not None else None
    trace_history: list[dict[str, Any]] = []

    run_lifecycle_hooks("on_recipe_start", {"recipe_id": plan["recipe_id"], "run_dir": str(work_dir)}, hooks_config, cwd=root, blocking=False)

    for sid in plan["execution_order"]:
        st = steps_by_id[sid]
        hmeta = harnesses[str(st["harness"])]
        hdir = root / hmeta["harness"]
        cli_path = hdir / hmeta["cli"]
        cmd_args = _resolve_args(list(st.get("args") or []), materialized, work_dir)

        block_reason = run_lifecycle_hooks(
            "pre_step",
            {"recipe_id": plan["recipe_id"], "step_id": sid, "harness": hmeta["harness"], "args": cmd_args},
            hooks_config,
            cwd=hdir,
            blocking=True,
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
        )

        if returncode != 0:
            err_tail = (stderr_raw or stdout_raw or "").strip()[-800:]
            raise ComposeFailure("io", f"Step {sid!r} ({hmeta['harness']}) exited {returncode}: {err_tail}", operation="run_recipe")

        stdout_payload = _parse_step_stdout_json(stdout_raw, step_id=sid)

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
            "returncode": returncode,
            "duration_ms": duration_ms,
            "outputs": step_outputs_meta,
        })

    core_body = {
        "schema": RECEIPT_SCHEMA,
        "recipe_id": plan["recipe_id"],
        "catalog_sha256": cat["catalog_sha256"],
        "created_at_utc": utc_now_iso(),
        "step_count": len(step_records),
        "edges": plan["edges"],
        "steps": step_records,
    }
    receipt = {**core_body, "receipt_id": _receipt_checksum(core_body)}
    run_lifecycle_hooks(
        "post_recipe",
        {"recipe_id": plan["recipe_id"], "receipt_id": receipt["receipt_id"], "step_count": len(step_records)},
        hooks_config,
        cwd=root,
        blocking=False,
    )
    return receipt


def inspect_receipt(receipt: dict[str, Any], *, verify: bool = True) -> dict[str, Any]:
    """Verify receipt checksum integrity and return concise execution summary."""
    if not isinstance(receipt, dict) or receipt.get("schema") != RECEIPT_SCHEMA:
        raise ComposeFailure("malformed", f"Not a {RECEIPT_SCHEMA} payload", operation="inspect_receipt")
    if verify:
        expected = _receipt_checksum({k: v for k, v in receipt.items() if k != "receipt_id"})
        if receipt.get("receipt_id") != expected:
            raise ComposeFailure("integrity", "Composition receipt checksum mismatch", operation="inspect_receipt", integrity_check="receipt_id")
    return {
        "schema": RECEIPT_SCHEMA,
        "receipt_id": receipt.get("receipt_id"),
        "recipe_id": receipt.get("recipe_id"),
        "step_count": receipt.get("step_count"),
        "harnesses": [s.get("harness") for s in (receipt.get("steps") or [])],
        "edge_count": len(receipt.get("edges") or []),
        "verified": verify,
    }
