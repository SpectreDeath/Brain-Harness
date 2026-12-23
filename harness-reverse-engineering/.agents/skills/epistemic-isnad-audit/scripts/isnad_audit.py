# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Self-contained Epistemic Isnad Audit CLI.

Verifies factual claims against grounded workspace file paths, line ranges,
and SHA-256 checksums, and generates dark-mode HTML Lineage Briefs.
Stdlib + click + the harness-local `_tools/re_core` seam (no Prime dependency).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from re_core import html_brief as hb
from re_core.io_guard import (
    BudgetExceededError,
    Budgets,
    TargetFailure,
    bounded_read_bytes,
    configure_utf8_streams,
    guarded,
    sha256_file,
)

configure_utf8_streams()

_JSON_BLOCK_RX = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
_URI_LINE_RX = re.compile(r"#L(\d+)(?:-L?(\d+))?$")
_BUDGET = Budgets()


def _load_isnad_payload(input_file: Path) -> dict[str, Any]:
    raw = bounded_read_bytes(input_file, _BUDGET.max_bytes, operation="isnad-load").decode("utf-8", errors="replace")
    if input_file.suffix.lower() == ".md":
        match = _JSON_BLOCK_RX.search(raw)
        if not match:
            raise TargetFailure("unrecognized", "no fenced ```json Isnad Lineage Block found", operation="isnad-load", path=input_file, format="markdown")
        raw = match.group(1)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"invalid JSON: {exc.msg}", operation="isnad-load", path=input_file, format="json", offset=exc.pos) from exc
    if not isinstance(data, dict) or not isinstance(data.get("claims"), list):
        raise TargetFailure("selection", "Isnad payload must be a JSON object with a 'claims' list", operation="isnad-load", path=input_file, format="json")
    return data


def _parse_node_target(node: dict[str, Any]) -> tuple[str, tuple[int, int] | None]:
    raw_ref = str(node.get("path") or node.get("uri") or "").strip()
    if raw_ref.startswith("file:///"):
        raw_ref = raw_ref[len("file:///"):]
    elif raw_ref.startswith("file://"):
        raw_ref = raw_ref[len("file://"):]

    line_bounds: tuple[int, int] | None = None
    m = _URI_LINE_RX.search(raw_ref)
    if m:
        start = int(m.group(1))
        end = int(m.group(2) or m.group(1))
        line_bounds = (start, end)
        raw_ref = raw_ref[: m.start()]
    elif isinstance(node.get("line_range"), list) and len(node["line_range"]) == 2:
        try:
            line_bounds = (int(node["line_range"][0]), int(node["line_range"][1]))
        except (TypeError, ValueError):
            line_bounds = (0, 0)  # forces an out-of-range finding instead of crashing

    return raw_ref, line_bounds


def _resolve_inside_root(rel_path: str, root_resolved: Path) -> Path | None:
    """Resolve a lineage path; refuse anything that escapes the audited root."""
    cand = Path(rel_path)
    target = (cand if cand.is_absolute() else root_resolved / cand).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        return None
    return target


