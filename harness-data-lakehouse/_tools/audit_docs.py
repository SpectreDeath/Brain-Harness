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


def _check_card_ports_and_cli(root: pathlib.Path, card_txt: str) -> tuple[list[str], str]:
    errs: list[str] = []
    completeness_status = "skipped:no_cli_frontmatter"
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
            else:
                src = cli_path.read_text(encoding="utf-8", errors="replace")
                cmds = set(re.findall(r'\.command\(\s*["\']([^"\']+)["\']', src))
                cmds |= set(re.findall(r'add_parser\(\s*["\']([^"\']+)["\']', src))
                sec = re.search(r"## Agent CLI & Tool Surface(.*?)(?:\n## |\Z)", card_txt, re.DOTALL)
                if not sec:
                    completeness_status = "skipped:no_card_cli_section"
                elif not cmds:
                    completeness_status = "skipped:no_enumerable_cmds"
                else:
                    completeness_status = f"checked:{len(cmds)}_cmds"
                    listed: set[str] = set()
                    for line in sec.group(1).splitlines():
                        rm = re.match(r"^\|\s*`([a-z0-9][a-z0-9_-]*)`\s*\|", line.strip())
                        if rm:
                            listed.add(rm.group(1))
                            if rm.group(1) not in cmds:
                                errs.append(f"Root CARD.md Agent CLI table claims unknown command {rm.group(1)!r} not found in {cli_rel}")
                    unlisted = sorted(cmds - listed)
                    if unlisted:
                        errs.append(f"Root CARD.md Agent CLI table omits CLI command(s) from {cli_rel}: {unlisted}")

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
    return errs, completeness_status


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

    port_cli_errs, completeness_status = _check_card_ports_and_cli(root, card_txt)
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

    print(f"DOCS_AUDIT_OK (cli_completeness={completeness_status})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
