"""Passive Phase 8 AI model artifacts & pickle AST security orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._ml_models import inspect_gguf_file, inspect_safetensors_file
from ._ml_pickle import inspect_pickle_or_pt_bytes
from .envelope import build_envelope, make_artifact
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, sanitize_path, sha256_file


def inspect_model_artifact(path: str | Path, *, hash_mode: str = "header", budgets: Budgets | None = None) -> dict[str, Any]:
    """Zero-copy GGUF v2/v3 or safetensors header/tensor inspector."""
    b = budgets or Budgets()
    p = Path(path)
    if not p.is_file():
        raise TargetFailure("selection", f"Target file does not exist: {sanitize_path(p)}", path=sanitize_path(p))
    file_size = p.stat().st_size
    with p.open("rb") as fh:
        magic4 = fh.read(4)
    if magic4 == b"GGUF":
        full_sha, kind, summary, facets, sigs = inspect_gguf_file(p, hash_mode=hash_mode, budgets=b)
    elif p.suffix.lower() == ".safetensors" or file_size >= 8:
        full_sha, kind, summary, facets, sigs = inspect_safetensors_file(p, hash_mode=hash_mode, budgets=b)
    else:
        raise TargetFailure("unrecognized", "Expected GGUF or safetensors model artifact", format="model")

    art = {
        "path": sanitize_path(p),
        "sha256": full_sha,
        "size_bytes": file_size,
        "detected_kind": kind,
        "mime_type": "application/octet-stream",
        "magic_summary": summary,
        "polyglot_warnings": [],
    }
    return build_envelope(artifact=art, facets={f["name"]: f for f in facets}, signatures=sigs, tool="model_audit.model", budgets=b)


def audit_pickle_artifact(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Passively audit .pkl/.pickle or PyTorch .pt/.pth ZIP streams via stdlib pickletools without unpickling."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="pickle_audit")
    digest = sha256_file(p, max_bytes=b.max_bytes, operation="pickle_hash")
    kind, summary, facets, sigs = inspect_pickle_or_pt_bytes(raw, budgets=b)
    art = make_artifact(sanitize_path(p), digest, len(raw), kind, summary)
    return build_envelope(artifact=art, facets={f["name"]: f for f in facets}, signatures=sigs, tool="model_audit.pickle", budgets=b)
