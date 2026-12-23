"""Standalone verification gate for spawned harness documentation, CARD.md, microkernel & pure-stdlib + shared `_compose` core contracts."""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import sys

REQUIRED_FILES = (
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "CONTEXT.md",
    "CARD.md",
    "microkernel.json",
    "docs/USE_CASES.md",
    "docs/PROVENANCE.md",
    "docs/RUNBOOK.md",
    "dock.yaml",
)
VALID_PORTS = frozenset(
    {
        "kg_triples/1",
        "bundle/2",
        "envelope/1",
        "sarif/2.1.0",
        "geojson/1",
        "records/1",
        "action_proposal/1",
        "eval_report/1",
        "mcp_gateway/1",
        "pipeline_report/1",
        "json/any",
    }
)
ALLOWED_NON_STDLIB_CORE_IMPORTS = frozenset({"_compose"})
ALLOWED_OPTIONAL_CORE_IMPORTS = frozenset({"yara", "winreg"})
FORBIDDEN_CORE_IMPORTS = frozenset({"harness"})
SKIP_PARTS = frozenset({".git", ".harness", "__pycache__", ".venv", "node_modules"})
FENCE_RX = re.compile(r"```.*?```", re.DOTALL)
LINK_RX = re.compile(r"\[[^\]]*\]\((<[^>]+>|[^)\s]+)\)")
REQ_FIELD_STOP = ("external:", "target:", "provides:", "outputs:", "scope:", "constraints:")


def _check_card_requires(skills_dir: pathlib.Path, installed: set[str]) -> list[tuple[str, str]]:
    missing_deps: list[tuple[str, str]] = []
    for card in sorted(skills_dir.glob("*/CARD.md")):
        in_req = False
        for raw_line in card.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = raw_line.strip().strip("│").strip()
            low = clean.lower()
            if low.startswith(("requires:", "require:")):
                in_req = True
                val = clean.split(":", 1)[1].strip()
            elif in_req:
                if (
                    not clean
                    or clean.startswith(("├", "─", "└", "```", "#"))
                    or any(low.startswith(p) for p in REQ_FIELD_STOP)
                    or re.match(r"^[A-Za-z][A-Za-z _-]+:", clean)
                ):
                    in_req = False
                    continue
                val = clean
            else:
                continue
            for m in re.finditer(r'"([^"]+)"|\x27([^\x27]+)\x27', val):
                dep = m.group(1) or m.group(2)
                if dep and dep not in installed:
                    missing_deps.append((card.parent.name, dep))
    return missing_deps


