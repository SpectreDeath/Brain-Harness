"""Pure-stdlib re-export of canonical Subjective Logic ``opinion/1`` from ``_compose.opinions``."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "opinions.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.opinions import (  # noqa: E402
    OPINION_SCHEMA,
    Opinion,
    _EPS,
    _clamp01,
    _derive_counts,
    _round_simplex,
    averaging_fuse,
    conjoin,
    cumulative_fuse,
    discount,
    from_evidence,
    from_point_unknown_depth,
    gate_opinion,
    vacuous,
    vacuous_discount,
)

__all__ = [
    "OPINION_SCHEMA",
    "Opinion",
    "averaging_fuse",
    "conjoin",
    "cumulative_fuse",
    "discount",
    "from_evidence",
    "from_point_unknown_depth",
    "gate_opinion",
    "vacuous",
    "vacuous_discount",
]
