"""Pure-stdlib Kubernetes JSON & multi-document YAML manifest parser (zero PyYAML dep)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .io_guard import Budgets, TargetFailure, bounded_read_text


def _strip_comment(line: str) -> str:
    in_s = False
    in_d = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _parse_scalar(val: str) -> Any:
    s = val.strip()
    if not s or s in ("null", "~", "Null", "NULL"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        return [_parse_scalar(part) for part in inner.split(",")] if inner else []
    if s.startswith("{") and s.endswith("}"):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s
    try:
        return int(s) if s.lstrip("-").isdigit() else float(s)
    except ValueError:
        return s


def _parse_yaml_block(lines: list[tuple[int, str]], idx: int, base_indent: int) -> tuple[Any, int]:
    if idx >= len(lines):
        return None, idx
    cur_indent, cur_text = lines[idx]
    if cur_text.startswith("- ") or cur_text == "-":
        items: list[Any] = []
        while idx < len(lines):
            ind, txt = lines[idx]
            if ind < base_indent or not (txt.startswith("- ") or txt == "-"):
                break
            rest = txt[1:].strip()
            if not rest:
                idx += 1
                if idx < len(lines) and lines[idx][0] > ind:
                    sub, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                    items.append(sub)
                else:
                    items.append(None)
            elif ":" in rest and not rest.startswith(('"', "'", "{", "[")):
                k, v = rest.split(":", 1)
                entry: dict[str, Any] = {}
                v_clean = v.strip()
                idx += 1
                if v_clean:
                    entry[k.strip()] = _parse_scalar(v_clean)
                elif idx < len(lines) and lines[idx][0] > ind + 1:
                    sub, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                    entry[k.strip()] = sub
                else:
                    entry[k.strip()] = None
                if idx < len(lines) and lines[idx][0] > ind:
                    extra, idx = _parse_yaml_block(lines, idx, lines[idx][0])
                    if isinstance(extra, dict):
                        entry.update(extra)
                items.append(entry)
            else:
                items.append(_parse_scalar(rest))
                idx += 1
        return items, idx

    mapping: dict[str, Any] = {}
    while idx < len(lines):
        ind, txt = lines[idx]
        if ind < base_indent or txt.startswith("- "):
            break
        if ":" not in txt:
            idx += 1
            continue
        k, v = txt.split(":", 1)
        key = k.strip().strip("'\"")
        v_clean = v.strip()
        idx += 1
        if v_clean:
            mapping[key] = _parse_scalar(v_clean)
        elif idx < len(lines) and lines[idx][0] > ind:
            sub, idx = _parse_yaml_block(lines, idx, lines[idx][0])
            mapping[key] = sub
        else:
            mapping[key] = None
    return mapping, idx


def parse_k8s_manifests(text: str, *, source_label: str = "<manifest>", budgets: Budgets | None = None) -> list[dict[str, Any]]:
    """Parse JSON (object/List/list) or multi-document YAML into normalized Kubernetes resource dicts."""
    b = budgets or Budgets()
    clean = text.strip()
    if not clean:
        return []
    docs: list[dict[str, Any]] = []
    if clean.startswith(("{", "[")):
        try:
            loaded = json.loads(clean)
        except json.JSONDecodeError as exc:
            raise TargetFailure("malformed", f"Invalid JSON manifest {source_label}: {exc}", operation="parse_k8s_manifests", path=source_label, format="json") from exc
        if isinstance(loaded, list):
            docs = [d for d in loaded if isinstance(d, dict)]
        elif isinstance(loaded, dict) and loaded.get("kind") == "List" and isinstance(loaded.get("items"), list):
            docs = [d for d in loaded["items"] if isinstance(d, dict)]
        elif isinstance(loaded, dict):
            docs = [loaded]
    else:
        for chunk in clean.split("\n---"):
            raw_lines = []
            for ln in chunk.splitlines():
                if ln.strip() == "---":
                    continue
                stripped = _strip_comment(ln).rstrip()
                if stripped.strip():
                    indent = len(stripped) - len(stripped.lstrip(" "))
                    raw_lines.append((indent, stripped.strip()))
            if not raw_lines:
                continue
            parsed, _ = _parse_yaml_block(raw_lines, 0, raw_lines[0][0])
            if isinstance(parsed, dict):
                if parsed.get("kind") == "List" and isinstance(parsed.get("items"), list):
                    docs.extend(d for d in parsed["items"] if isinstance(d, dict))
                else:
                    docs.append(parsed)
    return docs[: b.max_resources]


def load_manifests_file(path: str | Path, budgets: Budgets | None = None) -> list[dict[str, Any]]:
    b = budgets or Budgets()
    return parse_k8s_manifests(bounded_read_text(path, b.max_bytes, operation="load_manifests_file"), source_label=str(path), budgets=b)
