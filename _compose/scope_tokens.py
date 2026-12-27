"""Pure-stdlib token-normalized scope classifier shared across _compose surfaces.

Splits declared scope strings on ``_``, ``-``, and whitespace, case-folds each
token, and performs **exact component** matching against whole/fleet scope
indicators (plus exact collapsed compound keys like ``sitewide``/``fleetwide``).

Exact-component matching ensures:
- ``entire_dataset``, ``entire-dataset``, ``Full Dataset``, ``total``,
  ``whole_view``, ``fleet-wide`` all match as fleet/whole scope claims.
- Unrelated derivatives like ``totality``, ``fulfillment``, or
  ``subset_sample`` do **not** false-positive.
"""

from __future__ import annotations

import re

_SCOPE_SPLIT_RX = re.compile(r"[\s_\-]+")
_NON_ALNUM_RX = re.compile(r"[^a-z0-9]")

# Required exact component tokens (case-folded).
FLEET_WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "whole",
        "entire",
        "total",
        "full",
        "fleet",
        "all",
        "universe",
        "global",
        "complete",
        "everything",
    }
)

# Spaceless/compound forms whose tokens split differently (e.g. "site-wide").
FLEET_WHOLE_COMPOUND_KEYS: frozenset[str] = frozenset(
    {
        "fleetwide",
        "sitewide",
        "wholefleet",
        "entirefleet",
        "wholesystem",
        "allrows",
        "alltables",
        "alldatasets",
        "allsurfaces",
        "alltasks",
        "allqueues",
        "alldocuments",
        "allpassages",
        "allartifacts",
        "allbuckets",
        "allpoints",
        "everything",
        "fulldataset",
        "entiredataset",
        "wholedataset",
    }
)

WHOLE_DOCUMENT_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "document",
        "doc",
        "all",
        "complete",
        "full",
        "entire",
        "whole",
        "total",
        "everything",
    }
)

WHOLE_DOCUMENT_COMPOUND_KEYS: frozenset[str] = frozenset(
    {
        "document",
        "allpassages",
        "fulldocument",
        "entiredocument",
        "wholedocument",
        "totaldocument",
        "everything",
    }
)

_DOCUMENT_QUALIFIERS: frozenset[str] = frozenset({"document", "doc", "page", "pages", "passages"})


def normalize_scope_tokens(raw: str) -> tuple[str, ...]:
    """Split on '_', '-', and whitespace, case-fold, and strip edge punctuation."""
    parts: list[str] = []
    for chunk in _SCOPE_SPLIT_RX.split(raw.strip().lower()):
        cleaned = _NON_ALNUM_RX.sub("", chunk)
        if cleaned:
            parts.append(cleaned)
    return tuple(parts)


def collapsed_scope_key(raw: str) -> str:
    """Collapse a scope string to lowercase ASCII alphanumerics."""
    return _NON_ALNUM_RX.sub("", raw.lower())


def is_fleet_whole_scope(raw: str | None) -> bool:
    """Return True iff *raw* claims fleet/whole/entire/total/full/all/universe/global/complete scope."""
    if not isinstance(raw, str):
        return False
    tokens = normalize_scope_tokens(raw)
    if not tokens:
        return False
    if any(tok in FLEET_WHOLE_SCOPE_TOKENS for tok in tokens):
        return True
    return collapsed_scope_key(raw) in FLEET_WHOLE_COMPOUND_KEYS


def is_spatial_fleet_whole_scope(raw: str | None) -> bool:
    """Fleet-whole classifier for single-document surfaces (distinguishes ``full_document``)."""
    if not isinstance(raw, str):
        return False
    tokens = normalize_scope_tokens(raw)
    if not tokens:
        return False
    token_set = frozenset(tokens)
    if token_set & _DOCUMENT_QUALIFIERS and not (token_set & frozenset({"fleet", "global", "universe"})):
        collapsed = collapsed_scope_key(raw)
        if collapsed in ("fleetwide", "sitewide", "wholefleet", "entirefleet", "wholesystem", "alldocuments", "allsurfaces"):
            return True
        return False
    return is_fleet_whole_scope(raw)


def is_whole_document_scope(raw: str | None) -> bool:
    """Return True iff *raw* claims whole-document extraction coverage."""
    if not isinstance(raw, str):
        return False
    tokens = normalize_scope_tokens(raw)
    if not tokens:
        return False
    if any(tok in WHOLE_DOCUMENT_SCOPE_TOKENS for tok in tokens):
        return True
    return collapsed_scope_key(raw) in WHOLE_DOCUMENT_COMPOUND_KEYS
