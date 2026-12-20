"""Abstract PluginArchetype strategy interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
import keyword
import re
from typing import TYPE_CHECKING

from harness.plugins.manifest import PluginManifest

if TYPE_CHECKING:
    from harness.creator.scaffold import ScaffoldOptions

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_JS_RESERVED_WORDS: frozenset[str] = frozenset({
    "await", "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "enum", "eval", "export", "extends", "false",
    "finally", "for", "function", "if", "implements", "import", "in",
    "instanceof", "interface", "let", "new", "null", "package", "private",
    "protected", "public", "return", "static", "super", "switch", "this",
    "throw", "true", "try", "typeof", "var", "void", "while", "with", "yield",
    "arguments",
})


def validate_identifier(name: str, *, label: str = "identifier", lang: str = "python") -> str:
    """Reject tool/symbol names that are not safe, non-keyword identifiers."""
    if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
        raise ValueError(f"Unsafe {label}: {name!r}")
    if keyword.iskeyword(name) or (lang.lower() != "python" and name in _JS_RESERVED_WORDS):
        raise ValueError(f"Unsafe {label} (reserved keyword): {name!r}")
    return name


def safe_class_stem(name: str) -> str:
    """Build a valid PascalCase Python identifier stem from a plugin name."""
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", str(name)) if p]
    stem = "".join(p[:1].upper() + p[1:] for p in parts)
    if not stem or stem[0].isdigit():
        stem = f"Plugin{stem}"
    return validate_identifier(stem, label="class stem")


def js_comment_text(value: str) -> str:
    """Neutralize block-comment termination, ASCII newlines, and Unicode line terminators in JS/TS comments."""
    return (
        str(value)
        .replace("*/", "* /")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\u2028", " ")
        .replace("\u2029", " ")
    )


class PluginArchetype(ABC):
    """Abstract strategy for generating plugin manifests, source code, and tests."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique archetype preset identifier (e.g., 'general', 'tool', 'api_wrapper')."""

    @property
    def description(self) -> str:
        """Human-readable archetype description."""
        return f"Archetype preset for {self.name}"

    @abstractmethod
    def generate_manifest(self, options: ScaffoldOptions) -> PluginManifest:
        """Generate a validated PluginManifest."""

    @abstractmethod
    def generate_entrypoint_code(self, options: ScaffoldOptions) -> str:
        """Generate entrypoint source code."""

    @abstractmethod
    def generate_test_code(self, options: ScaffoldOptions) -> str:
        """Generate unit test code."""

    @abstractmethod
    def generate_project_config(self, options: ScaffoldOptions) -> tuple[str, str]:
        """Generate package/requirements configuration (filename, content)."""

    def generate_extra_files(self, options: ScaffoldOptions) -> dict[str, str]:
        """Generate optional auxiliary files (relative_path -> file_content)."""
        return {}


__all__ = [
    "PluginArchetype",
    "js_comment_text",
    "safe_class_stem",
    "validate_identifier",
]
