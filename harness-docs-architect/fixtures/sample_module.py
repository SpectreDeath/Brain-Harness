"""Synthetic service module used for AST-to-Markdown doc sync fixtures."""


class DocumentIndex:
    """In-memory index for architecture artifacts."""

    def build_snapshot(self, root_name: str) -> str:
        """Create a deterministic snapshot identifier."""
        return f"snap:{root_name}"


def verify_links(doc_count: int) -> bool:
    """Verify link integrity across documents."""
    return doc_count >= 0
