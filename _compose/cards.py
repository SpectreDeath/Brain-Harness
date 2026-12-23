"""Rule-37 dual-audience CARD.md generator and SHA-256 mirror verifier for spawned harnesses.

Matches Brain Harness (`main`) `SkillCardParser` (`harness.services.skill_parser`):
- YAML frontmatter (`harness_card/1`)
- Rule-37 ASCII box (`SKILL:`, `Category:`, `Version:`, `Invocation:`, `Triggers:`, `Requires:`, `Provides:`, `Target:`)
- Exactly ONE 4-column table (`## Stage Progression Table`) so `extract_stages_from_card_table` parses stages accurately
- 3-column tables for `## Agent CLI & Tool Surface` and `## Snap-Together Protocol`
- Standard `## Anti-Patterns` and `## Mandatory Invariants Checklist` sections
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from .catalog import build_catalog, parse_readme_summary
from .io_guard import Budgets, ComposeFailure, atomic_write_text, bounded_read_bytes, bounded_read_text, sha256_hex
from .microkernel import load_all_microkernels

if TYPE_CHECKING:
    from .landscape_kg import WorkspaceSnapshot

CARD_SCHEMA = "harness_card/1"


def _yaml_scalar(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _extract_readme_title_and_use_cases(readme_text: str) -> tuple[str, list[str]]:
    summary = parse_readme_summary(readme_text)
    return str(summary["title"]), list(summary["use_cases"])


def extract_cli_commands(cli_path: Path) -> list[dict[str, str]]:
    """Extract Click `@cli.command("name")` names and docstrings cleanly via AST."""
    if not cli_path.is_file():
        return []
    src = bounded_read_text(cli_path, 512 * 1024, operation="extract_cli_commands")
    try:
        tree = ast.parse(src, filename=str(cli_path))
    except SyntaxError as exc:
        raise ComposeFailure("malformed", f"SyntaxError parsing {cli_path}: {exc}", operation="extract_cli_commands") from exc

    cmds: list[dict[str, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        cmd_name: str | None = None
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            func = dec.func
            if isinstance(func, ast.Attribute) and func.attr == "command":
                if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                    cmd_name = dec.args[0].value
                else:
                    cmd_name = node.name.removeprefix("cmd_").replace("_", "-")
        if cmd_name:
            _fallback_docs = {
                "inspect-bundle": "Verify bundle/2 schema, digest, and facet integrity.",
                "kg-export": "Export bundle/2 facts as typed kg_triples/1 records.",
            }
            fallback = _fallback_docs.get(cmd_name, f"Run '{cmd_name}' CLI command.")
            doc = (ast.get_docstring(node) or fallback).splitlines()[0].strip()
            cmds.append({"command": cmd_name, "doc": doc.replace("|", "/")})
    if cmds:
        return cmds
    seen: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_parser"):
            continue
        if not (node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            continue
        cmd_name = node.args[0].value
        if cmd_name in seen:
            continue
        seen.add(cmd_name)
        doc = f"Run '{cmd_name}' CLI command."
        for kw in node.keywords:
            if kw.arg == "help" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                doc = kw.value.value.splitlines()[0].strip()
                break
        cmds.append({"command": cmd_name, "doc": doc.replace("|", "/")})
    return cmds


def _box_lines(fields: list[tuple[str, str]]) -> list[str]:
    content_lines = [f"{k}: {v}" for k, v in fields]
    width = max(72, max(len(line) for line in content_lines) + 2)
    out = ["```ascii", "┌" + ("─" * width) + "┐"]
    for line in content_lines:
        out.append("│ " + line.ljust(width - 2) + " │")
    out.append("└" + ("─" * width) + "┘")
    out.append("```")
    return out


def render_harness_card(
    microkernel: dict[str, Any],
    catalog_entry: dict[str, Any],
    all_snap_sources: dict[str, list[dict[str, str]]],
    *,
    readme_text: str,
    cli_commands: list[dict[str, str]],
) -> str:
    """Render a deterministic Rule-37 dual-audience CARD.md from validated harness metadata."""
    hname = str(microkernel["harness"])
    charter = microkernel["charter"]
    snap = microkernel["snap_protocol"]
    title, use_cases = _extract_readme_title_and_use_cases(readme_text)
    display_title = title or hname

    capabilities = [str(c) for c in microkernel["capabilities"]]
    req_ports = [str(p) for p in snap["requires"]]
    prov_ports = [str(p) for p in snap["provides"]]
    snap_rules = snap.get("snap_rules") or []
    snap_targets = sorted({str(r["target_harness"]) for r in snap_rules if r.get("target_harness")})
    delegates = sorted({str(r["target_harness"]) for r in microkernel["refuse_and_delegate"] if r.get("target_harness")})
    inv_names = [str(i["name"]) for i in microkernel["invariants"]]
    tags = [str(t) for t in (catalog_entry.get("domain_tags") or capabilities[:6])]
    cli_rel = str(catalog_entry["cli"])

    lines: list[str] = [
        "---",
        f"schema: {_yaml_scalar(CARD_SCHEMA)}",
        f"name: {_yaml_scalar(hname)}",
        f"domain: {_yaml_scalar(charter['domain'])}",
        f"icm_form: {_yaml_scalar(charter['icm_form'])}",
        f"version: {_yaml_scalar(microkernel['version'])}",
        f"cli: {_yaml_scalar(cli_rel)}",
        "capabilities: " + json.dumps(capabilities, ensure_ascii=False),
        "requires_ports: " + json.dumps(req_ports, ensure_ascii=False),
        "provides_ports: " + json.dumps(prov_ports, ensure_ascii=False),
        "snap_targets: " + json.dumps(snap_targets, ensure_ascii=False),
        "delegates_to: " + json.dumps(delegates, ensure_ascii=False),
        "invariants: " + json.dumps(inv_names, ensure_ascii=False),
        "---",
        "",
    ]

    trig_str = ", ".join(f'"{t}"' for t in tags[:8])
    req_str = ", ".join(f'"{p}"' for p in req_ports)
    prov_str = ", ".join(f'"{p}"' for p in prov_ports)
    purpose_one_line = re.sub(r"\s+", " ", str(charter["purpose"])).strip()

    lines.extend(
        _box_lines([
            ("SKILL", hname),
            ("Category", str(charter["domain"])),
            ("Version", str(microkernel["version"])),
            ("Invocation", f"python {cli_rel}"),
            ("Triggers", trig_str),
            ("Requires", req_str),
            ("Provides", prov_str),
            ("Target", purpose_one_line),
        ])
    )

    lines.extend([
        "",
        f"# {display_title} — Landscape Card",
        "",
        "## Mission & Epistemic Stance",
        "",
        f"- **Purpose:** {purpose_one_line}",
        f"- **Epistemic Stance:** {charter['epistemic_stance']}",
        f"- **ICM Form:** `{charter['icm_form']}` | **Core Package:** `{catalog_entry['core_package']}`",
        "",
    ])

    if use_cases:
        lines.append("### Use Cases")
        lines.append("")
        for uc in use_cases:
            lines.append(f"- {uc}")
        lines.append("")

    # Only 4-column table in CARD.md (Rule 37 SkillCardParser alignment)
    lines.extend([
        "## Stage Progression Table",
        "",
        "| Stage | Core Responsibility | Primary Artifact | Completion Gate |",
        "|---|---|---|---|",
    ])
    for st in microkernel["task_loop"]["stages"]:
        lines.append(
            f"| **Stage {st['stage_num']}: {st['name']}** | {st.get('objective', st['name'])} | `{st.get('primary_artifact', 'json/any')}` | {st['completion_gate']} |"
        )
    lines.append("")

    # 3-column CLI Tool Surface table
    lines.extend([
        "## Agent CLI & Tool Surface",
        "",
        f"Entrypoint: `python {cli_rel}`",
        "",
        "| Command | Default / Inputs | Behavior |",
        "|---|---|---|",
    ])
    ep = snap["default_entrypoint"]
    lines.append(f"| *default* | `{' '.join(str(a) for a in ep['args'])}` | Emits `{ep.get('stdout_port', 'pipeline_report/1')}` |")
    for cmd in cli_commands:
        lines.append(f"| `{cmd['command']}` | `python {cli_rel} {cmd['command']}` | {cmd['doc']} |")
    lines.append("")

    # 3-column Snap-Together Protocol table
    lines.extend([
        "## Snap-Together Protocol",
        "",
        "| Edge & Port | Peer Harness | Condition & Handshake |",
        "|---|---|---|",
    ])
    for rule in snap_rules:
        hand = f"{rule.get('producer_cmd', 'export')} -> {rule.get('consumer_cmd', 'ingest')}: {rule['condition']}"
        lines.append(f"| `->{rule['relation']}` (`{rule['port']}`) | `{rule['target_harness']}` | {hand} |")
    for inc in all_snap_sources.get(hname, []):
        lines.append(f"| `<-{inc['relation']}` (`{inc['port']}`) | `{inc['source_harness']}` | {inc['condition']} |")
    lines.append("")

    # Standard Anti-Patterns section (boundary rules & delegation targets)
    lines.extend([
        "## Anti-Patterns",
        "",
    ])
    for bd in microkernel["refuse_and_delegate"]:
        target = bd.get("target_harness")
        suffix = f" (Delegate to `{target}`)" if target else " (Hard Refusal)"
        lines.append(f"- **Do NOT use for `{bd['capability']}`** — {bd['reason']}{suffix}")
    lines.append("")

    # Mandatory Invariants Checklist
    lines.extend([
        "## Mandatory Invariants Checklist",
        "",
    ])
    for inv in microkernel["invariants"]:
        lines.append(f"- [ ] **{inv['name']}**: {inv['rule']}")
    lines.append("")

    return "\n".join(lines)


def write_all_cards(
    workspace_root: str | Path,
    *,
    snapshot: WorkspaceSnapshot | None = None,
) -> dict[str, Any]:
    """Compile local ``harness-*/CARD.md``, mirrored ``cards/harness-*.md``, and ``cards/_index.md``."""
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    catalog = snapshot.catalog if snapshot is not None else build_catalog(root)
    by_name = {h["harness"]: h for h in catalog["harnesses"]}
    microkernels = snapshot.microkernels if snapshot is not None else load_all_microkernels(root)

    incoming: dict[str, list[dict[str, str]]] = {h: [] for h in microkernels}
    for src_name, mk in microkernels.items():
        for r in mk["snap_protocol"].get("snap_rules") or []:
            tgt = r.get("target_harness")
            if tgt in incoming:
                incoming[tgt].append({
                    "source_harness": src_name,
                    "port": str(r["port"]),
                    "relation": str(r.get("relation", "FEEDS")),
                    "condition": str(r.get("condition", "")),
                })

    cards_dir = root / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, str]] = []
    index_rows: list[str] = []

    for hname in sorted(microkernels):
        mk = microkernels[hname]
        cat_entry = by_name[hname]
        hdir = root / hname
        readme_text = bounded_read_text(hdir / "README.md", 512 * 1024, operation="read_readme")

        cli_commands = extract_cli_commands(hdir / cat_entry["cli"])
        card_md = render_harness_card(mk, cat_entry, incoming, readme_text=readme_text, cli_commands=cli_commands)
        digest = sha256_hex(card_md.encode("utf-8"))

        local_card = hdir / "CARD.md"
        mirror_card = cards_dir / f"{hname}.md"
        atomic_write_text(local_card, card_md)
        atomic_write_text(mirror_card, card_md)
        written.append({"harness": hname, "sha256": digest, "commands": str(len(cli_commands))})

        prov = ", ".join(f"`{p}`" for p in cat_entry["produces"])
        req = ", ".join(f"`{p}`" for p in cat_entry["consumes"])
        snaps = ", ".join(f"`{r['target_harness']}`" for r in (mk["snap_protocol"].get("snap_rules") or []))
        index_rows.append(
            f"| [{hname}]({hname}.md) | `{mk['charter']['domain']}` | {req} | {prov} | {snaps} |"
        )

    index_lines = [
        "# Spawned Harnesses Landscape Cards Index",
        "",
        "Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)",
        "",
        "| Harness | Domain | Consumes | Produces | Primary Snap Targets |",
        "|---|---|---|---|---|",
        *index_rows,
        "",
    ]
    atomic_write_text(cards_dir / "_index.md", "\n".join(index_lines))

    return {
        "schema": "compose_core.cards_build/1",
        "card_count": len(written),
        "cards_dir": "cards",
        "cards": written,
    }


def verify_card_parity(
    workspace_root: str | Path,
    *,
    snapshot: WorkspaceSnapshot | None = None,
    microkernels: dict[str, dict[str, Any]] | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Verify every local ``harness-*/CARD.md`` matches its ``cards/harness-*.md`` mirror byte-for-byte."""
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    cards_dir = root / "cards"
    b = budgets or Budgets()
    mks = microkernels if microkernels is not None else (snapshot.microkernels if snapshot is not None else load_all_microkernels(root))
    checked: list[dict[str, str]] = []
    for hname in sorted(mks):
        local_card = root / hname / "CARD.md"
        mirror_card = cards_dir / f"{hname}.md"
        if not local_card.is_file() or not mirror_card.is_file():
            raise ComposeFailure("access", f"Missing CARD.md or cards/{hname}.md mirror for {hname}", operation="verify_card_parity")
        local_bytes = bounded_read_bytes(local_card, b.max_bytes, operation="verify_card_parity")
        mirror_bytes = bounded_read_bytes(mirror_card, b.max_bytes, operation="verify_card_parity")
        s1 = sha256_hex(local_bytes)
        s2 = sha256_hex(mirror_bytes)
        if s1 != s2:
            raise ComposeFailure("integrity", f"Card mirror drift for {hname}: {s1} != {s2}", operation="verify_card_parity")
        card_txt = local_bytes.decode("utf-8", errors="replace")
        for marker in ("harness_card/1", f"SKILL: {hname}", "## Stage Progression Table", "## Snap-Together Protocol", "## Mandatory Invariants Checklist"):
            if marker not in card_txt:
                raise ComposeFailure("malformed", f"Card {hname} missing required Rule-37 section {marker!r}", operation="verify_card_parity", path=local_card)
        checked.append({"harness": hname, "sha256": s1})
    return {"schema": "compose_core.card_parity/1", "verified_count": len(checked), "cards": checked}


