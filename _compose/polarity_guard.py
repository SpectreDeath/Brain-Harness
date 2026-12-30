"""Pure-stdlib closed-set polarity & obfuscated-shape guard shared across Synthadoc gates.

Why closed-set instead of a negation/hedge word list:
Word-list denylists leak whenever a probe substitutes an unseen hedge, minimizer,
modal, or negation synonym. This module inverts the check:

- ``"affirmed"`` is a **closed set**. A text reads ``"affirmed"`` only when:
  1. It is not degenerate (empty, placeholder, low-entropy, repeated token).
  2. It contains no unknown/undecodable obfuscated or encoded payload.
  3. Every encoded variant that *does* decode (percent-encoding, ``\\xNN``,
     ``\\uNNNN``, HTML entities, base64) is itself ``"affirmed"``.
  4. It contains no negation marker, conditional/question/hedge punctuation,
     or double/mixed negation.
  5. **Every** word token in every clause belongs to the declared closed
     affirmed vocabulary for the role (plus optional caller-supplied domain
     tokens and strict generic identifier shapes like ``Case-A`` / ``Subject-1``).

- ``"negated"`` requires a single plain explicit negation marker in a clause
  with no hedging/minimizing/unknown modifier alongside it (so plain negated
  text continues to block/exclude cleanly, while hedged/minimized/double-negated
  or unseen-word phrasing stays ``"ambiguous"`` / unknown).

- Anything else — hedged, minimized, double-negated, mixed, encoded-unknown,
  or unrecognized polarity shape — returns ``"ambiguous"`` with a non-leaking
  shape tag (never echoing raw secret-bearing text).

Zero third-party dependencies. Never executes input text.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass
import html
import quopri
import re
import unicodedata
from urllib.parse import unquote

_QUOTE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\u2060": "",
        "\ufeff": "",
    }
)

_WORD_RE = re.compile(r"[a-z0-9'\-]+")
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$)|!\s*)")
_PCT_ENCODE_RE = re.compile(r"%[0-9a-fA-F]{2}")
_HEX_ESCAPE_RE = re.compile(r"(?:\\x[0-9a-fA-F]{2})+")
_UNI_ESCAPE_RE = re.compile(r"(?:\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8})+")
_HTML_ENTITY_RE = re.compile(r"(?:&#(?:x[0-9a-fA-F]+|\d+);|&[a-zA-Z]{2,8};){1,}")
_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/=_\-])(?:[A-Za-z0-9+/_\-]{2,}={1,2}|[A-Za-z0-9+/_\-]{8,})(?![A-Za-z0-9+/=_\-])")
_BASE32_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9=])[A-Z2-7]{8,}={0,6}(?![A-Za-z0-9=])")
_HEX_BLOB_RE = re.compile(r"(?<![A-Za-z0-9_:\-])[0-9a-fA-F]{8,}(?![A-Za-z0-9_:\-])")
_HEX_SEP_RE = re.compile(r"(?:0x[0-9a-fA-F]{2}(?:[\s,:;\-]+\s*0x[0-9a-fA-F]{2}){2,}|[0-9a-fA-F]{2}(?:[:\s\-][0-9a-fA-F]{2}){3,})")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad]")
_QP_BYTE_RE = re.compile(r"=[0-9A-Fa-f]{2}")
_QP_SOFTBREAK_RE = re.compile(r"=\r?\n")
_SMART_PUNCT_CHARS: frozenset[str] = frozenset(
    "\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\u2010\u2011\u2012\u2013\u2014"
)
_LETTER_SPACED_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z](?:[ \t._\-/]+[A-Za-z]){2,})(?![A-Za-z0-9])")
_PLAIN_LOWER_SLUG_RE = re.compile(r"^[a-z0-9]+(?:[_\-./][a-z0-9]+)*$")
_REPEATED_CHAR_RE = re.compile(r"^(.)\1{2,}$")
_SHA256_EXACT_RE = re.compile(r"^(?:sha256:)?[0-9a-fA-F]{64}$")
_COMPOUND_KEY_EXPR_RE = re.compile(r"^[a-z][a-z0-9_]*\+[a-z][a-z0-9_]*(?:\+[a-z][a-z0-9_]*)*$")
_MAX_DECODE_ROUNDS = 4
_MAX_DECODE_VARIANTS = 24
_MAX_DECODE_LEN = 8192
_GENERIC_ID_TOKEN_RE = re.compile(
    r"^(?:case|subject|page|src|source|claim|subq|sq|peer|item|doc|node|run|inv|purp|dec|warn|rep|gap|ev|bundle|export|dest|fmt|span|concept|vocab|cand|term|ambig|pick|desc|onto|rule|rel|borrow|coin|drift|fork|ovlp|spec|reach|model|local|syn|prop|con|inst|chk|rung|guard|cq|ans|sess|elem|bud|qcls|bsk|imp|rt|rc|voc|ver|dig|prv|rol|tbi|vom|map|tgt|st|tt|sv|tv|mk|unm|unk|stl|cyc)-[a-z0-9][a-z0-9\-]*$"
)

# Canonical plain negation markers (single occurrence = 'negated'; >=2 = 'ambiguous').
_PLAIN_NEG_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"no\s+longer|fails?\s+to|failed\s+to|refrains?\s+from|refrained\s+from|"
    r"do\s+not|does\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|would\s+not|should\s+not|must\s+not|can\s+not|cannot|could\s+not|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't|"
    r"shouldn't|mustn't|couldn't|can't|haven't|hasn't|hadn't|"
    r"not|never|none|neither|nor|no|without|"
    r"unable\s+to|refuse[sd]?\s+to|avoid(?:s|ed|ing)?|"
    r"forbid(?:s|den)?|prohibit(?:s|ed|ing)?|disallow(?:s|ed)?|"
    r"outside\s+scope|out\s+of\s+scope|off[\s\-]domain|"
    r"exclude[sd]?|excluding|skip(?:s|ped|ping)?|omit(?:s|ted|ting)?|"
    r"unapproved|unauthorized|lacks?|lacking"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)

# Structural hedge / uncertainty / conditional characters inside a clause.
_HEDGE_PUNCT_RE = re.compile(r"[?~±]")

# Mechanism-based qualifier / deferral / privative / status-tag detectors used
# when strict_affirmed=True (no synonym denylist chasing).
_STRICT_DEFERRED_PASSIVE_RE = re.compile(r"\bto\s+be\s+[a-z]+(?:ed|en|d)\b", re.IGNORECASE)
_STRICT_CONDITIONAL_FRAME_RE = re.compile(r"\b(?:subject|contingent|dependent|conditional)\s+(?:to|on|upon)\b", re.IGNORECASE)
_STRICT_PENDING_FRAME_RE = re.compile(
    r"\b(?:pending|awaiting|under)\s+(?:review|approval|confirmation|verification|audit|check|decision|resolution|validation|completion|edit|revision)\b",
    re.IGNORECASE,
)
_STRICT_PRIVATIVE_FRAME_RE = re.compile(
    r"\b(?:absent|missing|barred|blocked|banned|denied|revoked|severed|detached|stripped|lacking|void|devoid|bereft|free)\s+(?:from|of|in)\b"
    r"|\b(?:link|edge|path|term|source|record|evidence|actor|check|bound|binding|mapping|access|permission|constraint|checker|boundary|fact|facts|relation|element)\s+"
    r"(?:absent|missing|gone|lost|dropped|broken|severed|cut|void|empty|pending|deferred|draft|lacking|omitted|barred)\b",
    re.IGNORECASE,
)
_PRIVATIVE_PREFIX_RE = re.compile(r"^(?:un|dis|non|im|ir|il|in)[a-z]{4,}$")
_POSITIVE_PREFIX_WORDS: frozenset[str] = frozenset(
    {
        "unique", "unit", "units", "union", "under", "into", "index", "indexed",
        "individual", "individuals", "independent", "independently", "independence",
        "initial", "initially", "input", "inputs", "instance", "instances",
        "interface", "interfaces", "internal", "interpret", "intact", "integrity",
        "include", "includes", "included", "including", "inclusive", "incoming", "increase",
        "increases", "increased", "inferred", "inference", "info", "inform",
        "information", "inline", "inner", "insert", "inserted", "inspect",
        "inspected", "install", "installed", "instead", "instrument", "intend",
        "intended", "intent", "interact", "invariant", "inventory", "involve",
        "involved", "display", "distinct", "distributed", "direct", "directly",
        "direction", "directional", "discrete", "disclosed", "discover", "dispatch",
        "distance", "import", "imports", "imported", "importable", "immutable",
        "impact", "implement", "implemented", "implicit", "imply", "implies",
        "improve", "improved", "illuminate", "illustration", "disjoint", "ingest",
        "ingested", "ingesting", "ingestion", "indicator", "indicate", "indicates",
        "indicated", "inside", "interval", "interoperability", "disambiguate",
        "disambiguated", "distinguish", "distinguished", "distinguishes",
    }
)
# Words that are valid in gap/warning descriptions (role='generic') but must
# NEVER appear inside a strict closed-set affirmed claim/answer/polarity text.
_STRICT_DISALLOWED_WORDS: frozenset[str] = frozenset(
    {
        "draft", "pending", "provisional", "tentative", "preliminary", "review",
        "missing", "absent", "unknown", "ambiguous", "stale", "partial",
        "incomplete", "insufficient", "invalid", "invalidated", "mismatch",
        "mismatched", "conflict", "conflicts", "contradicted", "contradiction",
        "gap", "gaps", "thin", "disputed", "contestable", "debatable",
        "exaggerated", "overstated", "superlative", "fabricated", "barred",
        "blocked", "denied", "revoked", "deleted", "dropped", "deferred",
        "queued", "skipped", "omitted", "excluded", "disabled", "deprecated",
        "expired", "superseded", "placeholder", "todo", "tbd", "wip",
        "unverified", "unlinked", "disconnected", "unconfirmed", "unapproved",
        "unauthorized", "unanswered", "unmapped", "unmatched", "unpicked",
        "unresolved", "unavailable", "unreachable", "unsupported", "unqualified",
        "unsubstantiated", "unfounded", "unchecked", "untrusted", "untested",
        "unreviewed", "ungrounded", "unbounded", "severed", "detached",
        "broken", "gone", "lost", "void", "devoid", "bereft", "maybe",
        "perhaps", "possibly", "probably", "likely", "unlikely", "roughly",
        "approximately", "supposedly", "allegedly", "ostensibly", "arguably",
        "assumed", "presumed", "tentatively", "provisionally", "conditionally",
        "partially", "barely", "marginally", "mostly", "nearly", "almost",
        "apparently", "seemingly", "reportedly", "rumored", "caveat", "caveats",
        # Privative, loss, negative, and non-affirmed status words present in
        # generic/gap descriptions that must NEVER pass strict_affirmed=True.
        "blocking", "blocks", "collapse", "defer", "demote", "demoted",
        "demotion", "diff", "differ", "differing", "differs", "diffs",
        "drift", "drifted", "drop", "drops", "exceeded", "exceeds",
        "exhausted", "fork", "forked", "insufficiency", "lacked", "negative",
        "outside", "overwrite", "overwritten", "paused", "reject", "rejected",
        "reported", "separated", "silent", "truncated", "truncation",
        "violation", "violations", "warning", "warnings", "none", "capped", "cap",
    }
)

STRICT_DISALLOWED_WORDS: frozenset[str] = _STRICT_DISALLOWED_WORDS


def has_hedge_or_privative_modifier(
    text: str,
    *,
    allow_words: frozenset[str] = frozenset(),
    allow_question_mark: bool = False,
) -> str | None:
    """Return a non-leaking structural tag if text contains any hedge, deferral,
    conditional, privative frame, privative-prefixed word, or non-affirmed status word.
    """
    norm = normalize_surface(text)
    if allow_question_mark:
        if re.search(r"[~±]|\?{2,}", norm):
            return "hedge_punctuation"
    elif _HEDGE_PUNCT_RE.search(norm):
        return "hedge_punctuation"
    if _STRICT_DEFERRED_PASSIVE_RE.search(norm):
        return "deferred_passive_infinitive"
    if _STRICT_CONDITIONAL_FRAME_RE.search(norm):
        return "conditional_qualifier_frame"
    if _STRICT_PENDING_FRAME_RE.search(norm):
        return "pending_qualifier_frame"
    if _STRICT_PRIVATIVE_FRAME_RE.search(norm):
        return "privative_predicate_frame"
    for tok in (t.strip("'-") for t in _WORD_RE.findall(norm)):
        if not tok or tok in allow_words:
            continue
        if tok in _STRICT_DISALLOWED_WORDS:
            return "disallowed_status_or_hedge_modifier"
        if _PRIVATIVE_PREFIX_RE.match(tok) and tok not in _POSITIVE_PREFIX_WORDS:
            return "privative_prefix_modifier"
    return None

_DEGENERATE_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "na",
        "n",
        "a",
        "none",
        "null",
        "nil",
        "ok",
        "okay",
        "x",
        "xx",
        "xxx",
        "yyy",
        "zzz",
        "placeholder",
        "lorem",
        "ipsum",
        "dolor",
        "sit",
        "amet",
        "consectetur",
        "adipiscing",
        "elit",
        "sed",
        "do",
        "eiusmod",
        "tempor",
        "incididunt",
        "ut",
        "labore",
        "et",
        "dolore",
        "magna",
        "aliqua",
        "asdf",
        "asdasd",
        "asdfg",
        "asdfgh",
        "asdfghj",
        "asdfghjkl",
        "qwerty",
        "qwertyui",
        "zxcv",
        "zxcvbn",
        "jkl",
        "foo",
        "bar",
        "baz",
        "foobar",
        "blah",
        "dummy",
        "stub",
        "sample",
        "test",
        "testing",
    }
)

# Closed factual vocabulary — intentionally contains NO hedges, minimizers,
# modals (may/might/could/would/should/can), epistemic adverbs (allegedly,
# ostensibly, supposedly, arguably, roughly, barely, marginally, etc.), or
# negation-synonyms. Any unlisted word fails closed to 'ambiguous'.
_CORE_FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "and",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "for",
        "from",
        "with",
        "into",
        "as",
        "is",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "be",
        "been",
        "both",
        "all",
        "each",
        "every",
        "its",
        "their",
        "so",
        "after",
        "before",
        "above",
        "below",
        "across",
        "per",
        "over",
        "under",
        "within",
        "relative",
    }
)

_ROLE_VOCAB: dict[str, frozenset[str]] = {
    "generic": _CORE_FUNCTION_WORDS
    | frozenset(
        {
            "source",
            "sources",
            "page",
            "pages",
            "claim",
            "claims",
            "record",
            "records",
            "evidence",
            "declared",
            "scope",
            "domain",
            "purpose",
            "review",
            "reviewed",
            "verified",
            "covered",
            "confirmed",
            "confirms",
            "confirm",
            "verify",
            "verifies",
            "bounded",
            "sealed",
            "meet",
            "bound",
            "matched",
            "matches",
            "matching",
            "explicit",
            "explicitly",
            "count",
            "counts",
            "floor",
            "digest",
            "digests",
            "status",
            "verdict",
            "complete",
            "present",
            "derived",
            "cited",
            "item",
            "items",
            "note",
            "notes",
            "spec",
            "specs",
            "baseline",
            "contract",
            "boundary",
            "boundaries",
            "module",
            "system",
            "architecture",
            "interface",
            "document",
            "documents",
            "documentation",
            "primary",
            "revised",
            "attached",
            "recorded",
            "preserved",
            "intact",
            "stays",
            "noted",
            "carried",
            "provenance",
            "cap",
            "capped",
            "truncation",
            "truncated",
            "conflict",
            "flagged",
            "contradicted",
            "contradiction",
            "prior",
            "new",
            "created",
            "updated",
            "update",
            "create",
            "extends",
            "extended",
            "ingest",
            "ingested",
            "outside",
            "addressed",
            "warning",
            "warnings",
            "overstated",
            "unsupported",
            "unverified",
            "unqualified",
            "unsubstantiated",
            "unfounded",
            "exaggerated",
            "superlative",
            "wording",
            "statement",
            "fact",
            "contestable",
            "disputed",
            "debatable",
            "missing",
            "qualifier",
            "numeric",
            "fabricated",
            "citation",
            "demote",
            "demoted",
            "demotion",
            "independently",
            "independent",
            "threshold",
            "uses",
            "lacked",
            "sub-question",
            "sub-questions",
            "subquestion",
            "subquestions",
            "question",
            "questions",
            "query",
            "queries",
            "compound",
            "decomposed",
            "decomposition",
            "result",
            "results",
            "answer",
            "answers",
            "sufficient",
            "meets",
            "meeting",
            "clears",
            "cleared",
            "exceeds",
            "exceeded",
            "reached",
            "gap",
            "gaps",
            "thin",
            "peer",
            "peers",
            "reachable",
            "unreachable",
            "offline",
            "available",
            "unavailable",
            "confidence",
            "score",
            "scores",
            "search",
            "searches",
            "suggested",
            "proposal",
            "proposals",
            "unique",
            "deduped",
            "lineage",
            "inventory",
            "denominator",
            "reported",
            "honest",
            "partial",
            "open",
            "closed",
            "resolved",
            "unresolved",
            "none",
            "export",
            "exports",
            "exported",
            "exporting",
            "bundle",
            "bundles",
            "format",
            "formats",
            "destination",
            "destinations",
            "root",
            "roots",
            "loop",
            "marker",
            "markers",
            "banner",
            "banners",
            "relabel",
            "relabelled",
            "draft",
            "stale",
            "active",
            "lifecycle",
            "state",
            "states",
            "eligible",
            "eligibility",
            "footnote",
            "footnotes",
            "cost",
            "costs",
            "drop",
            "dropped",
            "drops",
            "re-ingest",
            "reingest",
            "re-ingested",
            "reingested",
            "fresh",
            "independence",
            "collapse",
            "context",
            "dump",
            "full",
            "graph",
            "json",
            "citations",
            "verbatim",
            "disclosed",
            "separated",
            "distinct",
            "strictly",
            "vocabulary",
            "vocabularies",
            "term",
            "terms",
            "concept",
            "concepts",
            "span",
            "spans",
            "candidate",
            "candidates",
            "propose",
            "proposed",
            "proposer",
            "pick",
            "picked",
            "picker",
            "picks",
            "adopt",
            "adopted",
            "adoption",
            "ambiguous",
            "ambiguity",
            "queue",
            "queued",
            "unmatched",
            "ontology",
            "ontologies",
            "edge",
            "edges",
            "rule",
            "rules",
            "data",
            "mapping",
            "mapped",
            "maps",
            "description",
            "descriptions",
            "borrowed",
            "standard",
            "human",
            "selection",
            "selected",
            "select",
            "reject",
            "rejected",
            "defer",
            "deferred",
            "edited",
            "label",
            "labels",
            "equivalence",
            "identity",
            "class",
            "classes",
            "property",
            "properties",
            "constraint",
            "constraints",
            "elicitation",
            "elicited",
            "glossary",
            "taxonomy",
            "schema",
            "skos",
            "foaf",
            "prov",
            "dublin",
            "core",
            "fit",
            "fits",
            "unpicked",
            "accounted",
            "borrow",
            "borrower",
            "borrowing",
            "coin",
            "coined",
            "coiner",
            "coining",
            "local",
            "established",
            "reuse",
            "reused",
            "reusing",
            "definition",
            "definitions",
            "redefinition",
            "redefined",
            "version",
            "versions",
            "versioned",
            "specialist",
            "general",
            "adequate",
            "adequacy",
            "insufficient",
            "insufficiency",
            "overlap",
            "overlaps",
            "overlapping",
            "broader",
            "narrower",
            "mismatch",
            "mismatched",
            "drift",
            "drifted",
            "semantic",
            "semantics",
            "fork",
            "forked",
            "rename",
            "renamed",
            "renaming",
            "reason",
            "reasons",
            "relation",
            "relations",
            "feature",
            "features",
            "required",
            "require",
            "requires",
            "model",
            "models",
            "classification",
            "classified",
            "classify",
            "documented",
            "conflicts",
            "because",
            "since",
            "distinct",
            "silent",
            "flag",
            "audit",
            "audited",
            "guardrail",
            "guardrails",
            "enforce",
            "enforces",
            "enforced",
            "enforcing",
            "enforcement",
            "typed",
            "instance",
            "instances",
            "rung",
            "rungs",
            "ladder",
            "synonym",
            "synonyms",
            "check",
            "checks",
            "checked",
            "valid",
            "validate",
            "validated",
            "validation",
            "range",
            "group",
            "groups",
            "unique",
            "immutable",
            "ordered",
            "nonempty",
            "satisfied",
            "satisfies",
            "promote",
            "promoted",
            "entry",
            "entries",
            "type",
            "types",
            "value",
            "values",
            "entity",
            "entities",
            "link",
            "links",
            "target",
            "targets",
            "subject",
            "object",
            "hierarchy",
            "member",
            "members",
            "role",
            "roles",
            "kg",
            "runtime",
            "bound",
            "facts",
            "attached",
            "competency",
            "session",
            "sessions",
            "resume",
            "resumed",
            "resumable",
            "checkpoint",
            "checkpointed",
            "budget",
            "remaining",
            "exhausted",
            "consumed",
            "consumption",
            "authorized",
            "authorization",
            "temporal",
            "element",
            "elements",
            "binding",
            "bindings",
            "unanswered",
            "answered",
            "positive",
            "negative",
            "ledger",
            "ledgered",
            "coverage",
            "reconciled",
            "reconciles",
            "reconciliation",
            "named",
            "timestamp",
            "order",
            "ordering",
            "active",
            "paused",
            "sequence",
            "parent",
            "asked",
            "verified",
            "valid",
            "declared",
            "basket",
            "baskets",
            "import",
            "imports",
            "imported",
            "importable",
            "reimport",
            "re-import",
            "reexport",
            "re-export",
            "re-exported",
            "round-trip",
            "roundtrip",
            "idempotent",
            "idempotence",
            "standalone",
            "plugin",
            "seam",
            "identical",
            "diff",
            "diffs",
            "differ",
            "differs",
            "differing",
            "overwrite",
            "overwritten",
            "partition",
            "disposition",
            "unchanged",
            "reconcile",
            "reconciling",
            "collected",
            "portable",
            "layer",
            "pass",
            "intended",
            "incoming",
            "existing",
            "resolution",
            "clean",
            "noop",
            "mapping",
            "mappings",
            "mapped",
            "unmapped",
            "cross-vocabulary",
            "target",
            "targets",
            "exact",
            "close",
            "broad",
            "broader",
            "narrow",
            "narrower",
            "related",
            "overlap",
            "overlapping",
            "overlaps",
            "equivalence",
            "equivalent",
            "disjoint",
            "comparison",
            "compared",
            "definition",
            "definitions",
            "properties",
            "property",
            "transitive",
            "transitivity",
            "chain",
            "chains",
            "cycle",
            "cycles",
            "named",
            "stale",
            "bumped",
            "bump",
            "version",
            "versions",
            "version-bound",
            "evidence-bound",
            "accounted",
            "subset",
            "superset",
            "direction",
            "directional",
            "current",
            "invalidated",
            "invalidation",
            "candidate",
            "candidates",
            "score",
            "label",
            "vocabulary",
            "vocabularies",
            "pair",
            "pairs",
            "match",
            "matches",
            "matched",
            "source",
            "sources",
            "unknown",
            "provenance",
            "record",
            "records",
            "basis",
            "review",
            "preserved",
            "shared",
            "unique",
            "concept",
            "concepts",
            "than",
            "placement",
            "placements",
            "door",
            "cardinality",
            "functional",
            "inverse",
            "merge",
            "merges",
            "merged",
            "merging",
            "migration",
            "migrations",
            "migrated",
            "selector",
            "selectors",
            "dialect",
            "dialects",
            "entailment",
            "checker",
            "checkers",
            "prompt",
            "permission",
            "pre-tool",
            "post-tool",
            "prompt-submit",
            "pre-action",
            "action",
            "actions",
            "call",
            "calls",
            "tool",
            "tools",
            "world",
            "open-world",
            "violation",
            "violations",
            "compliant",
            "compliance",
            "allowed",
            "allow",
            "allows",
            "shape",
            "shapes",
            "syntax",
            "syntactic",
            "well-formed",
            "placed",
            "active",
            "named",
            "blocking",
            "blocks",
            "recorded",
            "payload",
            "conforms",
            "inferred",
        }
    ),
    "question": _CORE_FUNCTION_WORDS
    | frozenset(
        {
            "does",
            "do",
            "did",
            "must",
            "precede",
            "precedes",
            "link",
            "links",
            "linked",
            "bound",
            "bind",
            "binding",
            "declared",
            "model",
            "models",
            "record",
            "records",
            "primary",
            "source",
            "sources",
            "provenance",
            "instance",
            "instances",
            "validation",
            "validated",
            "check",
            "checks",
            "checked",
            "authorized",
            "authorization",
            "perform",
            "performed",
            "performing",
            "bounded",
            "domain",
            "action",
            "actions",
            "duplicate",
            "duplicates",
            "identifier",
            "identifiers",
            "unique",
            "entity",
            "entities",
            "relation",
            "relations",
            "role",
            "roles",
            "element",
            "elements",
            "constraint",
            "constraints",
            "required",
            "valid",
            "connecting",
            "connected",
            "connect",
            "represented",
            "capable",
            "human",
            "individual",
            "agent",
            "person",
            "activity",
            "activities",
            "event",
            "events",
            "temporal",
            "order",
            "before",
            "after",
            "simultaneous",
            "scope",
            "version",
            "format",
            "target",
            "subject",
            "object",
            "rule",
            "rules",
            "term",
            "terms",
            "class",
            "classes",
            "type",
            "types",
            "value",
            "values",
            "state",
            "states",
            "status",
            "present",
            "intact",
            "preserved",
            "verified",
            "confirmed",
            "enforced",
            "satisfied",
            "covered",
            "accounted",
            "matched",
            "mapped",
            "reconciled",
        }
    ),
}

# Words allowed specifically inside a plain single-negation clause so e.g.
# "Do not create this page." or "Source is outside scope." stays 'negated'.
_NEG_CLAUSE_EXTRA_VOCAB: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "neither",
        "nor",
        "without",
        "cannot",
        "can",
        "do",
        "does",
        "did",
        "will",
        "would",
        "should",
        "must",
        "could",
        "don't",
        "doesn't",
        "didn't",
        "isn't",
        "aren't",
        "wasn't",
        "weren't",
        "won't",
        "wouldn't",
        "shouldn't",
        "mustn't",
        "couldn't",
        "can't",
        "haven't",
        "hasn't",
        "hadn't",
        "longer",
        "fail",
        "fails",
        "failed",
        "refrain",
        "refrains",
        "refrained",
        "unable",
        "refuse",
        "refuses",
        "refused",
        "avoid",
        "avoids",
        "avoided",
        "avoiding",
        "forbid",
        "forbids",
        "forbidden",
        "prohibit",
        "prohibits",
        "prohibited",
        "disallow",
        "disallows",
        "disallowed",
        "outside",
        "out",
        "off",
        "off-domain",
        "exclude",
        "excludes",
        "excluded",
        "excluding",
        "skip",
        "skips",
        "skipped",
        "skipping",
        "omit",
        "omits",
        "omitted",
        "omitting",
        "unapproved",
        "unauthorized",
        "lack",
        "lacks",
        "lacking",
        "ingesting",
        "creating",
        "updating",
        "merging",
        "merge",
        "overwrite",
        "overwriting",
        "address",
        "fixing",
        "fix",
        "re-promoted",
        "re-promote",
        "repromoted",
        "repromote",
        "flagging",
        "support",
        "raised",
        "raise",
        "remains",
        "remain",
        "exists",
        "exist",
        "found",
        "needed",
        "required",
        "valid",
        "supported",
        "covered",
        "authorized",
        "approved",
        "accepted",
        "allowed",
        "eligible",
        "adopt",
        "adopted",
        "adopting",
        "adoption",
        "pick",
        "picked",
        "picking",
        "select",
        "selected",
        "selecting",
        "resolve",
        "resolved",
        "resolving",
        "match",
        "matched",
        "matching",
        "propose",
        "proposed",
        "fit",
        "fits",
        "equivalence",
        "equivalent",
        "identity",
        "term",
        "terms",
        "vocabulary",
        "vocabularies",
        "concept",
        "concepts",
        "ambiguity",
        "ambiguous",
        "candidate",
        "candidates",
        "ontology",
        "rule",
        "rules",
        "borrow",
        "borrowed",
        "borrower",
        "borrowing",
        "coin",
        "coined",
        "coiner",
        "coining",
        "adequate",
        "adequacy",
        "insufficient",
        "insufficiency",
        "drift",
        "drifted",
        "drifting",
        "semantic",
        "semantics",
        "fork",
        "forked",
        "forking",
        "overlap",
        "overlaps",
        "conflict",
        "conflicts",
        "rename",
        "renamed",
        "redefine",
        "redefined",
        "redefinition",
        "specialist",
        "general",
        "broader",
        "narrower",
        "version",
        "versioned",
        "reuse",
        "reused",
        "feature",
        "property",
        "relation",
        "constraint",
        "local",
        "mismatch",
        "guardrail",
        "guardrails",
        "enforce",
        "enforces",
        "enforced",
        "enforcing",
        "enforcement",
        "typed",
        "untyped",
        "instance",
        "instances",
        "rung",
        "rungs",
        "ladder",
        "synonym",
        "synonyms",
        "check",
        "checks",
        "checked",
        "validate",
        "validated",
        "validation",
        "constraint",
        "constraints",
        "satisfied",
        "satisfies",
        "demote",
        "demoted",
        "promote",
        "promoted",
        "provenance",
        "classified",
        "unique",
        "immutable",
        "ordered",
        "declared",
        "runtime",
        "kg",
        "conform",
    }
)


@dataclass(frozen=True)
class PolarityResult:
    polarity: str  # "affirmed" | "negated" | "ambiguous" | "degenerate"
    shape: str  # non-leaking structural reason tag
    encoded_detected: bool = False


def normalize_surface(text: str) -> str:
    s = text.translate(_QUOTE_TRANS).lower()
    return re.sub(r"\s+", " ", s).strip()


def is_degenerate_text(text: str) -> bool:
    norm = normalize_surface(text)
    words = [w.strip("'") for w in _WORD_RE.findall(norm) if w.strip("'")]
    if not words:
        return True
    if all(w in _DEGENERATE_TOKENS or bool(_REPEATED_CHAR_RE.match(w)) for w in words):
        return True
    if len(words) >= 3 and len(set(words)) == 1:
        return True
    if len(words) >= 4:
        counts: dict[str, int] = {}
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        if max(counts.values()) / len(words) >= 0.5:
            return True
    if len(words) >= 6 and (len(set(words)) / len(words)) < 0.45:
        return True
    return False


def _is_clean_printable_text(s: str) -> bool:
    if not s or len(s) > _MAX_DECODE_LEN:
        return False
    return all(32 <= ord(ch) < 127 or ch in "\t\n\r" for ch in s)


def _looks_like_base64(token: str) -> bool:
    if len(token) < 4:
        return False
    if "=" in token and not token.endswith("="):
        return False
    stripped = token.rstrip("=")
    if len(stripped) < 2:
        return False
    has_upper = any("A" <= ch <= "Z" for ch in stripped)
    has_lower = any("a" <= ch <= "z" for ch in stripped)
    has_digit = any("0" <= ch <= "9" for ch in stripped)
    has_sym = any(ch in "+/" for ch in stripped)
    if "=" in token and len(token) >= 4 and len(token) % 4 == 0 and (has_upper or has_lower or has_digit):
        return True
    if len(stripped) < 8:
        return False
    if _PLAIN_LOWER_SLUG_RE.match(stripped) or _GENERIC_ID_TOKEN_RE.match(stripped.lower()):
        return False
    if has_sym and (has_upper or has_lower or has_digit):
        return True
    if len(stripped) >= 12 and has_upper and has_lower and has_digit:
        return True
    if len(stripped) >= 12 and (has_upper and has_lower) and ("_" not in stripped and "-" not in stripped):
        return True
    return False


def _collapse_letter_spaced(text: str) -> str | None:
    """Collapse runs of >=3 single ASCII letters separated by whitespace or a delimiter.

    Preserves word breaks marked by >=2 spaces or switching delimiters:
    - ``'Q u a n t u m  B a n a n a'`` -> ``'Quantum Banana'``
    - ``'Q.u.a.n.t.u.m.B.a.n.a.n.a'`` -> ``'QuantumBanana'``
    - ``'n o t  v e r i f i e d'`` -> ``'not verified'``
    """
    changed = False

    def _repl(m: re.Match[str]) -> str:
        nonlocal changed
        raw = m.group(1)
        # Skip short lowercase abbreviations like 'a-b-c' only if all tokens are identical;
        # otherwise always collapse single-letter obfuscation runs.
        parts = re.split(r"([ \t._\-/]+)", raw)
        # parts alternates [letter, sep, letter, sep, ...]
        out: list[str] = [parts[0]]
        for idx in range(1, len(parts), 2):
            sep = parts[idx]
            nxt = parts[idx + 1]
            # Multiple spaces/tabs or mixed whitespace+delim denote a word boundary.
            if len(sep) >= 2 and (" " in sep or "\t" in sep):
                out.append(" ")
            elif sep in ("/",):
                out.append(" ")
            out.append(nxt)
        collapsed = "".join(out)
        if collapsed != raw:
            changed = True
        return collapsed

    res = _LETTER_SPACED_RE.sub(_repl, text)
    return res if changed and res != text else None


def _try_decode_base85_or_a85(text: str) -> list[str]:
    """Decode ASCII85/Base85 strings strictly to printable ASCII when non-ID punctuation appears."""
    s = text.strip()
    if len(s) < 5 or len(s) > _MAX_DECODE_LEN or " " in s or "\t" in s or "\n" in s:
        return []
    if re.match(r"^(?:https?|urn|ftp):", s, re.IGNORECASE):
        return []
    if not any(ch in "!#$%&()*+;<=>?@^_`{|}~" for ch in s):
        return []
    out: list[str] = []
    # Strip optional <~ ~> adobe ascii85 framing
    cands = [s]
    if s.startswith("<~") and s.endswith("~>") and len(s) > 4:
        cands.append(s[2:-2])
    for cand in cands:
        for fn in (base64.b85decode, base64.a85decode):
            try:
                raw_b = fn(cand.encode("ascii"))
                dec = raw_b.decode("utf-8", errors="strict")
                if len(dec) >= 3 and _is_clean_printable_text(dec) and dec != s:
                    # Require predominantly alphanumeric/space printable output to avoid false hits.
                    good = sum(1 for ch in dec if ch.isalnum() or ch in " _-.,:/'")
                    if good / len(dec) >= 0.8:
                        out.append(dec)
            except Exception:
                continue
    return out


def decode_declared_transfer_encoding(val: str, encoding: str) -> tuple[str | None, str | None]:
    """Strictly decode a value under an explicitly declared transfer encoding.

    Returns ``(decoded_text, error_reason)``. Never executes input data.
    """
    if type(val) is not str or type(encoding) is not str:
        return None, "invalid_transfer_encoding_type"
    enc = encoding.strip().lower().replace("-", "_")
    s = val.strip()
    if not s:
        return None, "empty_transfer_encoded_value"
    try:
        if enc in ("base64", "b64"):
            raw = base64.b64decode(s.encode("ascii"), validate=True)
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("urlsafe_base64", "base64url", "b64url"):
            padded = s + ("=" * ((4 - len(s) % 4) % 4))
            raw = base64.urlsafe_b64decode(padded.encode("ascii"))
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("base32", "b32"):
            padded = s + ("=" * ((8 - len(s) % 8) % 8))
            raw = base64.b32decode(padded.encode("ascii"), casefold=False)
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("hex", "base16"):
            raw = bytes.fromhex(s)
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("percent", "url", "urlencode"):
            dec = unquote(s)
        elif enc in ("base85", "b85"):
            raw = base64.b85decode(s.encode("ascii"))
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("ascii85", "a85"):
            inner = s[2:-2] if s.startswith("<~") and s.endswith("~>") else s
            raw = base64.a85decode(inner.encode("ascii"))
            dec = raw.decode("utf-8", errors="strict")
        elif enc in ("quoted_printable", "qp"):
            raw = quopri.decodestring(s.encode("latin-1", errors="strict"))
            dec = raw.decode("utf-8", errors="strict")
        else:
            return None, "unsupported_transfer_encoding"
    except Exception:
        return None, "invalid_transfer_encoded_payload"
    if not dec:
        return None, "empty_decoded_transfer_payload"
    if "\x00" in dec:
        return None, "nul_bytes_in_decoded_transfer_payload"
    if not _is_clean_printable_text(dec):
        return None, "non_printable_decoded_transfer_payload"
    return dec, None


def _decode_single_round(base: str) -> tuple[list[str], bool, bool]:
    """Run one canonicalization/decoding pass over ``base``."""
    decoded_parts: list[str] = []
    encoded_detected = False
    unknown_encoding = False

    if any(ord(ch) > 127 for ch in base):
        encoded_detected = True
        unknown_encoding = True

    if _PCT_ENCODE_RE.search(base):
        encoded_detected = True
        try:
            d = unquote(base)
            if d != base and _is_clean_printable_text(d):
                decoded_parts.append(d)
            else:
                unknown_encoding = True
        except Exception:
            unknown_encoding = True

    # URL query '+' word separation (exclude compound lowercase_id+id expressions)
    if (
        "+" in base
        and " " not in base
        and not _COMPOUND_KEY_EXPR_RE.match(base)
        and not re.match(r"^[A-Za-z0-9+/=]{12,}$", base)
        and re.match(r"^[A-Za-z0-9._\-+]+$", base)
    ):
        parts = [p for p in base.split("+") if p]
        if len(parts) >= 2 and all(any(ch.isalpha() for ch in p) for p in parts):
            # Ignore pure ISO timestamps or numeric offsets (handled by regex above) and compound slugs
            if not all("_" in p for p in parts):
                encoded_detected = True
                decoded_parts.append(" ".join(parts))

    if _HEX_ESCAPE_RE.search(base):
        encoded_detected = True

        def _hex_sub(m: re.Match[str]) -> str:
            raw = m.group(0).replace("\\x", "")
            return bytes.fromhex(raw).decode("utf-8", errors="strict")

        try:
            d = _HEX_ESCAPE_RE.sub(_hex_sub, base)
            if _is_clean_printable_text(d):
                decoded_parts.append(d)
            else:
                unknown_encoding = True
        except Exception:
            unknown_encoding = True

    if _UNI_ESCAPE_RE.search(base):
        encoded_detected = True

        def _uni_sub(m: re.Match[str]) -> str:
            return m.group(0).encode("ascii").decode("unicode_escape")

        try:
            d = _UNI_ESCAPE_RE.sub(_uni_sub, base)
            if _is_clean_printable_text(d):
                decoded_parts.append(d)
            else:
                unknown_encoding = True
        except Exception:
            unknown_encoding = True

    if _HTML_ENTITY_RE.search(base):
        encoded_detected = True
        d = html.unescape(base)
        if d != base and _is_clean_printable_text(d):
            decoded_parts.append(d)
        elif d == base:
            unknown_encoding = True

    for m in _BASE64_CANDIDATE_RE.finditer(base):
        blob = m.group(0)
        if not _looks_like_base64(blob):
            continue
        padded = blob + ("=" * ((4 - len(blob) % 4) % 4))
        ok = False
        has_upper = any("A" <= ch <= "Z" for ch in blob)
        has_lower = any("a" <= ch <= "z" for ch in blob)
        has_digit = any("0" <= ch <= "9" for ch in blob)
        looks_like_path = ("/" in blob and "=" not in blob and "+" not in blob)
        looks_like_hyphen_id = bool(re.match(r"^[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+$", blob)) and ("=" not in blob)
        explicit_b64 = (
            ("=" in blob and len(blob) % 4 == 0)
            or ("+" in blob and (has_upper or has_digit) and (has_lower or has_digit))
            or (
                len(blob) >= 16
                and has_upper
                and has_lower
                and has_digit
                and not looks_like_path
                and not looks_like_hyphen_id
            )
        )
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw_b = decoder(padded.encode("ascii"))
                dec_s = raw_b.decode("utf-8", errors="strict")
                if len(dec_s) >= 2 and _is_clean_printable_text(dec_s) and dec_s != blob:
                    good = sum(1 for ch in dec_s if ch.isalnum() or ch in " _-.,:/'")
                    if explicit_b64 or (not looks_like_path and good / len(dec_s) >= 0.85) or (looks_like_path and " " in dec_s and good / len(dec_s) >= 0.9):
                        encoded_detected = True
                        decoded_parts.append(dec_s)
                        ok = True
                        break
            except Exception:
                continue
        if not ok and explicit_b64:
            encoded_detected = True
            unknown_encoding = True

    for m in _BASE32_CANDIDATE_RE.finditer(base):
        blob = m.group(0)
        if blob.isupper() or "=" in blob:
            padded = blob + ("=" * ((8 - len(blob) % 8) % 8))
            try:
                raw_b = base64.b32decode(padded.encode("ascii"), casefold=False)
                dec_s = raw_b.decode("utf-8", errors="strict")
                if len(dec_s) >= 3 and _is_clean_printable_text(dec_s) and dec_s != blob:
                    good = sum(1 for ch in dec_s if ch.isalnum() or ch in " _-.,:/'")
                    if "=" in blob or (good / len(dec_s) >= 0.85):
                        encoded_detected = True
                        decoded_parts.append(dec_s)
            except Exception:
                if "=" in blob:
                    encoded_detected = True
                    unknown_encoding = True

    for m in _HEX_BLOB_RE.finditer(base):
        blob = m.group(0)
        if _SHA256_EXACT_RE.match(blob) or len(blob) % 2 != 0:
            continue
        if not (any("0" <= c <= "9" for c in blob) and any(c in "abcdefABCDEF" for c in blob)):
            continue
        encoded_detected = True
        try:
            dec_s = bytes.fromhex(blob).decode("utf-8", errors="strict")
            if dec_s and _is_clean_printable_text(dec_s):
                decoded_parts.append(dec_s)
            else:
                unknown_encoding = True
        except Exception:
            unknown_encoding = True

    for m in _HEX_SEP_RE.finditer(base):
        raw_seq = m.group(0)
        # Skip ISO-like dates or plain timestamps/UUID segments that aren't hex-byte sequences
        hex_pairs = re.findall(r"(?:0x)?([0-9a-fA-F]{2})", raw_seq)
        if len(hex_pairs) >= 4:
            joined = "".join(hex_pairs)
            if any(c in "abcdefABCDEF" for c in joined) or "0x" in raw_seq.lower():
                try:
                    dec_s = bytes.fromhex(joined).decode("utf-8", errors="strict")
                    if len(dec_s) >= 3 and _is_clean_printable_text(dec_s):
                        encoded_detected = True
                        decoded_parts.append(dec_s)
                except Exception:
                    if "0x" in raw_seq.lower():
                        encoded_detected = True
                        unknown_encoding = True

    for dec_85 in _try_decode_base85_or_a85(base):
        encoded_detected = True
        decoded_parts.append(dec_85)

    # Quoted-printable (=XX printable ASCII bytes or soft line break =\r?\n)
    qp_hits = _QP_BYTE_RE.findall(base)
    has_softbreak = bool(_QP_SOFTBREAK_RE.search(base))
    printable_qp_hits = [h for h in qp_hits if 0x20 <= int(h[1:], 16) <= 0x7E]
    if has_softbreak or (printable_qp_hits and (len(printable_qp_hits) >= 2 or printable_qp_hits[0] == qp_hits[0])):
        try:
            raw_qp = quopri.decodestring(base.encode("latin-1", errors="strict"))
            dec_qp = raw_qp.decode("utf-8", errors="strict")
            if dec_qp != base and _is_clean_printable_text(dec_qp):
                encoded_detected = True
                decoded_parts.append(dec_qp)
        except Exception:
            if has_softbreak or len(printable_qp_hits) >= 2:
                encoded_detected = True
                unknown_encoding = True

    collapsed = _collapse_letter_spaced(base)
    if collapsed is not None:
        encoded_detected = True
        decoded_parts.append(collapsed)

    return decoded_parts, encoded_detected, unknown_encoding


def decode_obfuscated_variants(text: str) -> tuple[list[str], bool, bool]:
    """Iteratively canonicalize/decode obfuscated and encoded text forms.

    Handles percent-encoding (single/full/double), URL ``+``, ``\\xNN``,
    ``\\uNNNN``, HTML entities, base64 / urlsafe-base64 (padded/unpadded),
    base32, base85/ascii85, hex / separated hex, and letter-spaced /
    single-char-delimited runs up to ``_MAX_DECODE_ROUNDS``.

    Returns ``(decoded_texts, encoded_detected, unknown_encoding)``.
    Any encoded/obfuscated chunk that cannot decode to clean printable ASCII
    sets ``unknown_encoding=True`` so callers fail closed to ``unknown``.
    """
    if len(text) > _MAX_DECODE_LEN:
        return [], True, True

    encoded_detected = False
    unknown_encoding = False
    seen: set[str] = set()
    decoded_parts: list[str] = []
    frontier: list[tuple[str, int]] = []

    # Detect zero-width / invisible format chars BEFORE _QUOTE_TRANS strips them.
    has_zw = bool(_ZERO_WIDTH_RE.search(text)) or any(
        unicodedata.category(ch) == "Cf" for ch in text
    )
    if has_zw:
        encoded_detected = True
        unknown_encoding = True

    # Detect fullwidth / NFKC compatibility substitutions (excluding typographic quotes/dashes).
    non_smart = "".join(ch for ch in text if ch not in _SMART_PUNCT_CHARS)
    nfkc_non_smart = unicodedata.normalize("NFKC", non_smart)
    if nfkc_non_smart != non_smart:
        encoded_detected = True
        unknown_encoding = True

    base = text.translate(_QUOTE_TRANS)
    seen.add(base)
    frontier.append((base, 0))
    if has_zw or nfkc_non_smart != non_smart:
        cleaned = unicodedata.normalize(
            "NFKC",
            "".join(ch for ch in text if unicodedata.category(ch) != "Cf" and ch != "\u00ad"),
        ).translate(_QUOTE_TRANS)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            decoded_parts.append(cleaned)
            frontier.append((cleaned, 1))

    while frontier and len(decoded_parts) < _MAX_DECODE_VARIANTS:
        cur, depth = frontier.pop(0)
        if depth >= _MAX_DECODE_ROUNDS:
            continue
        parts, enc, unk = _decode_single_round(cur)
        if enc:
            encoded_detected = True
        if unk:
            unknown_encoding = True
        for p in parts:
            if p not in seen and len(decoded_parts) < _MAX_DECODE_VARIANTS:
                seen.add(p)
                decoded_parts.append(p)
                frontier.append((p, depth + 1))

    return decoded_parts, encoded_detected, unknown_encoding


def _token_allowed(tok: str, allowed: frozenset[str]) -> bool:
    if tok in allowed:
        return True
    if tok.isdigit():
        return True
    if _GENERIC_ID_TOKEN_RE.match(tok):
        return True
    return False


def _analyze_plain_text(
    norm: str,
    *,
    role: str,
    extra_tokens: frozenset[str],
    strict_affirmed: bool = False,
    allow_question_mark: bool = False,
) -> PolarityResult:
    if is_degenerate_text(norm):
        return PolarityResult("degenerate", "degenerate_text")
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(norm) if c.strip()]
    if not clauses:
        return PolarityResult("degenerate", "empty_clauses")

    allowed = _ROLE_VOCAB.get(role, _ROLE_VOCAB["generic"]) | extra_tokens
    if strict_affirmed:
        allowed = allowed - _STRICT_DISALLOWED_WORDS
    allowed_neg = allowed | _NEG_CLAUSE_EXTRA_VOCAB

    pols: set[str] = set()
    shapes: list[str] = []
    for cl in clauses:
        if allow_question_mark:
            if re.search(r"[~±]|\?{2,}", cl):
                return PolarityResult("ambiguous", "hedge_punctuation")
            # Only a single trailing '?' is permitted on a question clause.
            q_positions = [idx for idx, ch in enumerate(cl) if ch == "?"]
            if len(q_positions) > 1 or (q_positions and q_positions[0] != len(cl.rstrip()) - 1):
                return PolarityResult("ambiguous", "hedge_punctuation")
        elif _HEDGE_PUNCT_RE.search(cl):
            return PolarityResult("ambiguous", "hedge_punctuation")
        tokens = [t.strip("'-") for t in _WORD_RE.findall(cl) if t.strip("'-")]
        if not tokens:
            return PolarityResult("ambiguous", "empty_clause_tokens")
        neg_hits = list(_PLAIN_NEG_RE.finditer(cl))
        if len(neg_hits) >= 2:
            pols.add("ambiguous")
            shapes.append("double_negation")
        elif len(neg_hits) == 1:
            # Plain single negation: reject if hedged/unrecognized words sit alongside it.
            if all(_token_allowed(t, allowed_neg) for t in tokens):
                pols.add("negated")
                shapes.append("plain_negation")
            else:
                pols.add("ambiguous")
                shapes.append("negation_with_unrecognized_modifier")
        else:
            if strict_affirmed:
                if len(clauses) >= 2 and len(tokens) == 1:
                    pols.add("ambiguous")
                    shapes.append("standalone_status_tag_clause")
                    continue
                mod_tag = has_hedge_or_privative_modifier(
                    cl, allow_words=extra_tokens, allow_question_mark=allow_question_mark
                )
                if mod_tag is not None:
                    pols.add("ambiguous")
                    shapes.append(mod_tag)
                    continue
            # Closed-set affirmed check: EVERY token must be in the closed vocabulary.
            # Notice 'outside' without 'scope' (e.g. 'outside declared purpose') is allowed
            # only in the closed set, while any hedge/minimizer/modal/negation-synonym fails closed.
            if all(_token_allowed(t, allowed) for t in tokens):
                pols.add("affirmed")
                shapes.append("closed_set_affirmed")
            else:
                pols.add("ambiguous")
                shapes.append("unrecognized_polarity_shape")

    if "ambiguous" in pols:
        return PolarityResult("ambiguous", shapes[0] if len(set(shapes)) == 1 else "mixed_ambiguous_polarity")
    if "negated" in pols and "affirmed" in pols:
        return PolarityResult("ambiguous", "mixed_affirmed_and_negated")
    if "negated" in pols:
        return PolarityResult("negated", "plain_negation")
    return PolarityResult("affirmed", "closed_set_affirmed")


def analyze_closed_polarity(
    text: str,
    *,
    role: str = "generic",
    extra_allowed_terms: Sequence[str] = (),
    strict_affirmed: bool = False,
    allow_question_mark: bool = False,
) -> PolarityResult:
    """Evaluate text polarity under the closed-set affirmed rule."""
    if type(text) is not str:
        return PolarityResult("ambiguous", "non_string_polarity_input")
    extra_tokens = frozenset(
        tok
        for term in extra_allowed_terms
        if type(term) is str
        for tok in _WORD_RE.findall(normalize_surface(term))
        if tok and (not strict_affirmed or tok not in _STRICT_DISALLOWED_WORDS)
    )
    decoded_parts, enc_detected, unk_enc = decode_obfuscated_variants(text)
    if unk_enc:
        return PolarityResult("ambiguous", "encoded_or_obfuscated_unknown", encoded_detected=True)

    base_res = _analyze_plain_text(
        normalize_surface(text),
        role=role,
        extra_tokens=extra_tokens,
        strict_affirmed=strict_affirmed,
        allow_question_mark=allow_question_mark,
    )
    if enc_detected and decoded_parts:
        for dp in decoded_parts:
            dp_res = _analyze_plain_text(
                normalize_surface(dp),
                role=role,
                extra_tokens=extra_tokens,
                strict_affirmed=strict_affirmed,
                allow_question_mark=allow_question_mark,
            )
            if dp_res.polarity == "negated":
                return PolarityResult("negated", "encoded_negation", encoded_detected=True)
            if dp_res.polarity != "affirmed":
                return PolarityResult("ambiguous", f"encoded_{dp_res.shape}", encoded_detected=True)
        return PolarityResult(base_res.polarity, base_res.shape, encoded_detected=True)
    return base_res


def analyze_text_polarity(
    text: str,
    *,
    role: str = "generic",
    extra_allowed_terms: Sequence[str] = (),
) -> str:
    """Backward-compatible wrapper returning 'affirmed'|'negated'|'ambiguous'|'degenerate'."""
    return analyze_closed_polarity(text, role=role, extra_allowed_terms=extra_allowed_terms).polarity
