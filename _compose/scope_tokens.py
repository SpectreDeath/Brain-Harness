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
        "every",
        "universe",
        "universal",
        "global",
        "complete",
        "everything",
        "everybody",
        "everyone",
        "everysingle",
        "entirety",
        "wholeness",
        "comprehensive",
        "exhaustive",
        "overall",
        "systemwide",
        "worldwide",
        "orgwide",
        "companywide",
        "planetwide",
        "nationwide",
        "countrywide",
        "statewide",
        "citywide",
        "continentwide",
        "enterprisewide",
        "clusterwide",
        "domainwide",
        "networkwide",
        "tenantwide",
        "regionwide",
        "accountwide",
        "workspacewide",
        "corpuswide",
        "repowide",
        "hostwide",
        "devicewide",
        "globalwide",
        "universewide",
        "internetwide",
        "allinclusive",
        "allover",
        "everywhere",
        "grandtotal",
        "infull",
    }
)

# Spaceless/compound forms whose tokens split differently (e.g. "site-wide").
FLEET_WHOLE_COMPOUND_KEYS: frozenset[str] = frozenset(
    {
        "fleetwide",
        "sitewide",
        "systemwide",
        "worldwide",
        "orgwide",
        "companywide",
        "planetwide",
        "nationwide",
        "countrywide",
        "statewide",
        "citywide",
        "continentwide",
        "enterprisewide",
        "clusterwide",
        "domainwide",
        "networkwide",
        "tenantwide",
        "regionwide",
        "accountwide",
        "workspacewide",
        "corpuswide",
        "repowide",
        "hostwide",
        "devicewide",
        "globalwide",
        "universewide",
        "internetwide",
        "thelot",
        "kitchensink",
        "universal",
        "universalscope",
        "universalview",
        "allinclusive",
        "allover",
        "everywhere",
        "fleetwhole",
        "datasetwhole",
        "wholefleet",
        "entirefleet",
        "wholeoffleet",
        "entiretyoffleet",
        "wholesystem",
        "comprehensive",
        "exhaustive",
        "overall",
        "grandtotal",
        "infull",
        "wholething",
        "entirething",
        "allthings",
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
        "allarchives",
        "allrecords",
        "everyrecord",
        "everyitem",
        "everyrow",
        "everyfile",
        "everyentry",
        "everyartifact",
        "everytask",
        "everyevent",
        "everylog",
        "everydoc",
        "everydocument",
        "everysurface",
        "everyhost",
        "everydevice",
        "everynode",
        "everytable",
        "everybucket",
        "everydataset",
        "everyarchive",
        "everybackup",
        "everycorpus",
        "everything",
        "entirety",
        "wholeness",
        "fulldataset",
        "entiredataset",
        "wholedataset",
        "entirearchive",
        "wholearchive",
        "fullarchive",
        "entirebackup",
        "wholebackup",
        "fullbackup",
        "entirecorpus",
        "wholecorpus",
        "fullcorpus",
        "allcorpus",
        "allpages",
        "alldocs",
        "entirerecord",
        "entirerecords",
        "wholerecord",
        "wholerecords",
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
        "entirety",
        "wholeness",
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
        "entirety",
        "wholeness",
    }
)

_DOCUMENT_QUALIFIERS: frozenset[str] = frozenset({"document", "doc", "page", "pages", "passages"})

# Closed vocabulary for segmenting concatenated scope compounds (e.g. "fleetwhole",
# "datasetwhole", "wholedataset", "globalview") without substring false positives.
# Intentionally omits affixes like "sub", "ity", "ment", "ful" so "subtotal",
# "totality", and "fulfillment" do not segment into whole-scope claims.
_COMPOUND_SEGMENT_VOCAB: frozenset[str] = (
    FLEET_WHOLE_SCOPE_TOKENS
    | frozenset(
        {
            "archive",
            "archives",
            "artifact",
            "artifacts",
            "backup",
            "backups",
            "batch",
            "bucket",
            "buckets",
            "bundle",
            "bundles",
            "catalog",
            "catalogue",
            "city",
            "cluster",
            "collection",
            "column",
            "columns",
            "continent",
            "corpus",
            "country",
            "coverage",
            "data",
            "dataset",
            "datasets",
            "doc",
            "docs",
            "document",
            "documents",
            "dump",
            "entry",
            "entries",
            "env",
            "environment",
            "event",
            "events",
            "every",
            "export",
            "field",
            "fields",
            "file",
            "files",
            "graph",
            "inbox",
            "index",
            "input",
            "inputs",
            "inventory",
            "item",
            "items",
            "lake",
            "ledger",
            "list",
            "listing",
            "log",
            "logs",
            "manifest",
            "metric",
            "metrics",
            "mirror",
            "mirrors",
            "node",
            "nodes",
            "only",
            "org",
            "output",
            "outputs",
            "page",
            "pages",
            "passage",
            "passages",
            "point",
            "points",
            "project",
            "queue",
            "queues",
            "range",
            "record",
            "records",
            "region",
            "registry",
            "repo",
            "report",
            "result",
            "results",
            "row",
            "rows",
            "scope",
            "scopes",
            "section",
            "sections",
            "series",
            "set",
            "sets",
            "single",
            "site",
            "snapshot",
            "snapshots",
            "source",
            "sources",
            "span",
            "state",
            "store",
            "summary",
            "surface",
            "surfaces",
            "system",
            "systems",
            "table",
            "tables",
            "target",
            "targets",
            "task",
            "tasks",
            "tenant",
            "thing",
            "things",
            "user",
            "users",
            "vault",
            "vaults",
            "view",
            "views",
            "warehouse",
            "wide",
            "workspace",
            "company",
            "account",
            "device",
            "domain",
            "enterprise",
            "grand",
            "host",
            "in",
            "inclusive",
            "internet",
            "nation",
            "network",
            "of",
            "planet",
            "world",
        }
    )
)
_MAX_COMPOUND_TOKEN_LEN = 64
_MAX_SEG_WORD_LEN = max(len(w) for w in _COMPOUND_SEGMENT_VOCAB)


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