def _check_microkernel(root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    mk_path = root / "microkernel.json"
    try:
        mk = json.loads(mk_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid microkernel.json: {exc}"]
    if mk.get("schema") != "harness_microkernel/1":
        errs.append("microkernel.json schema must equal 'harness_microkernel/1'")
    if not isinstance(mk.get("harness"), str) or not mk["harness"].strip():
        errs.append("microkernel.json missing non-empty 'harness'")
    snap = mk.get("snap_protocol") or {}
    for pk in ("requires", "provides"):
        ports = snap.get(pk) or []
        if not ports:
            errs.append(f"microkernel.json snap_protocol.{pk} must be non-empty")
        for p in ports:
            if p not in VALID_PORTS:
                errs.append(f"microkernel.json unknown port {p!r} in snap_protocol.{pk}")
    return errs


def _collect_try_guarded_imports(tree: ast.AST) -> set[int]:
    """Return AST node ids of Import/ImportFrom nodes guarded inside an exception-catching Try block."""
    guarded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and node.handlers:
            for stmt in node.body:
                for sub in ast.walk(stmt):
                    if isinstance(sub, (ast.Import, ast.ImportFrom)):
                        guarded.add(id(sub))
    return guarded


def _check_core_purity(root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    tools_dir = root / "_tools"
    if not tools_dir.is_dir():
        return errs
    core_dirs = sorted(p for p in tools_dir.iterdir() if p.is_dir() and p.name.endswith("_core"))
    core_pkg_names = {d.name for d in core_dirs}
    stdlib = sys.stdlib_module_names
    for core_dir in core_dirs:
        for py in sorted(core_dir.rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            try_guarded = _collect_try_guarded_imports(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in FORBIDDEN_CORE_IMPORTS or (
                            not (id(node) in try_guarded and top in ALLOWED_OPTIONAL_CORE_IMPORTS)
                            and top not in stdlib
                            and top not in core_pkg_names
                            and top not in ALLOWED_NON_STDLIB_CORE_IMPORTS
                        ):
                            errs.append(f"{py.relative_to(root)} imports forbidden module {top!r}")
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    top = node.module.split(".")[0]
                    if top in FORBIDDEN_CORE_IMPORTS or (
                        not (id(node) in try_guarded and top in ALLOWED_OPTIONAL_CORE_IMPORTS)
                        and top not in stdlib
                        and top not in core_pkg_names
                        and top not in ALLOWED_NON_STDLIB_CORE_IMPORTS
                        and top != "__future__"
                    ):
                        errs.append(f"{py.relative_to(root)} imports forbidden module {top!r}")
    return errs


def _resolve_root(argv: list[str] | None = None) -> pathlib.Path:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--root", type=pathlib.Path, default=None)
    ns, _ = parser.parse_known_args(argv)
    if ns.root is not None:
        return ns.root.resolve()
    cwd = pathlib.Path(".").resolve()
    if (cwd / "dock.yaml").is_file():
        return cwd
    return pathlib.Path(__file__).resolve().parent.parent


def _extract_script_commands(script_path: pathlib.Path) -> tuple[set[str], bool]:
    src = script_path.read_text(encoding="utf-8", errors="replace")
    cmds = set(re.findall(r'\.command\(\s*["\']([^"\']+)["\']', src))
    cmds |= set(re.findall(r'add_parser\(\s*["\']([^"\']+)["\']', src))
    is_dynamic = False
    try:
        tree = ast.parse(src, filename=str(script_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr == "add_command":
                    is_dynamic = True
                    break
                if attr in ("command", "add_parser") and node.args:
                    arg0 = node.args[0]
                    if not (isinstance(arg0, ast.Constant) and isinstance(arg0.value, str)):
                        is_dynamic = True
                        break
    except SyntaxError:
        is_dynamic = "add_command(" in src
    return cmds, is_dynamic


def _extract_doc_commands(text: str) -> set[str]:
    doc_cmds: set[str] = set()
    in_cmds_block = False
    in_cmd_table = False
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"^Commands:\s*$", stripped):
            in_cmds_block = True
            continue
        if in_cmds_block:
            if not stripped or stripped.startswith(("#", "```")):
                in_cmds_block = False
            else:
                cm = re.match(r"^\s+([a-z0-9][a-z0-9_-]*)\s{2,}", line)
                if cm:
                    doc_cmds.add(cm.group(1))
                continue
        if re.match(r"^\|\s*Command\s*\|", stripped, re.IGNORECASE):
            in_cmd_table = True
            continue
        if in_cmd_table:
            if not stripped.startswith("|"):
                in_cmd_table = False
            elif re.match(r"^\|\s*[-:]+", stripped):
                continue
            else:
                first_cell = stripped.split("|")[1]
                for tok in re.findall(r"`([a-z0-9][a-z0-9_-]*)(?:\s|`|$)", first_cell):
                    doc_cmds.add(tok)
                continue
        bm = re.match(r"^[-*]\s*`([a-z0-9][a-z0-9_-]*)(?:\s|`|$)", stripped)
        if bm:
            doc_cmds.add(bm.group(1))
    return doc_cmds


def _check_cli_reference(root: pathlib.Path, cli_cmds: set[str], *, cli_dynamic: bool = False) -> tuple[list[str], str]:
    cr_path = root / "docs" / "CLI_REFERENCE.md"
    if not cr_path.is_file():
        return [], "unchecked:missing_file"
    cr_txt = cr_path.read_text(encoding="utf-8", errors="replace")
    sections = list(re.finditer(r"^##\s+([^\n]+)\n(.*?)(?=\n##\s|\Z)", cr_txt, re.MULTILINE | re.DOTALL))
    script_sections: list[tuple[str, str, str]] = []
    for m in sections:
        hdr, body = m.group(1), m.group(2)
        sm = re.search(r"\(`?([A-Za-z0-9_.-]+\.py)`?\)", hdr)
        if sm:
            script_sections.append((hdr.strip(), sm.group(1), body))

    errs: list[str] = []
    if script_sections:
        skills_dir = root / ".agents" / "skills"
        script_map: dict[str, pathlib.Path] = {}
        if skills_dir.is_dir():
            for sp in skills_dir.glob("*/scripts/*.py"):
                script_map[sp.name] = sp
        # Also include _tools/*.py / _tools/*_core/*.py so helper modules like io_guard.py resolve
        tools_dir = root / "_tools"
        helper_names: set[str] = set()
        if tools_dir.is_dir():
            for tp in tools_dir.rglob("*.py"):
                helper_names.add(tp.name)
        checked_scripts: dict[str, set[str]] = {}
        total_cmds = 0
        dynamic_hits: list[str] = []
        for hdr, sname, body in script_sections:
            sp = script_map.get(sname)
            if sp is None:
                if sname in helper_names:
                    continue
                errs.append(f"docs/CLI_REFERENCE.md section references unknown script {sname!r}")
                continue
            actual, is_dyn = _extract_script_commands(sp)
            if is_dyn:
                dynamic_hits.append(sname)
                continue
            if not actual:
                errs.append(f"docs/CLI_REFERENCE.md section script {sname!r} has zero enumerable CLI commands")
                continue
            checked_scripts.setdefault(sname, set()).update(_extract_doc_commands(body))
            checked_scripts[sname + "::actual"] = actual
        for sname in sorted(k for k in checked_scripts if not k.endswith("::actual")):
            actual = checked_scripts[sname + "::actual"]
            documented = checked_scripts[sname]
            total_cmds += len(actual)
            missing = sorted(actual - documented)
            extra = sorted(documented - actual)
            if missing:
                errs.append(f"docs/CLI_REFERENCE.md omits command(s) for {sname}: {missing}")
            if extra:
                errs.append(f"docs/CLI_REFERENCE.md claims unknown command(s) for {sname}: {extra}")
        if dynamic_hits:
            return errs, f"unchecked:dynamic_registration:{','.join(sorted(set(dynamic_hits)))}"
        return errs, f"checked:{total_cmds}_cmds" if total_cmds else "unchecked:no_enumerable_cmds"

    if cli_dynamic:
        return [], "unchecked:dynamic_registration"
    if not cli_cmds:
        return [], "unchecked:no_enumerable_cmds"
    documented = _extract_doc_commands(cr_txt)
    if not documented:
        return [f"docs/CLI_REFERENCE.md contains no parseable commands (expected {sorted(cli_cmds)})"], "checked:0_cmds"
    missing = sorted(cli_cmds - documented)
    extra = sorted(documented - cli_cmds)
    if missing:
        errs.append(f"docs/CLI_REFERENCE.md omits CLI command(s): {missing}")
    if extra:
        errs.append(f"docs/CLI_REFERENCE.md claims unknown CLI command(s): {extra}")
    return errs, f"checked:{len(cli_cmds)}_cmds"


def _check_card_ports_and_cli(root: pathlib.Path, card_txt: str) -> tuple[list[str], str, str]:
    errs: list[str] = []
    completeness_status = "skipped:no_cli_frontmatter"
    cli_ref_status = "unchecked:no_cli_frontmatter"
    cli_cmds: set[str] = set()
    mk_path = root / "microkernel.json"
    mk = json.loads(mk_path.read_text(encoding="utf-8"))
    snap = mk.get("snap_protocol") or {}
    req_mk = set(snap.get("requires") or [])
    prov_mk = set(snap.get("provides") or [])
    declared_ports = req_mk | prov_mk
    for p in declared_ports:
        if f"`{p}`" not in card_txt and p not in card_txt:
            errs.append(f"Root CARD.md missing declared snap_protocol port {p!r}")

    fm_match = re.match(r"^---\s*\n(.*?)\n---", card_txt, re.DOTALL)
    if fm_match:
        fm = fm_match.group(1)
        for key, expected in (("requires_ports", req_mk), ("provides_ports", prov_mk)):
            m = re.search(rf"^{key}:\s*\[(.*?)\]", fm, re.MULTILINE)
            if not m:
                errs.append(f"Root CARD.md frontmatter missing {key}")
                continue
            claimed = {a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', m.group(1))}
            extra = sorted(claimed - expected)
            missing = sorted(expected - claimed)
            if extra:
                errs.append(f"Root CARD.md {key} claims undeclared port(s): {extra}")
            if missing:
                errs.append(f"Root CARD.md {key} omits declared port(s): {missing}")

        cli_m = re.search(r'^cli:\s*["\']([^"\']+)["\']', fm, re.MULTILINE)
        if cli_m:
            cli_rel = cli_m.group(1)
            cli_path = root / cli_rel
            if not cli_path.is_file():
                errs.append(f"Root CARD.md frontmatter cli not found: {cli_rel!r}")
                completeness_status = "skipped:missing_cli_file"
                cli_ref_status = "unchecked:missing_cli_file"
            else:
                cli_cmds, cli_dynamic = _extract_script_commands(cli_path)
                sec = re.search(r"## Agent CLI & Tool Surface(.*?)(?:\n## |\Z)", card_txt, re.DOTALL)
                if cli_dynamic:
                    completeness_status = "unchecked:dynamic_registration"
                elif not sec:
                    completeness_status = "skipped:no_card_cli_section"
                elif not cli_cmds:
                    completeness_status = "skipped:no_enumerable_cmds"
                else:
                    completeness_status = f"checked:{len(cli_cmds)}_cmds"
                    listed: set[str] = set()
                    for line in sec.group(1).splitlines():
                        rm = re.match(r"^\|\s*`([a-z0-9][a-z0-9_-]*)`\s*\|", line.strip())
                        if rm:
                            listed.add(rm.group(1))
                            if rm.group(1) not in cli_cmds:
                                errs.append(f"Root CARD.md Agent CLI table claims unknown command {rm.group(1)!r} not found in {cli_rel}")
                    unlisted = sorted(cli_cmds - listed)
                    if unlisted:
                        errs.append(f"Root CARD.md Agent CLI table omits CLI command(s) from {cli_rel}: {unlisted}")
                cr_errs, cli_ref_status = _check_cli_reference(root, cli_cmds, cli_dynamic=cli_dynamic)
                errs.extend(cr_errs)

    ascii_match = re.search(r"```ascii\s*\n(.*?)```", card_txt, re.DOTALL)
    if ascii_match:
        block = ascii_match.group(1)
        for label, expected in (("Requires", req_mk), ("Provides", prov_mk)):
            lm = re.search(rf"{label}:\s*([^\n│]+)", block)
            if lm:
                claimed = {a or b for a, b in re.findall(r'"([^"]+)"|\'([^\']+)\'', lm.group(1))}
                extra = sorted(claimed - expected)
                if extra:
                    errs.append(f"Root CARD.md ASCII block {label} claims undeclared port(s): {extra}")

    for m in re.finditer(r"(\.agents/skills/[A-Za-z0-9_.-]+/scripts/[A-Za-z0-9_.-]+\.py)", card_txt):
        script_rel = m.group(1)
        if not (root / script_rel).is_file():
            errs.append(f"Root CARD.md references missing script {script_rel!r}")
    return errs, completeness_status, cli_ref_status


def main(argv: list[str] | None = None) -> int:
    root = _resolve_root(argv)
    missing = [r for r in REQUIRED_FILES if not (root / r).is_file() or not (root / r).read_text(encoding="utf-8").strip()]
    if missing:
        print(f"Missing or empty required docs: {missing}", file=sys.stderr)
        return 1

    mk_errs = _check_microkernel(root)
    if mk_errs:
        print(f"Microkernel validation failed: {mk_errs}", file=sys.stderr)
        return 1

    core_errs = _check_core_purity(root)
    if core_errs:
        print(f"Pure-stdlib core boundary violations: {core_errs}", file=sys.stderr)
        return 1

    card_txt = (root / "CARD.md").read_text(encoding="utf-8", errors="replace")
    if "harness_card/1" not in card_txt or "## Stage Progression Table" not in card_txt:
        print("Root CARD.md missing harness_card/1 frontmatter or Stage Progression Table", file=sys.stderr)
        return 1

    port_cli_errs, completeness_status, cli_ref_status = _check_card_ports_and_cli(root, card_txt)
    if port_cli_errs:
        print(f"CARD.md port/CLI cross-check failed: {port_cli_errs}", file=sys.stderr)
        return 1

    skills_dir = root / ".agents" / "skills"
    if skills_dir.is_dir():
        skill_dirs = [d for d in sorted(skills_dir.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()]
        missing_cards = [d.name for d in skill_dirs if not (d / "CARD.md").is_file()]
        if missing_cards:
            print(f"Missing companion CARD.md files: {missing_cards}", file=sys.stderr)
            return 1
        missing_deps = _check_card_requires(skills_dir, {d.name for d in skill_dirs})
        if missing_deps:
            print(f"Unbundled CARD.md Requires dependencies: {missing_deps}", file=sys.stderr)
            return 1

    broken: list[tuple[str, str]] = []
    for md in root.rglob("*.md"):
        if any(part in SKIP_PARTS for part in md.relative_to(root).parts):
            continue
        cleaned = FENCE_RX.sub("", md.read_text(encoding="utf-8", errors="replace"))
        for m in LINK_RX.finditer(cleaned):
            target = m.group(1).strip("<>").split("#")[0]
            if not target or target.startswith(("http://", "https://", "mailto:", "#")) or "{" in target:
                continue
            if not (md.parent / target).exists():
                broken.append((md.relative_to(root).as_posix(), target))

    if broken:
        print(f"Broken relative documentation links: {broken}", file=sys.stderr)
        return 1

    print(f"DOCS_AUDIT_OK (cli_completeness={completeness_status}, cli_reference={cli_ref_status})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