def _check_node(node: dict[str, Any], root_resolved: Path, n_idx: int) -> tuple[dict[str, Any], list[str]]:
    """Validate one lineage node. Returns (record, errors)."""
    if not isinstance(node, dict):
        return {"path": "", "valid": False, "error": "not_an_object"}, [f"Node #{n_idx} is not an object"]

    rel_path, line_bounds = _parse_node_target(node)
    if not rel_path:
        return {"path": "", "valid": False, "error": "missing_path"}, [f"Node #{n_idx} missing path/uri"]

    target_path = _resolve_inside_root(rel_path, root_resolved)
    if target_path is None:
        return {"path": rel_path, "valid": False, "error": "escapes_root"}, [f"Lineage path escapes audited root: {rel_path}"]
    if not target_path.is_file():
        return {"path": rel_path, "valid": False, "error": "missing_file"}, [f"Missing target file: {rel_path}"]

    errors: list[str] = []
    try:
        slice_text: str | None = None
        if line_bounds is not None or node.get("contains") is not None:
            data = bounded_read_bytes(target_path, _BUDGET.max_bytes, operation="isnad-lines")
            decoded = data.decode("utf-8", errors="replace")
            if line_bounds is not None:
                start, end = line_bounds
                lines = decoded.splitlines()
                total_lines = len(lines)
                if start < 1 or end < start or end > total_lines:
                    errors.append(f"Out-of-range lines {start}-{end} for {rel_path} (total {total_lines})")
                else:
                    slice_text = "\n".join(lines[start - 1 : end])
            else:
                slice_text = decoded

        expected_sha = node.get("sha256")
        if expected_sha is None or not str(expected_sha).strip():
            errors.append(f"Missing required sha256 digest binding for {rel_path} (file existence alone cannot verify a claim)")
        else:
            actual_sha = _lineage_sha256(target_path)
            if str(expected_sha).lower() != actual_sha:
                errors.append(f"SHA-256 mismatch for {rel_path}: expected {expected_sha}, got {actual_sha}")

        expected_contains = node.get("contains")
        if expected_contains is not None:
            if not isinstance(expected_contains, str) or not expected_contains:
                errors.append(f"Invalid 'contains' excerpt for {rel_path}")
            elif slice_text is None or expected_contains not in slice_text:
                errors.append(f"Expected excerpt not found in {rel_path}: {expected_contains!r}")
    except (TargetFailure, BudgetExceededError) as exc:
        errors.append(f"Cannot verify {rel_path}: {exc}")

    record = {"path": rel_path, "valid": not errors, "line_range": list(line_bounds) if line_bounds else None}
    return record, errors


_TEXT_HASH_EXTS = frozenset({".json", ".jsonl", ".py", ".md", ".txt", ".yaml", ".yml", ".csv", ".tsv"})


