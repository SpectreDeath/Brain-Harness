"""Permanent encoding hygiene guard for _compose modules (prevents UTF-8 BOM / CRLF regressions)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_DIR = REPO_ROOT / "_compose"
UTF8_BOM = b"\xef\xbb\xbf"
MODEL_CHAT_MODULES = (
    "model_http.py",
    "model_registry.py",
    "model_chat.py",
    "model_ledger.py",
    "dashboard.py",
    "_dashboard_ui.py",
)


def _check_file(path: Path, *, forbid_crlf: bool = False) -> list[str]:
    issues: list[str] = []
    raw = path.read_bytes()
    if raw.startswith(UTF8_BOM):
        issues.append(f"{path.name}: starts with UTF-8 BOM (U+FEFF)")
    if forbid_crlf and b"\r\n" in raw:
        issues.append(f"{path.name}: contains CRLF line endings (expected LF)")
    try:
        text = raw.decode("utf-8")
        ast.parse(text, filename=str(path))
    except (UnicodeDecodeError, SyntaxError) as exc:
        issues.append(f"{path.name}: failed UTF-8/AST parse: {exc}")
    return issues


def test_no_compose_module_has_utf8_bom() -> None:
    issues: list[str] = []
    for path in sorted(COMPOSE_DIR.glob("*.py")):
        issues.extend(_check_file(path, forbid_crlf=False))
    assert issues == [], "\n".join(issues)


def test_model_chat_modules_are_utf8_no_bom_and_lf_only() -> None:
    issues: list[str] = []
    for name in MODEL_CHAT_MODULES:
        issues.extend(_check_file(COMPOSE_DIR / name, forbid_crlf=True))
    assert issues == [], "\n".join(issues)


@pytest.mark.parametrize("payload,forbid_crlf,expected_substr", [
    (UTF8_BOM + b"x = 1\n", False, "UTF-8 BOM"),
    (b"x = 1\r\n", True, "CRLF"),
    (UTF8_BOM + b"x = 1\r\n", True, "UTF-8 BOM"),
])
def test_encoding_guard_catches_bom_and_crlf(tmp_path: Path, payload: bytes, forbid_crlf: bool, expected_substr: str) -> None:
    bad = tmp_path / "bad_mod.py"
    bad.write_bytes(payload)
    issues = _check_file(bad, forbid_crlf=forbid_crlf)
    assert any(expected_substr in msg for msg in issues), issues