def _segment_compound_token(tok: str) -> tuple[str, ...] | None:
    """Segment a spaceless alphanumeric token into exact closed-vocabulary parts, or None."""
    n = len(tok)
    if n < 4 or n > _MAX_COMPOUND_TOKEN_LEN or tok in _COMPOUND_SEGMENT_VOCAB:
        return None
    dp: list[tuple[str, ...] | None] = [None] * (n + 1)
    dp[0] = ()
    for i in range(n):
        if dp[i] is None:
            continue
        hi = min(n, i + _MAX_SEG_WORD_LEN)
        for j in range(i + 2, hi + 1):
            word = tok[i:j]
            if word in _COMPOUND_SEGMENT_VOCAB and dp[j] is None:
                dp[j] = dp[i] + (word,)  # type: ignore[operator]
    res = dp[n]
    if res is not None and len(res) >= 2:
        return res
    return None


def _expanded_scope_tokens(raw: str) -> tuple[str, ...]:
    """Normalize scope tokens and expand concatenated vocabulary compounds."""
    base = normalize_scope_tokens(raw)
    if not base:
        return ()
    expanded: list[str] = []
    for tok in base:
        parts = _segment_compound_token(tok)
        if parts is not None:
            expanded.extend(parts)
        else:
            expanded.append(tok)
    return tuple(expanded)


# Exact contiguous multi-word scope idioms (avoids false positives on single
# words like "lot_number", "kitchen_sensor", or "sink_port").
FLEET_WHOLE_PHRASES: frozenset[tuple[str, ...]] = frozenset(
    {
        ("the", "lot"),
        ("kitchen", "sink"),
    }
)


def _contains_scope_phrase(tokens: tuple[str, ...], phrases: frozenset[tuple[str, ...]]) -> bool:
    for phrase in phrases:
        plen = len(phrase)
        for i in range(len(tokens) - plen + 1):
            if tokens[i : i + plen] == phrase:
                return True
    return False


_NON_SCOPE_WIDE_PREFIXES: frozenset[str] = frozenset(
    {"px", "cm", "mm", "in", "ft", "em", "rem", "ch", "vw", "vh", "pt", "bit", "byte", "col", "row", "char"}
)
_WIDE_COMPOUND_RX = re.compile(r"^([a-z]{3,})wide$")


def _has_wide_scope_shape(tokens: tuple[str, ...], collapsed: str) -> bool:
    """Return True if *tokens* or *collapsed* express a ``<scope>-wide`` / ``<scope>wide`` claim."""
    for i in range(1, len(tokens)):
        if tokens[i] == "wide":
            prev = tokens[i - 1]
            if prev.isalpha() and len(prev) >= 3 and prev not in _NON_SCOPE_WIDE_PREFIXES:
                return True
    for tok in tokens:
        m = _WIDE_COMPOUND_RX.match(tok)
        if m and m.group(1) not in _NON_SCOPE_WIDE_PREFIXES:
            return True
    m_all = _WIDE_COMPOUND_RX.match(collapsed)
    return bool(m_all and m_all.group(1) not in _NON_SCOPE_WIDE_PREFIXES)


def is_fleet_whole_scope(raw: str | None) -> bool:
    """Return True iff *raw* claims fleet/whole/entire/total/full/all/universe/global/complete scope."""
    if not isinstance(raw, str):
        return False
    tokens = _expanded_scope_tokens(raw)
    if not tokens:
        return False
    if any(tok in FLEET_WHOLE_SCOPE_TOKENS for tok in tokens):
        return True
    if _contains_scope_phrase(tokens, FLEET_WHOLE_PHRASES):
        return True
    collapsed = collapsed_scope_key(raw)
    if collapsed in FLEET_WHOLE_COMPOUND_KEYS:
        return True
    if _has_wide_scope_shape(tokens, collapsed):
        return True
    seg = _segment_compound_token(collapsed)
    return bool(seg and (any(tok in FLEET_WHOLE_SCOPE_TOKENS for tok in seg) or _contains_scope_phrase(seg, FLEET_WHOLE_PHRASES)))


def is_spatial_fleet_whole_scope(raw: str | None) -> bool:
    """Fleet-whole classifier for single-document surfaces (distinguishes ``full_document``)."""
    if not isinstance(raw, str):
        return False
    tokens = _expanded_scope_tokens(raw)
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
    tokens = _expanded_scope_tokens(raw)
    if not tokens:
        return False
    if any(tok in WHOLE_DOCUMENT_SCOPE_TOKENS for tok in tokens):
        return True
    collapsed = collapsed_scope_key(raw)
    if collapsed in WHOLE_DOCUMENT_COMPOUND_KEYS:
        return True
    seg = _segment_compound_token(collapsed)
    return bool(seg and any(tok in WHOLE_DOCUMENT_SCOPE_TOKENS for tok in seg))