def _strip_comments_and_escape(text: str, *, escape_delimiters: bool) -> str:
    cleaned = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    collapsed = " ".join(cleaned.split())
    if not escape_delimiters:
        return collapsed
    return collapsed.translate(
        str.maketrans({"\\": "\\\\", "<": "\\<", ">": "\\>", "$": "\\$", "`": "\\`", "{": "\\{", "}": "\\}"})
    )


def render_llms_index(
    workspace_root: str | Path,
    *,
    escape_delimiters: bool = True,
    snapshot: WorkspaceSnapshot | None = None,
    microkernels: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Render a single-fetch ``llms.txt`` index across all discovered harness cards."""
    root = snapshot.root if snapshot is not None else Path(workspace_root).resolve()
    mks = microkernels if microkernels is not None else (snapshot.microkernels if snapshot is not None else load_all_microkernels(root))
    lines = [
        "# Spawned Harnesses — Landscape Cards (`llms.txt`)",
        "",
        f"> Deterministic single-fetch index covering {len(mks)} isolated domain harnesses and typed JSON pipe contracts.",
        "",
        "## Harnesses",
        "",
    ]
    for hname in sorted(mks):
        mk = mks[hname]
        charter = mk.get("charter") or {}
        domain = _strip_comments_and_escape(str(charter.get("domain") or hname), escape_delimiters=escape_delimiters)
        purpose = _strip_comments_and_escape(
            str(charter.get("purpose") or charter.get("mission") or charter.get("summary") or charter.get("scope") or ""),
            escape_delimiters=escape_delimiters,
        )
        summary = f" — {purpose}" if purpose else ""
        lines.append(f"- [{hname}](cards/{hname}.md): `{domain}`{summary}")
    return "\n".join(lines) + "\n"
