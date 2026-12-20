"""Shared YAML-aware dock.yaml ports & entrypoint validator for _compose (chunk 6 #21).

Pure stdlib; handles reordered top-level/nested keys, variable indentation, and
single/double-quoted YAML scalars without external PyYAML dependency.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _strip_yaml_quotes(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _strip_inline_comment(line: str) -> str:
    in_single = False
    in_double = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def _parse_flow_ports(flow_text: str, requires: set[str], provides: set[str]) -> None:
    """Parse inline YAML flow mapping entries like ``{requires: [a, b], provides: [c]}``."""
    for match in re.finditer(r"['\"]?(requires|provides)['\"]?\s*:\s*\[([^\]]*)\]", flow_text):
        target = requires if match.group(1) == "requires" else provides
        for item in match.group(2).split(","):
            tok = _strip_yaml_quotes(item)
            if tok:
                target.add(tok)


def _parse_ports_and_entrypoints(dock_text: str) -> tuple[set[str], set[str], list[str]]:
    """Extract ``ports.requires``, ``ports.provides``, and referenced ``python <script>`` paths."""
    requires: set[str] = set()
    provides: set[str] = set()
    scripts: list[str] = []

    section: str | None = None
    section_indent = -1
    subsection: str | None = None
    subsection_indent = -1

    for raw_line in dock_text.splitlines():
        line = _strip_inline_comment(raw_line)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        if indent == 0:
            if stripped.endswith(":"):
                section = _strip_yaml_quotes(stripped[:-1])
                section_indent = indent
                subsection = None
                subsection_indent = -1
            else:
                if ":" in stripped:
                    key_part, rest = stripped.split(":", 1)
                else:
                    key_part, rest = stripped, ""
                section = _strip_yaml_quotes(key_part)
                section_indent = indent
                subsection = None
                subsection_indent = -1
                if section == "ports" and rest.strip().startswith("{") and rest.strip().endswith("}"):
                    _parse_flow_ports(rest.strip()[1:-1], requires, provides)
            continue

        if section == "ports":
            if indent > section_indent and stripped.startswith("{") and stripped.endswith("}"):
                _parse_flow_ports(stripped[1:-1], requires, provides)
                continue
            if subsection is not None and indent <= subsection_indent and not stripped.startswith("- "):
                subsection = None
            if stripped.startswith(("requires:", "provides:", "'requires':", '"requires":', "'provides':", '"provides":')):
                key, rest = stripped.split(":", 1)
                sub = _strip_yaml_quotes(key)
                if sub in {"requires", "provides"}:
                    subsection = sub
                    subsection_indent = indent
                    rest_s = rest.strip()
                    if rest_s.startswith("[") and rest_s.endswith("]"):
                        for item in rest_s[1:-1].split(","):
                            tok = _strip_yaml_quotes(item)
                            if tok:
                                (requires if sub == "requires" else provides).add(tok)
                    continue
            if subsection in {"requires", "provides"} and stripped.startswith("- "):
                tok = _strip_yaml_quotes(stripped[2:])
                if tok:
                    (requires if subsection == "requires" else provides).add(tok)
        elif section == "entrypoints" and indent > section_indent:
            m_cmd = re.match(r"^-?\s*command\s*:\s*(.+)$", stripped)
            if m_cmd:
                cmd_str = _strip_yaml_quotes(m_cmd.group(1))
                m_py = re.search(r"\bpython(?:\d+(?:\.\d+)?)?\s+([^\s\"';&|]+\.py)\b", cmd_str)
                if m_py:
                    scripts.append(m_py.group(1))

    return requires, provides, scripts


def validate_harness_dock(harness_dir: str | Path, *, check_entrypoints: bool = True) -> dict[str, Any]:
    """Validate dock.yaml port parity against microkernel.json and referenced entrypoint scripts."""
    hdir = Path(harness_dir).resolve()
    dock_path = hdir / "dock.yaml"
    mk_path = hdir / "microkernel.json"
    if not dock_path.is_file():
        return {"valid": False, "error": f"Missing dock.yaml in {hdir.name}"}
    if not mk_path.is_file():
        return {"valid": False, "error": f"Missing microkernel.json in {hdir.name}"}

    mk = json.loads(mk_path.read_text(encoding="utf-8"))
    mk_req = set((mk.get("snap_protocol") or {}).get("requires") or [])
    mk_prov = set((mk.get("snap_protocol") or {}).get("provides") or [])

    dock_req, dock_prov, scripts = _parse_ports_and_entrypoints(dock_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    if dock_req != mk_req:
        errors.append(f"requires mismatch: dock={sorted(dock_req)} != mk={sorted(mk_req)}")
    if dock_prov != mk_prov:
        errors.append(f"provides mismatch: dock={sorted(dock_prov)} != mk={sorted(mk_prov)}")
    missing_scripts: list[str] = []
    if check_entrypoints:
        if not scripts:
            errors.append("no entrypoint script commands found in dock.yaml")
        for rel in scripts:
            cand = (hdir / rel).resolve()
            if not cand.is_relative_to(hdir) or not cand.is_file():
                missing_scripts.append(rel)
        if missing_scripts:
            errors.append(f"missing entrypoint script(s): {missing_scripts}")

    return {
        "valid": not errors,
        "harness": hdir.name,
        "requires": sorted(dock_req),
        "provides": sorted(dock_prov),
        "checked_scripts": scripts,
        "missing_scripts": missing_scripts,
        "errors": errors,
    }