def _lineage_sha256(target_path: Path) -> str:
    if target_path.suffix.lower() in _TEXT_HASH_EXTS:
        raw = bounded_read_bytes(target_path, _BUDGET.max_bytes, operation="isnad-sha256")
        return hashlib.sha256(raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()
    return sha256_file(target_path, _BUDGET.max_bytes, operation="isnad-sha256")


def _verify_claims(payload: dict[str, Any], root: Path) -> dict[str, Any]:
    claims = payload.get("claims") or []
    results: list[dict[str, Any]] = []
    verified_count = unverified_count = broken_nodes = 0
    root_resolved = root.resolve()

    for idx, claim in enumerate(claims):
        if not isinstance(claim, dict):
            unverified_count += 1
            results.append({"id": f"C-{idx + 1}", "status": "HYPOTHESIS [UNVERIFIED]", "errors": ["Claim entry is not an object"]})
            continue

        cid = str(claim.get("id") or f"C-{idx + 1}")
        assertion = str(claim.get("assertion") or claim.get("proposition") or "")
        lineage = claim.get("lineage") or []

        if not isinstance(lineage, list) or not lineage:
            unverified_count += 1
            results.append({
                "id": cid, "assertion": assertion, "status": "HYPOTHESIS [UNVERIFIED]",
                "errors": ["Empty lineage list"], "nodes": [],
            })
            continue

        claim_errors: list[str] = []
        checked_nodes: list[dict[str, Any]] = []
        for n_idx, node in enumerate(lineage):
            record, errors = _check_node(node, root_resolved, n_idx)
            checked_nodes.append(record)
            if errors:
                broken_nodes += 1
                claim_errors.extend(errors)

        if claim_errors:
            unverified_count += 1
            status = "HYPOTHESIS [UNVERIFIED]"
        else:
            verified_count += 1
            status = "VERIFIED"

        results.append({"id": cid, "assertion": assertion, "status": status, "errors": claim_errors, "nodes": checked_nodes})

    return {
        "decision_id": payload.get("decision_id", "unknown"),
        "verification_scope": "lineage_integrity_only",
        "claim_truth_verified": False,
        "total_claims": len(claims),
        "verified": verified_count,
        "unverified": unverified_count,
        "broken_nodes": broken_nodes,
        "claims": results,
    }


def _render_isnad_brief(audit: dict[str, Any]) -> str:
    mermaid_lines = ["flowchart LR"]
    for idx, cl in enumerate(audit.get("claims", [])):
        cnode = f"C{idx}"
        is_ok = cl.get("status") == "VERIFIED"
        mermaid_lines.append(f'  {cnode}["{hb.mermaid_label(cl.get("id"))}: {hb.mermaid_label(cl.get("status"))}"]')
        mermaid_lines.append(f"  style {cnode} fill:{'#238636' if is_ok else '#d29922'},color:#ffffff")
        for n_idx, node in enumerate(cl.get("nodes", [])):
            nnode = f"N{idx}_{n_idx}"
            mermaid_lines.append(f'  {nnode}["{hb.mermaid_label(Path(str(node.get("path", ""))).name)}"]')
            mermaid_lines.append(f"  {cnode} --> {nnode}")

    rows = [
        [cl.get("id", ""), cl.get("assertion", ""), cl.get("status", ""), "; ".join(cl.get("errors") or ["OK"])]
        for cl in audit.get("claims", [])
    ]
    return hb.render_page(
        "Epistemic Isnad Lineage Brief",
        heading="Epistemic Isnad Chain of Custody Brief",
        mermaid=True,
        sections=[
            hb.meta_grid([
                ("Decision ID", audit.get("decision_id", "")),
                ("Verified", f"{int(audit.get('verified', 0))} / {int(audit.get('total_claims', 0))}"),
                ("Broken Nodes", int(audit.get("broken_nodes", 0))),
            ]),
            hb.section("Lineage DAG", hb.mermaid_block("\n".join(mermaid_lines))),
            hb.section("Audit Matrix", hb.table(["Claim", "Assertion", "Status", "Detail"], rows, code_columns=frozenset({0}))),
        ],
    )


@click.group()
def cli() -> None:
    """Epistemic Isnad Audit — Grounded Claim Lineage Verifier."""


@cli.command("verify")
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=Path("."), help="Workspace root for relative paths")
@click.option("--strict", is_flag=True, help="Exit with code 1 if any claim is unverified or has broken lineage nodes")
@click.option("--json-output", is_flag=True, help="Output structured JSON verification report")
@guarded
def verify_cmd(input_file: Path, root: Path, strict: bool, json_output: bool) -> None:
    """Verify Isnad claim lineage nodes against workspace files, lines, and SHA-256 hashes."""
    payload = _load_isnad_payload(input_file)
    audit = _verify_claims(payload, root)

    if json_output:
        click.echo(json.dumps(audit, indent=2, ensure_ascii=False))
    else:
        click.echo(
            f"Isnad Audit [{audit['decision_id']}]: verified={audit['verified']}, "
            f"unverified={audit['unverified']}, broken_nodes={audit['broken_nodes']}"
        )
        for cl in audit["claims"]:
            if cl["errors"]:
                click.echo(f"  - {cl['id']} [{cl['status']}]: {'; '.join(cl['errors'])}", err=True)

    if strict and (audit["unverified"] > 0 or audit["broken_nodes"] > 0):
        sys.exit(1)


@cli.command("brief")
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=Path("."), help="Workspace root for relative paths")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), required=True, help="Output HTML path")
@guarded
def brief_cmd(input_file: Path, root: Path, output: Path) -> None:
    """Render an interactive dark-mode HTML Lineage Brief from an Isnad payload."""
    payload = _load_isnad_payload(input_file)
    audit = _verify_claims(payload, root)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_render_isnad_brief(audit), encoding="utf-8")
    click.echo(str(output))


if __name__ == "__main__":
    cli()
