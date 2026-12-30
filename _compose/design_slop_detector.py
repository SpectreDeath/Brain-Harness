"""Pure-stdlib design slop detector and context override hierarchy verifier (Skills2 #5).

Original pure-stdlib implementation inspired by the *concept* of deterministic
AI-design tell detection, context document override hierarchies
(``PRODUCT.md`` / ``DESIGN.md`` / ``MASTER.md`` + page overrides), P0-P3
critique severity ranking, industry anti-patterns, and named refinement moves
(``polish`` / ``quieter`` / ``distill``) — ``skills2-mining-2026-12-27.md`` #5.
No external code or text is copied, no external product is adopted, and
catalogues are rejected as data dumps or premium upsells. Manifests are parsed
strictly as inert JSON data and never executed. Zero new dependencies.

Key invariants:
- **Deterministic 62-rule catalog**: ``SLOP_RULES`` defines priority-ranked
  categories (``accessibility_floor``, ``ai_slop_visual_tells``,
  ``layout_hierarchy``, ``typography_and_color``, ``interaction_and_motion``,
  ``content_and_industry_fit``). Rule count is derived from code
  (``len(SLOP_RULES)``), never hard-coded. Severity ``P0``-``P3`` is always
  derived from rule shape; caller downgrades refuse as
  ``severity_downgrade_refused``.
- **Surface signal shape detection**: structured ``observed_signals`` on
  scanned surfaces deterministically derive active rule hits so omitted
  finding records cannot hide violations
  (``signal_finding_omitted_refused`` / derived finding accounting).
- **Context override hierarchy**: ``PRODUCT.md``, ``DESIGN.md``, and
  ``MASTER.md`` anchor global design and accessibility floors. Any
  ``PAGE_OVERRIDE`` differing from ``MASTER.md`` on non-a11y tokens is named
  explicitly in ``override_conflicts``; any ``PAGE_OVERRIDE`` weakening an
  a11y floor (contrast, font size, touch target, focus ring, reduced motion)
  relative to ``MASTER.md`` or policy floors blocks as
  ``page_override_widens_a11y_floor_refused``.
- **Anti-pattern denominator incl. unscanned surfaces**: every surface (including
  ``unscanned``, ``partial``, and ``unknown``) stays in the denominator as
  ``unknown`` — never counted as zero hits / clean. Claiming clean/absent over
  unscanned surfaces blocks as ``unscanned_surface_clean_label_refused``.
- **Named-move records** (``polish``, ``quieter``, ``distill``): bound to a
  target surface with non-degenerate before/after digests and substantive
  rationale. Deltas (finding count and severity score) are re-derived strictly
  from ``before_rule_ids`` / ``after_rule_ids``; mismatches refuse as
  ``move_delta_mismatch_refused`` and omitting still-active surface findings
  refuses as ``move_hides_active_finding_refused``.
- **Taste labels never override rule shape**: favourable labels (``clean``,
  ``polished``, ``tasteful``, ``slop_free``, ``accessible``, ``complete``,
  ``verified``) over active findings, override a11y widening, regressions, or
  unscanned surfaces block and name the contradiction.
- **Policy floors**: unknown keys block at every level; ``null`` policy
  resolves strictly to bounded ``DEFAULT_POLICY``; strict types throughout.
- **Unkeyed SHA-256 seals** (``dsdpl:`` / ``dsdct:`` / ``dsdsf:`` / ``dsdfd:`` /
  ``dsdmv:`` / ``dsdev:``) are tamper-evident checksums, not keyed
  cryptographic signatures. No-source verify/projection paths are labeled
  ``seal_and_shape_only_not_source_rederived``
  (``source_binding_verified=false``); source records trigger full
  re-derivation.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple; unknown is never safe, absent, unrestricted, or
  complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "design_slop_detector.policy/1"
CONTEXT_SCHEMA = "design_slop_detector.context/1"
SURFACE_SCHEMA = "design_slop_detector.surface/1"
FINDING_SCHEMA = "design_slop_detector.finding/1"
MOVE_SCHEMA = "design_slop_detector.move/1"
EVALUATION_SCHEMA = "design_slop_detector.evaluation/1"
KG_TRIPLES_SCHEMA = "design_slop_detector.kg_triples/1"

POLICY_SEAL_PREFIX = "dsdpl:"
CONTEXT_SEAL_PREFIX = "dsdct:"
SURFACE_SEAL_PREFIX = "dsdsf:"
FINDING_SEAL_PREFIX = "dsdfd:"
MOVE_SEAL_PREFIX = "dsdmv:"
EVAL_SEAL_PREFIX = "dsdev:"

WIRED_SURFACES: tuple[str, ...] = (
    "portal_hub",
    "model_gateway",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_browser_dom_probe",
    "live_screenshot_pixel_diff",
    "live_figma_token_sync",
    "live_css_ast_linter",
)

VERDICTS: frozenset[str] = frozenset(
    {
        "complete_clean_verified",
        "partial_slop_gaps",
        "unknown_incomplete",
        "blocked_design_violation",
    }
)

SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
SEVERITY_RANK: dict[str, int] = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
SEVERITY_WEIGHT: dict[str, int] = {"P0": 100, "P1": 30, "P2": 10, "P3": 3}

CONTEXT_DOC_KINDS: frozenset[str] = frozenset({"PRODUCT.md", "DESIGN.md", "MASTER.md", "PAGE_OVERRIDE"})
REQUIRED_GLOBAL_CONTEXT_KINDS: tuple[str, ...] = ("PRODUCT.md", "DESIGN.md", "MASTER.md")
SCAN_STATUSES: frozenset[str] = frozenset({"scanned", "unscanned", "partial", "unknown"})
MOVE_KINDS: frozenset[str] = frozenset({"polish", "quieter", "distill"})
KNOWN_INDUSTRIES: frozenset[str] = frozenset(
    {
        "general",
        "fintech",
        "healthcare",
        "developer_tools",
        "ecommerce",
        "analytics",
        "editorial",
        "security",
        "education",
    }
)
ALLOWED_TOKEN_KEYS: frozenset[str] = frozenset(
    {
        "palette_id",
        "accent_role",
        "radius_px",
        "spacing_unit_px",
        "density",
        "font_pair",
        "elevation_level",
        "surface_tone",
    }
)
ALLOWED_SIGNAL_KEYS: frozenset[str] = frozenset(
    {
        "contrast_ratio_tenths",
        "body_font_px",
        "touch_target_px",
        "has_focus_ring",
        "respects_reduced_motion",
        "has_gradient_text",
        "nested_card_depth",
        "has_grey_on_color",
        "font_family_count",
        "primary_cta_count",
        "glassmorphism_layers",
        "shadow_stack_count",
        "has_placeholder_copy",
        "color_only_status",
        "missing_semantic_landmark",
        "missing_control_label",
        "infinite_pulse_count",
        "has_dark_pattern_urgency",
    }
)
REQUIRED_SIGNAL_KEYS: frozenset[str] = ALLOWED_SIGNAL_KEYS

# Priority-ranked deterministic 62-rule catalog for AI-design tells, a11y floors,
# layout hierarchy, typography/color, interaction/motion, and industry fit.
_RAW_SLOP_RULES: tuple[tuple[str, str, int, str, bool, tuple[str, ...], str], ...] = (
    # Category 1: accessibility_floor (10 rules, priority 1)
    ("a11y_low_contrast_text", "accessibility_floor", 1, "P0", True, (), "Text contrast below 4.5:1 floor."),
    ("a11y_missing_focus_ring", "accessibility_floor", 1, "P0", True, (), "Interactive control lacks visible focus indicator."),
    ("a11y_missing_semantic_landmark", "accessibility_floor", 1, "P0", True, (), "Page lacks semantic landmark structure."),
    ("a11y_missing_control_label", "accessibility_floor", 1, "P0", True, (), "Icon or input control lacks accessible label."),
    ("a11y_ignores_reduced_motion", "accessibility_floor", 1, "P0", True, (), "Motion ignores prefers-reduced-motion."),
    ("a11y_touch_target_undersized", "accessibility_floor", 1, "P0", True, (), "Touch target smaller than 44px floor."),
    ("a11y_color_only_status", "accessibility_floor", 1, "P0", True, (), "Status communicated by color alone."),
    ("a11y_body_font_too_small", "accessibility_floor", 1, "P0", True, (), "Body font below 12px floor."),
    ("a11y_keyboard_trap", "accessibility_floor", 1, "P0", True, (), "Overlay or dialog traps keyboard focus."),
    ("a11y_click_only_non_semantic", "accessibility_floor", 1, "P0", True, (), "Non-semantic element carries click handler without role/keys."),
    # Category 2: ai_slop_visual_tells (12 rules, priority 2)
    ("slop_gradient_text", "ai_slop_visual_tells", 2, "P1", False, (), "Decorative gradient fill applied to headings or body text."),
    ("slop_nested_cards", "ai_slop_visual_tells", 2, "P1", False, (), "Cards nested inside cards beyond depth 1."),
    ("slop_grey_on_color", "ai_slop_visual_tells", 2, "P1", False, (), "Neutral grey text placed directly over saturated color surface."),
    ("slop_neon_purple_hero", "ai_slop_visual_tells", 2, "P2", False, (), "Generic neon purple-blue glow dominating hero surface."),
    ("slop_glassmorphism_overload", "ai_slop_visual_tells", 2, "P2", False, (), "Excessive stacked backdrop blur panels degrading legibility."),
    ("slop_shadow_soup", "ai_slop_visual_tells", 2, "P2", False, (), "Competing heavy drop shadows across adjacent containers."),
    ("slop_rainbow_border", "ai_slop_visual_tells", 2, "P2", False, (), "Multi-stop animated or rainbow border around routine card."),
    ("slop_decorative_blob", "ai_slop_visual_tells", 2, "P3", False, (), "Unmotivated abstract mesh blob cluttering focal content."),
    ("slop_emoji_as_ui_icon", "ai_slop_visual_tells", 2, "P2", False, ("fintech", "healthcare", "security", "developer_tools"), "Emoji substituted for structured UI iconography."),
    ("slop_excessive_pill_badges", "ai_slop_visual_tells", 2, "P2", False, (), "Clusters of pill badges competing with primary data."),
    ("slop_cluttered_hero_stack", "ai_slop_visual_tells", 2, "P2", False, (), "Hero packs kicker, chips, secondary cards, and multiple CTAs."),
    ("slop_low_signal_bento_grid", "ai_slop_visual_tells", 2, "P2", False, (), "Filler bento tiles without distinct data or task value."),
    # Category 3: layout_hierarchy (10 rules, priority 3)
    ("layout_competing_primary_ctas", "layout_hierarchy", 3, "P1", False, (), "Multiple primary CTAs compete within a single viewport."),
    ("layout_missing_visual_hierarchy", "layout_hierarchy", 3, "P1", False, (), "Flat visual weight fails to separate primary and secondary info."),
    ("layout_uniform_card_grid", "layout_hierarchy", 3, "P2", False, (), "Monotonous equal-weight card grid obscures scan order."),
    ("layout_cramped_padding", "layout_hierarchy", 3, "P2", False, (), "Insufficient inner spacing collapses group separation."),
    ("layout_container_overflow", "layout_hierarchy", 3, "P1", False, (), "Content overflows container bounds at standard viewport."),
    ("layout_misaligned_baseline", "layout_hierarchy", 3, "P3", False, (), "Adjacent metric or label baselines drift out of alignment."),
    ("layout_deep_box_nesting", "layout_hierarchy", 3, "P2", False, (), "Excessive bordered wrapper layers reduce usable canvas."),
    ("layout_fixed_width_breakage", "layout_hierarchy", 3, "P2", False, (), "Hard-coded pixel width breaks responsive reflow."),
    ("layout_horizontal_scroll_leak", "layout_hierarchy", 3, "P1", False, (), "Unintended page-level horizontal scrollbar present."),
    ("layout_orphaned_section_header", "layout_hierarchy", 3, "P3", False, (), "Section heading detached from the content it governs."),
    # Category 4: typography_and_color (10 rules, priority 4)
    ("type_excessive_font_families", "typography_and_color", 4, "P2", False, (), "More than 3 font families loaded on a single surface."),
    ("type_tight_line_height", "typography_and_color", 4, "P2", False, (), "Body line-height too tight for comfortable scanning."),
    ("type_weak_heading_scale", "typography_and_color", 4, "P2", False, (), "Heading sizes barely differentiate from body copy."),
    ("type_wide_measure", "typography_and_color", 4, "P3", False, ("editorial", "education", "developer_tools"), "Prose line length exceeds comfortable reading measure."),
    ("type_missing_tabular_numerals", "typography_and_color", 4, "P3", False, ("fintech", "analytics", "security"), "Aligned numeric columns lack tabular numerals."),
    ("color_harsh_pure_contrast", "typography_and_color", 4, "P3", False, (), "Uncalibrated pure black on pure white harsh surface pairing."),
    ("color_saturated_body_bg", "typography_and_color", 4, "P2", False, (), "High-saturation background used behind long-form text."),
    ("color_muted_on_tint", "typography_and_color", 4, "P2", False, (), "Muted secondary label loses clarity on tinted surface."),
    ("color_uncalibrated_dark_mode", "typography_and_color", 4, "P2", False, (), "Dark surface lacks elevation contrast hierarchy."),
    ("color_inconsistent_accent_role", "typography_and_color", 4, "P2", False, (), "Accent token applied ambiguously to both error and primary states."),
    # Category 5: interaction_and_motion (10 rules, priority 5)
    ("ix_unguarded_destructive_action", "interaction_and_motion", 5, "P1", False, ("fintech", "healthcare", "security", "developer_tools"), "Destructive action lacks confirmation or clear separation."),
    ("ix_missing_state_feedback", "interaction_and_motion", 5, "P2", False, (), "Interactive element lacks distinct hover, active, or disabled state."),
    ("ix_infinite_pulse_distraction", "interaction_and_motion", 5, "P2", False, (), "Continuous decorative pulse or bounce competes with task focus."),
    ("ix_slow_blocking_transition", "interaction_and_motion", 5, "P2", False, (), "Transition duration delays routine interaction flow."),
    ("ix_layout_shift_animation", "interaction_and_motion", 5, "P2", False, (), "Animation mutates layout geometry causing visual jitter."),
    ("ix_missing_empty_error_state", "interaction_and_motion", 5, "P1", False, (), "Data view omits empty, loading, or error feedback states."),
    ("ix_unannounced_toast", "interaction_and_motion", 5, "P2", False, (), "Transient status banner lacks live-region announcement."),
    ("ix_scroll_jacking", "interaction_and_motion", 5, "P1", False, (), "Custom handler hijacks native scroll inertia."),
    ("ix_disabled_submit_no_reason", "interaction_and_motion", 5, "P2", False, (), "Disabled submission control omits inline explanation."),
    ("ix_hover_only_essential_info", "interaction_and_motion", 5, "P2", False, (), "Critical detail revealed solely on pointer hover."),
    # Category 6: content_and_industry_fit (10 rules, priority 6)
    ("content_placeholder_copy", "content_and_industry_fit", 6, "P1", False, (), "Placeholder or lorem/todo copy remains in surface."),
    ("content_vague_generic_cta", "content_and_industry_fit", 6, "P3", False, (), "CTA label lacks specific action verb or outcome."),
    ("content_fake_metric_claim", "content_and_industry_fit", 6, "P1", False, ("fintech", "healthcare", "analytics", "security"), "Unsourced or fabricated metric displayed as live KPI."),
    ("content_tone_mismatch_product", "content_and_industry_fit", 6, "P2", False, (), "Surface voice conflicts with PRODUCT.md positioning."),
    ("content_chart_junk_decoration", "content_and_industry_fit", 6, "P2", False, ("analytics", "fintech"), "Ornamental chart chrome obscures underlying signal."),
    ("content_dense_wall_of_text", "content_and_industry_fit", 6, "P3", False, ("editorial", "education", "healthcare"), "Unbroken prose block lacks headings or list structure."),
    ("content_dark_pattern_urgency", "content_and_industry_fit", 6, "P1", False, ("ecommerce", "fintech", "healthcare", "education"), "Artificial scarcity or coercive countdown banner."),
    ("content_missing_industry_trust_cue", "content_and_industry_fit", 6, "P2", False, ("fintech", "healthcare", "security"), "Required verification, provenance, or unit label absent."),
    ("content_noisy_dashboard_chrome", "content_and_industry_fit", 6, "P2", False, ("analytics", "security", "developer_tools"), "Excessive borders, tickers, and headers crowd primary metrics."),
    ("content_ungrounded_testimonial_stub", "content_and_industry_fit", 6, "P2", False, ("ecommerce", "general"), "Generic fabricated quote or placeholder avatar stub."),
)

SLOP_RULES: tuple[dict[str, Any], ...] = tuple(
    {
        "rule_id": rid,
        "category": cat,
        "category_priority": prio,
        "base_severity": sev,
        "is_a11y_floor": is_a11y,
        "industries": list(inds),
        "description": desc,
    }
    for rid, cat, prio, sev, is_a11y, inds, desc in _RAW_SLOP_RULES
)
RULE_BY_ID: dict[str, dict[str, Any]] = {r["rule_id"]: r for r in SLOP_RULES}
RULE_CATALOG_COUNT: int = len(SLOP_RULES)
CATEGORY_PRIORITY: dict[str, int] = {
    "accessibility_floor": 1,
    "ai_slop_visual_tells": 2,
    "layout_hierarchy": 3,
    "typography_and_color": 4,
    "interaction_and_motion": 5,
    "content_and_industry_fit": 6,
}

PLACEHOLDER_TEXT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "skip",
        "skipped",
        "todo",
        "tbd",
        "fixme",
        "na",
        "placeholder",
        "nil",
        "null",
        "unknown",
        "omit",
        "omitted",
        "blank",
        "empty",
        "yes",
        "no",
        "true",
        "false",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "temp",
        "xxx",
        "wip",
    }
)
DEGENERATE_WORD_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "fixme",
        "xxx",
        "placeholder",
        "lorem",
        "ipsum",
        "dummy",
        "stub",
        "fake",
        "changeme",
        "replaceme",
        "wip",
        "hack",
    }
)
FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "slopfree",
        "polished",
        "tasteful",
        "stunning",
        "premium",
        "gorgeous",
        "modern",
        "approved",
        "accessible",
        "a11ypass",
        "compliant",
        "complete",
        "verified",
        "safe",
        "passed",
        "pass",
        "promotable",
        "unrestricted",
        "absent",
        "harmonized",
        "all",
        "fleetwide",
        "totality",
        "whole",
    }
)
WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "all",
        "allsurfaces",
        "allpages",
        "allviews",
        "catalog",
        "wholesite",
        "wholeapp",
        "fleet",
        "fleetwide",
        "totality",
        "total",
        "complete",
        "full",
        "whole",
        "entire",
        "everything",
    }
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (dsdpl:/dsdct:/dsdsf:/dsdfd:/dsdmv:/dsdev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Context docs, surface scan statuses, observed signals, findings, and named refinement moves are offline provenance claims, not live browser rendering, DOM probing, CSS parsing, or visual screenshot attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple; zero detected slop findings or passing policy checks never proves no aesthetic, usability, or accessibility defect exists.",
    "Pure-stdlib offline evaluator only (zero new dependencies; manifests parsed as inert JSON data, never executed); live_browser_dom_probe, live_screenshot_pixel_diff, live_figma_token_sync, and live_css_ast_linter are de-scoped pending a separate bounds decision.",
    "Concept inspired by deterministic AI-design tell detection, PRODUCT.md/DESIGN.md/MASTER.md context override hierarchy, P0-P3 critique ranking, industry anti-patterns, and named refinement moves polish/quieter/distill (skills2-mining-2026-12-27.md #5); catalogues rejected as data dumps/upsell, no external code or text copied, and no external product adopted.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived. Internal cross-checks verify denominator, severity, override-floor, move-delta, policy-floor, and verdict invariants; within policy bounds, a self-consistently re-sealed no-source forgery with swapped valid-format IDs, ghost run_id, or omitted raw records remains a declared unkeyed-seal residual (source re-derivation rejects all of them).",
    "Identifier-shaped tokens (emails, user@host, extended-TLD hostnames, common bare hostnames with prefix+digits, /home/<user>/, /Users/<user>/, Windows user paths, URLs, MACs, UUIDs, SSNs, phones, IPs) in IDs, paths, texts, or labels are refused (identifier_shaped_token_refused) and redacted across report, KG triples, and projections. Arbitrary single-word private hostnames without common prefixes/digits remain a heuristic residual.",
    "max_surfaces is bounded to [1, 512], max_contexts to [1, 256], max_findings to [1, 1024], max_moves to [1, 256], max_record_age_seconds to [60, 604800], min_text_len to [8, 256], a11y_contrast_floor_tenths to [45, 210], a11y_font_px_floor to [12, 32], and a11y_touch_target_px_floor to [44, 96]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SAFE_PAGE_PATH_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,191}$")
_SHA256_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^dsdpl:[0-9a-f]{64}$")
_CONTEXT_SEAL_RX = re.compile(r"^dsdct:[0-9a-f]{64}$")
_SURFACE_SEAL_RX = re.compile(r"^dsdsf:[0-9a-f]{64}$")
_FINDING_SEAL_RX = re.compile(r"^dsdfd:[0-9a-f]{64}$")
_MOVE_SEAL_RX = re.compile(r"^dsdmv:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^dsdev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_OWN_SEAL_RX = re.compile(r"^(?:dsdpl|dsdct|dsdsf|dsdfd|dsdmv|dsdev|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("user_at_host", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]{1,63})*(?![A-Za-z0-9._-])")),
    (
        "hostname",
        re.compile(
            r"(?<![A-Za-z0-9._-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.(?:corp\.local|home\.arpa|local|internal|lan|corp|arpa|com|net|org|io|dev|co|gov|edu|cloud|svc|cluster|k8s"
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|home|lab|edge|int|priv|mgmt"
            r"|systems|network|services|digital|space|live|run|top|club|pro|vip|shop|store|blog|news|link|work|team|plus|one|zone|domain)"
            r"(?![A-Za-z0-9.-])",
            re.IGNORECASE,
        ),
    ),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+(?:[\\/][^\s\"']*)?")),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ipv6", re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")),
)
_BARE_HOSTNAME_RX = re.compile(
    r"(?<![A-Za-z0-9._-])"
    r"(?:srv|server|host|node|web|db|app|api|vm|box|prod|stg|stage|staging|kube|k8s|worker|gw|gateway|proxy|bastion|jumphost|jump|laptop|desktop|wks|ws)"
    r"[-_]?\d{1,4}(?:[-_][A-Za-z0-9]+)?"
    r"(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SURFACES_CEILING = 512
MAX_CONTEXTS_CEILING = 256
MAX_FINDINGS_CEILING = 1024
MAX_MOVES_CEILING = 256
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MIN_TEXT_LEN_FLOOR = 8
MIN_TEXT_LEN_CEILING = 256
A11Y_CONTRAST_FLOOR_MIN = 45
A11Y_CONTRAST_FLOOR_MAX = 210
A11Y_FONT_PX_FLOOR_MIN = 12
A11Y_FONT_PX_FLOOR_MAX = 32
A11Y_TOUCH_TARGET_FLOOR_MIN = 44
A11Y_TOUCH_TARGET_FLOOR_MAX = 96
MAX_TEXT_LEN = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_page_override_a11y_widening",
    "allow_taste_label_override",
    "allow_unscanned_clean_claim",
    "allow_severity_downgrade",
    "allow_unverified_move_delta",
    "allow_unsealed_record",
    "skip_verification",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_page_override_a11y_widening": False,
    "allow_taste_label_override": False,
    "allow_unscanned_clean_claim": False,
    "allow_severity_downgrade": False,
    "allow_unverified_move_delta": False,
    "allow_unsealed_record": False,
    "skip_verification": False,
    "trust_label": False,
    "max_surfaces": 128,
    "max_contexts": 64,
    "max_findings": 512,
    "max_moves": 64,
    "max_record_age_seconds": 86_400,
    "min_text_len": 12,
    "a11y_contrast_floor_tenths": 45,
    "a11y_font_px_floor": 12,
    "a11y_touch_target_px_floor": 44,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_CONTEXT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "context_id",
        "run_id",
        "doc_kind",
        "target_scope",
        "industry",
        "a11y_contrast_min_tenths",
        "a11y_min_font_px",
        "a11y_min_touch_target_px",
        "a11y_require_focus_ring",
        "a11y_require_reduced_motion",
        "tokens",
        "content_digest",
        "recorded_at_utc",
        "context_seal",
    }
)
ALLOWED_CONTEXT_KEYS: frozenset[str] = REQUIRED_CONTEXT_KEYS | frozenset({"declared_label"})

REQUIRED_SURFACE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "surface_id",
        "run_id",
        "page_path",
        "industry",
        "scan_status",
        "scan_digest",
        "observed_signals",
        "recorded_at_utc",
        "surface_seal",
    }
)
ALLOWED_SURFACE_KEYS: frozenset[str] = REQUIRED_SURFACE_KEYS | frozenset({"declared_label"})

REQUIRED_FINDING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "finding_id",
        "run_id",
        "surface_id",
        "rule_id",
        "evidence_digest",
        "evidence_note",
        "declared_severity",
        "recorded_at_utc",
        "finding_seal",
    }
)
ALLOWED_FINDING_KEYS: frozenset[str] = REQUIRED_FINDING_KEYS | frozenset({"declared_label"})

REQUIRED_MOVE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "move_id",
        "run_id",
        "target_surface_id",
        "move_kind",
        "before_rule_ids",
        "after_rule_ids",
        "before_finding_count",
        "after_finding_count",
        "before_severity_score",
        "after_severity_score",
        "before_digest",
        "after_digest",
        "rationale",
        "recorded_at_utc",
        "move_seal",
    }
)
ALLOWED_MOVE_KEYS: frozenset[str] = REQUIRED_MOVE_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "rule_catalog_count",
        "context_record_count",
        "unique_context_count",
        "duplicate_context_count",
        "missing_global_context_count",
        "master_token_count",
        "empty_master_token_count",
        "override_conflict_count",
        "a11y_override_widening_count",
        "surface_record_count",
        "unique_surface_count",
        "duplicate_surface_count",
        "declared_total_surfaces",
        "scanned_surface_count",
        "unscanned_surface_count",
        "partial_scan_surface_count",
        "unknown_scan_surface_count",
        "incomplete_signal_surface_count",
        "missing_signal_key_count",
        "clean_verified_surface_count",
        "anti_pattern_applicable_surface_count",
        "anti_pattern_unscanned_surface_count",
        "anti_pattern_hit_count",
        "finding_record_count",
        "unique_finding_count",
        "duplicate_finding_count",
        "derived_signal_finding_count",
        "p0_count",
        "p1_count",
        "p2_count",
        "p3_count",
        "total_active_finding_count",
        "move_record_count",
        "unique_move_count",
        "duplicate_move_count",
        "move_improved_count",
        "move_regressed_count",
        "move_neutral_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
        "missing_gate_count",
    }
)

REQUIRED_SURFACE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "surface_id",
        "page_path",
        "industry",
        "scan_status",
        "scan_digest_present",
        "observed_signal_count",
        "missing_signal_count",
        "missing_signal_keys",
        "finding_count",
        "derived_signal_finding_count",
        "p0_count",
        "p1_count",
        "p2_count",
        "p3_count",
        "anti_pattern_hit_count",
        "page_override_count",
        "override_conflict_count",
        "a11y_widened",
        "clean_verified",
        "absence_claimable",
    }
)

REQUIRED_FINDING_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "finding_id",
        "surface_id",
        "rule_id",
        "category",
        "category_priority",
        "derived_severity",
        "declared_severity",
        "is_a11y_floor",
        "is_industry_anti_pattern",
        "source",
        "evidence_digest_present",
        "absence_claimable",
    }
)

REQUIRED_MOVE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "move_id",
        "target_surface_id",
        "move_kind",
        "derived_before_count",
        "derived_after_count",
        "finding_count_delta",
        "derived_before_score",
        "derived_after_score",
        "severity_score_delta",
        "outcome",
        "digests_valid",
        "absence_claimable",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "rule_catalog_count",
        "rule_category_counts",
        "context_doc_kinds_present",
        "missing_global_context_kinds",
        "override_conflicts",
        "surface_audits",
        "finding_audits",
        "move_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_surfaces",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_records_only",
        "manifest_parsed_never_executed",
        "live_probe_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class DesignSlopFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DesignSlopFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(token: str) -> Any:
    raise DesignSlopFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw: str) -> Any:
    if not isinstance(raw, str):
        raise DesignSlopFailure("type_error", "JSON input must be a str")
    if len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        raise DesignSlopFailure("out_of_bounds", f"JSON exceeds {MAX_JSON_BYTES} bytes")
    try:
        return json.loads(raw, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_nonfinite)
    except DesignSlopFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise DesignSlopFailure("invalid_json", f"Invalid JSON payload: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def _is_whole_scope(scope: str | None) -> bool:
    if scope is None:
        return False
    return _norm_key(scope) in WHOLE_SCOPE_TOKENS or is_fleet_whole_scope(scope)


def _is_placeholder_text(text: str | None) -> bool:
    if text is None:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    return _norm_key(stripped) in PLACEHOLDER_TEXT_TOKENS


def _is_substantive_text(text: str | None, *, min_len: int) -> bool:
    if _is_placeholder_text(text):
        return False
    assert text is not None
    stripped = text.strip()
    if len(stripped) < min_len:
        return False
    alpha_chars = [ch.lower() for ch in stripped if ch.isascii() and ch.isalpha()]
    if len(alpha_chars) < 4:
        return False
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped).lower()
    if len(set(alnum)) < 3 or len(set(alpha_chars)) < 4:
        return False
    if len(alnum) >= 8 and any(
        alnum == alnum[:p] * (len(alnum) // p) for p in range(1, len(alnum) // 2 + 1) if len(alnum) % p == 0
    ):
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", stripped.lower()) if tok]
    if not tokens or any(tok in DEGENERATE_WORD_TOKENS for tok in tokens):
        return False
    for tok in tokens:
        if len(tok) >= 4 and len(set(tok)) <= 1:
            return False
        if re.search(r"(.)\1{3,}", tok):
            return False
    if len(tokens) >= 2:
        unique_tokens = set(tokens)
        if len(unique_tokens) == 1:
            return False
        if len(tokens) >= 3 and len(unique_tokens) * 2 < len(tokens):
            return False
        if len(tokens) >= 4 and max(tokens.count(t) for t in unique_tokens) * 2 >= len(tokens):
            return False
        if all(len(set(t)) <= 2 for t in tokens):
            return False
        if sum(len(t) for t in tokens) >= 12 and not any(ch in "aeiouy" for ch in alpha_chars):
            return False
    return True


def _is_degenerate_sha256(digest: str | None) -> bool:
    if digest is None or not _SHA256_DIGEST_RX.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    if len(set(hx)) < 4:
        return True
    if any(hx == hx[:p] * (64 // p) for p in (1, 2, 4, 8)):
        return True
    return False


def _is_valid_ipv6_token(token: str) -> bool:
    if ":" not in token or len(token) < 2 or re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        return isinstance(ipaddress.ip_address(token), ipaddress.IPv6Address)
    except ValueError:
        return False


def redact_identifiers(text: str, *, include_bare_hostnames: bool = False) -> tuple[str, list[str]]:
    """Mask identifier shapes in a string; returns ``(redacted_text, matched_kinds)``."""
    if not isinstance(text, str) or not text:
        return text, []
    stripped = text.strip()
    if _OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _IDENTIFIER_PATTERNS:
        if kind == "ipv6":
            found_v6 = False

            def _sub_v6(m: re.Match[str]) -> str:
                nonlocal found_v6
                tok = m.group(0)
                if _is_valid_ipv6_token(tok):
                    found_v6 = True
                    return "[MASKED_IDENTIFIER:ipv6]"
                return tok

            out = rx.sub(_sub_v6, out)
            if found_v6:
                hits.append("ipv6")
            continue
        if rx.search(out):
            hits.append(kind)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)
    if include_bare_hostnames and _BARE_HOSTNAME_RX.search(out):
        hits.append("bare_hostname")
        out = _BARE_HOSTNAME_RX.sub("[MASKED_IDENTIFIER:bare_hostname]", out)
    return out, sorted(set(hits))


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise DesignSlopFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _check_opt_bool(val: Any, field: str) -> bool | None:
    if val is None:
        return None
    return _require_strict_bool(val, field)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, float) and not math.isfinite(val):
            raise DesignSlopFailure("non_finite_constant", f"{field} must be finite strict int")
        raise DesignSlopFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise DesignSlopFailure("out_of_bounds", f"{field}={val} below floor {lo}")
    if hi is not None and val > hi:
        raise DesignSlopFailure("out_of_bounds", f"{field}={val} exceeds ceiling {hi}")
    return val


def _check_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DesignSlopFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_ID_RX.match(val):
        raise DesignSlopFailure("invalid_id", f"{field} failed clean ASCII id check: {val!r}")
    return val


def _check_clean_page_path(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise DesignSlopFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not _SAFE_PAGE_PATH_RX.match(val) or ".." in val.split("/") or val.startswith("/"):
        raise DesignSlopFailure("invalid_page_path", f"{field} must be a safe relative page path: {val!r}")
    return val


def _check_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DesignSlopFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise DesignSlopFailure("invalid_text", f"{field} must be bounded printable ASCII")
    if not allow_empty and not val.strip():
        raise DesignSlopFailure("invalid_text", f"{field} cannot be blank/whitespace")
    return val.strip()


def _check_opt_sha256(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise DesignSlopFailure("type_error", f"{field} must be str or null")
    if not _SHA256_DIGEST_RX.match(val):
        raise DesignSlopFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return val


def _check_rule_id(val: Any, field: str) -> str:
    rid = _check_clean_id(val, field)
    if rid not in RULE_BY_ID:
        raise DesignSlopFailure("invalid_rule_id", f"{field} references unknown rule_id: {rid!r}")
    return rid


def _check_rule_id_list(val: Any, field: str) -> list[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise DesignSlopFailure("type_error", f"{field} must be a sequence of rule IDs")
    if len(val) > MAX_FINDINGS_CEILING:
        raise DesignSlopFailure("out_of_bounds", f"{field} exceeds {MAX_FINDINGS_CEILING}")
    seen: set[str] = set()
    out: list[str] = []
    for i, item in enumerate(val):
        rid = _check_rule_id(item, f"{field}[{i}]")
        if rid in seen:
            raise DesignSlopFailure("duplicate_rule_id", f"{field} contains duplicate rule_id: {rid!r}")
        seen.add(rid)
        out.append(rid)
    out.sort()
    return out


def _check_tokens(val: Any, field: str) -> dict[str, Any]:
    if val is None:
        return {}
    if not isinstance(val, Mapping):
        raise DesignSlopFailure("type_error", f"{field} must be a mapping or null")
    unk = sorted(set(val.keys()) - ALLOWED_TOKEN_KEYS)
    if unk:
        raise DesignSlopFailure("unknown_key", f"Unknown token key(s) in {field}: {unk}")
    out: dict[str, Any] = {}
    for k in sorted(val.keys()):
        v = val[k]
        if k in {"radius_px", "spacing_unit_px", "elevation_level"}:
            out[k] = _require_strict_int(v, f"{field}.{k}", lo=0, hi=128)
        else:
            out[k] = _check_clean_id(v, f"{field}.{k}")
    return out


def _check_signals(val: Any, field: str) -> dict[str, Any]:
    if val is None:
        return {}
    if not isinstance(val, Mapping):
        raise DesignSlopFailure("type_error", f"{field} must be a mapping or null")
    unk = sorted(set(val.keys()) - ALLOWED_SIGNAL_KEYS)
    if unk:
        raise DesignSlopFailure("unknown_key", f"Unknown signal key(s) in {field}: {unk}")
    out: dict[str, Any] = {}
    for k in sorted(val.keys()):
        v = val[k]
        if k in {
            "has_focus_ring",
            "respects_reduced_motion",
            "has_gradient_text",
            "has_grey_on_color",
            "has_placeholder_copy",
            "color_only_status",
            "missing_semantic_landmark",
            "missing_control_label",
            "has_dark_pattern_urgency",
        }:
            out[k] = _require_strict_bool(v, f"{field}.{k}")
        elif k == "contrast_ratio_tenths":
            out[k] = _require_strict_int(v, f"{field}.{k}", lo=10, hi=210)
        elif k in {"body_font_px", "touch_target_px"}:
            out[k] = _require_strict_int(v, f"{field}.{k}", lo=1, hi=256)
        else:
            out[k] = _require_strict_int(v, f"{field}.{k}", lo=0, hi=100)
    return out


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise DesignSlopFailure("invalid_timestamp", f"{field} must match YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DesignSlopFailure("invalid_timestamp", f"{field} invalid calendar timestamp: {val!r}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize policy; ``None`` resolves strictly to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise DesignSlopFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DesignSlopFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise DesignSlopFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise DesignSlopFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    for fk in POLICY_FLOOR_FLAG_KEYS:
        if fk in policy:
            if policy[fk] is None:
                raise DesignSlopFailure("null_policy_field", f"policy.{fk} cannot be null")
            bv = _require_strict_bool(policy[fk], f"policy.{fk}")
            if bv is not False:
                raise DesignSlopFailure("policy_floor_violation", f"policy.{fk} cannot be weakened to true")
            out[fk] = False
    bounds_spec = (
        ("max_surfaces", 1, MAX_SURFACES_CEILING),
        ("max_contexts", 1, MAX_CONTEXTS_CEILING),
        ("max_findings", 1, MAX_FINDINGS_CEILING),
        ("max_moves", 1, MAX_MOVES_CEILING),
        ("max_record_age_seconds", MAX_RECORD_AGE_FLOOR, MAX_RECORD_AGE_CEILING),
        ("min_text_len", MIN_TEXT_LEN_FLOOR, MIN_TEXT_LEN_CEILING),
        ("a11y_contrast_floor_tenths", A11Y_CONTRAST_FLOOR_MIN, A11Y_CONTRAST_FLOOR_MAX),
        ("a11y_font_px_floor", A11Y_FONT_PX_FLOOR_MIN, A11Y_FONT_PX_FLOOR_MAX),
        ("a11y_touch_target_px_floor", A11Y_TOUCH_TARGET_FLOOR_MIN, A11Y_TOUCH_TARGET_FLOOR_MAX),
    )
    for key, lo, hi in bounds_spec:
        if key in policy:
            if policy[key] is None:
                raise DesignSlopFailure("null_policy_field", f"policy.{key} cannot be null")
            out[key] = _require_strict_int(policy[key], f"policy.{key}", lo=lo, hi=hi)
    return out


def derive_rule_category_counts() -> dict[str, int]:
    """Derive rule counts per category directly from ``SLOP_RULES``."""
    counts: dict[str, int] = {}
    for rule in SLOP_RULES:
        cat = str(rule["category"])
        counts[cat] = counts.get(cat, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (CATEGORY_PRIORITY[kv[0]], kv[0])))


def compute_severity_score(rule_ids: Sequence[str]) -> int:
    return sum(SEVERITY_WEIGHT[RULE_BY_ID[rid]["base_severity"]] for rid in rule_ids)


def derive_rules_from_signals(signals: Mapping[str, Any], *, policy: Mapping[str, Any]) -> list[str]:
    """Deterministically derive triggered rule IDs from structured surface signals."""
    hits: set[str] = set()
    if "contrast_ratio_tenths" in signals and signals["contrast_ratio_tenths"] < policy["a11y_contrast_floor_tenths"]:
        hits.add("a11y_low_contrast_text")
    if "body_font_px" in signals and signals["body_font_px"] < policy["a11y_font_px_floor"]:
        hits.add("a11y_body_font_too_small")
    if "touch_target_px" in signals and signals["touch_target_px"] < policy["a11y_touch_target_px_floor"]:
        hits.add("a11y_touch_target_undersized")
    if signals.get("has_focus_ring") is False:
        hits.add("a11y_missing_focus_ring")
    if signals.get("respects_reduced_motion") is False:
        hits.add("a11y_ignores_reduced_motion")
    if signals.get("color_only_status") is True:
        hits.add("a11y_color_only_status")
    if signals.get("missing_semantic_landmark") is True:
        hits.add("a11y_missing_semantic_landmark")
    if signals.get("missing_control_label") is True:
        hits.add("a11y_missing_control_label")
    if signals.get("has_gradient_text") is True:
        hits.add("slop_gradient_text")
    if "nested_card_depth" in signals and signals["nested_card_depth"] > 1:
        hits.add("slop_nested_cards")
    if signals.get("has_grey_on_color") is True:
        hits.add("slop_grey_on_color")
    if "font_family_count" in signals and signals["font_family_count"] > 3:
        hits.add("type_excessive_font_families")
    if "primary_cta_count" in signals and signals["primary_cta_count"] > 1:
        hits.add("layout_competing_primary_ctas")
    if "glassmorphism_layers" in signals and signals["glassmorphism_layers"] > 1:
        hits.add("slop_glassmorphism_overload")
    if "shadow_stack_count" in signals and signals["shadow_stack_count"] > 2:
        hits.add("slop_shadow_soup")
    if signals.get("has_placeholder_copy") is True:
        hits.add("content_placeholder_copy")
    if "infinite_pulse_count" in signals and signals["infinite_pulse_count"] > 0:
        hits.add("ix_infinite_pulse_distraction")
    if signals.get("has_dark_pattern_urgency") is True:
        hits.add("content_dark_pattern_urgency")
    return sorted(hits)


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_context_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "context_seal"}
    return CONTEXT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_surface_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "surface_seal"}
    return SURFACE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_finding_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "finding_seal"}
    return FINDING_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_move_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "move_seal"}
    return MOVE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(rep: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rep.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_context_record(
    *,
    context_id: str,
    run_id: str,
    doc_kind: str,
    target_scope: str,
    industry: str,
    content_digest: str | None,
    recorded_at_utc: str,
    a11y_contrast_min_tenths: int = 45,
    a11y_min_font_px: int = 12,
    a11y_min_touch_target_px: int = 44,
    a11y_require_focus_ring: bool = True,
    a11y_require_reduced_motion: bool = True,
    tokens: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "context.recorded_at_utc")
    dk = _check_opt_text(doc_kind, "context.doc_kind", max_len=32)
    if dk not in CONTEXT_DOC_KINDS:
        raise DesignSlopFailure("invalid_doc_kind", f"Invalid context doc_kind: {doc_kind!r}")
    ind = _check_clean_id(industry, "context.industry")
    if ind not in KNOWN_INDUSTRIES:
        raise DesignSlopFailure("invalid_industry", f"Unknown industry: {ind!r}")
    rec: dict[str, Any] = {
        "schema": CONTEXT_SCHEMA,
        "context_id": _check_clean_id(context_id, "context.context_id"),
        "run_id": _check_clean_id(run_id, "context.run_id"),
        "doc_kind": dk,
        "target_scope": _check_clean_id(target_scope, "context.target_scope"),
        "industry": ind,
        "a11y_contrast_min_tenths": _require_strict_int(
            a11y_contrast_min_tenths, "context.a11y_contrast_min_tenths", lo=10, hi=210
        ),
        "a11y_min_font_px": _require_strict_int(a11y_min_font_px, "context.a11y_min_font_px", lo=1, hi=64),
        "a11y_min_touch_target_px": _require_strict_int(
            a11y_min_touch_target_px, "context.a11y_min_touch_target_px", lo=1, hi=128
        ),
        "a11y_require_focus_ring": _require_strict_bool(a11y_require_focus_ring, "context.a11y_require_focus_ring"),
        "a11y_require_reduced_motion": _require_strict_bool(
            a11y_require_reduced_motion, "context.a11y_require_reduced_motion"
        ),
        "tokens": _check_tokens(tokens, "context.tokens"),
        "content_digest": _check_opt_sha256(content_digest, "context.content_digest"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "context.declared_label", max_len=128),
    }
    rec["context_seal"] = compute_context_seal(rec)
    return rec


def build_surface_record(
    *,
    surface_id: str,
    run_id: str,
    page_path: str,
    industry: str,
    scan_status: str,
    scan_digest: str | None,
    recorded_at_utc: str,
    observed_signals: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "surface.recorded_at_utc")
    ind = _check_clean_id(industry, "surface.industry")
    if ind not in KNOWN_INDUSTRIES:
        raise DesignSlopFailure("invalid_industry", f"Unknown industry: {ind!r}")
    st = _check_clean_id(scan_status, "surface.scan_status")
    if st not in SCAN_STATUSES:
        raise DesignSlopFailure("invalid_scan_status", f"Invalid scan_status: {st!r}")
    rec: dict[str, Any] = {
        "schema": SURFACE_SCHEMA,
        "surface_id": _check_clean_id(surface_id, "surface.surface_id"),
        "run_id": _check_clean_id(run_id, "surface.run_id"),
        "page_path": _check_clean_page_path(page_path, "surface.page_path"),
        "industry": ind,
        "scan_status": st,
        "scan_digest": _check_opt_sha256(scan_digest, "surface.scan_digest"),
        "observed_signals": _check_signals(observed_signals, "surface.observed_signals"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "surface.declared_label", max_len=128),
    }
    rec["surface_seal"] = compute_surface_seal(rec)
    return rec


def build_finding_record(
    *,
    finding_id: str,
    run_id: str,
    surface_id: str,
    rule_id: str,
    evidence_digest: str | None,
    evidence_note: str | None,
    recorded_at_utc: str,
    declared_severity: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "finding.recorded_at_utc")
    if declared_severity is not None and declared_severity not in SEVERITY_RANK:
        raise DesignSlopFailure("invalid_severity", f"Invalid declared_severity: {declared_severity!r}")
    rec: dict[str, Any] = {
        "schema": FINDING_SCHEMA,
        "finding_id": _check_clean_id(finding_id, "finding.finding_id"),
        "run_id": _check_clean_id(run_id, "finding.run_id"),
        "surface_id": _check_clean_id(surface_id, "finding.surface_id"),
        "rule_id": _check_rule_id(rule_id, "finding.rule_id"),
        "evidence_digest": _check_opt_sha256(evidence_digest, "finding.evidence_digest"),
        "evidence_note": _check_opt_text(evidence_note, "finding.evidence_note", allow_empty=True),
        "declared_severity": declared_severity,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "finding.declared_label", max_len=128),
    }
    rec["finding_seal"] = compute_finding_seal(rec)
    return rec


def build_move_record(
    *,
    move_id: str,
    run_id: str,
    target_surface_id: str,
    move_kind: str,
    before_rule_ids: Sequence[str],
    after_rule_ids: Sequence[str],
    before_digest: str | None,
    after_digest: str | None,
    rationale: str | None,
    recorded_at_utc: str,
    before_finding_count: int | None = None,
    after_finding_count: int | None = None,
    before_severity_score: int | None = None,
    after_severity_score: int | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "move.recorded_at_utc")
    mk = _check_clean_id(move_kind, "move.move_kind")
    if mk not in MOVE_KINDS:
        raise DesignSlopFailure("invalid_move_kind", f"Invalid move_kind: {mk!r}")
    b_ids = _check_rule_id_list(before_rule_ids, "move.before_rule_ids")
    a_ids = _check_rule_id_list(after_rule_ids, "move.after_rule_ids")
    b_cnt = len(b_ids) if before_finding_count is None else _require_strict_int(before_finding_count, "move.before_finding_count", lo=0, hi=MAX_FINDINGS_CEILING)
    a_cnt = len(a_ids) if after_finding_count is None else _require_strict_int(after_finding_count, "move.after_finding_count", lo=0, hi=MAX_FINDINGS_CEILING)
    b_scr = compute_severity_score(b_ids) if before_severity_score is None else _require_strict_int(before_severity_score, "move.before_severity_score", lo=0, hi=1_000_000)
    a_scr = compute_severity_score(a_ids) if after_severity_score is None else _require_strict_int(after_severity_score, "move.after_severity_score", lo=0, hi=1_000_000)
    rec: dict[str, Any] = {
        "schema": MOVE_SCHEMA,
        "move_id": _check_clean_id(move_id, "move.move_id"),
        "run_id": _check_clean_id(run_id, "move.run_id"),
        "target_surface_id": _check_clean_id(target_surface_id, "move.target_surface_id"),
        "move_kind": mk,
        "before_rule_ids": b_ids,
        "after_rule_ids": a_ids,
        "before_finding_count": b_cnt,
        "after_finding_count": a_cnt,
        "before_severity_score": b_scr,
        "after_severity_score": a_scr,
        "before_digest": _check_opt_sha256(before_digest, "move.before_digest"),
        "after_digest": _check_opt_sha256(after_digest, "move.after_digest"),
        "rationale": _check_opt_text(rationale, "move.rationale", allow_empty=True),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _check_opt_text(declared_label, "move.declared_label", max_len=128),
    }
    rec["move_seal"] = compute_move_seal(rec)
    return rec


def _normalize_contexts(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DesignSlopFailure("type_error", "contexts must be a sequence or null")
    if len(raw_list) > max_records:
        raise DesignSlopFailure("out_of_bounds", f"contexts exceeds max_contexts={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DesignSlopFailure("type_error", f"contexts[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONTEXT_KEYS)
        if unk:
            raise DesignSlopFailure("unknown_key", f"Unknown key(s) in contexts[{idx}]: {unk}")
        miss = sorted(REQUIRED_CONTEXT_KEYS - set(raw.keys()))
        if miss:
            raise DesignSlopFailure("missing_field", f"Missing key(s) in contexts[{idx}]: {miss}")
        if raw["schema"] != CONTEXT_SCHEMA:
            raise DesignSlopFailure("invalid_schema", f"contexts[{idx}].schema must be {CONTEXT_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"contexts[{idx}].recorded_at_utc")
        dk = _check_opt_text(raw["doc_kind"], f"contexts[{idx}].doc_kind", max_len=32)
        if dk not in CONTEXT_DOC_KINDS:
            raise DesignSlopFailure("invalid_doc_kind", f"contexts[{idx}].doc_kind invalid: {dk!r}")
        ind = _check_clean_id(raw["industry"], f"contexts[{idx}].industry")
        if ind not in KNOWN_INDUSTRIES:
            raise DesignSlopFailure("invalid_industry", f"contexts[{idx}].industry invalid: {ind!r}")
        seal = raw["context_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _CONTEXT_SEAL_RX.match(seal):
                raise DesignSlopFailure("invalid_context_seal", f"contexts[{idx}].context_seal malformed")
            if compute_context_seal(raw) != seal:
                raise DesignSlopFailure("forged_context_seal", f"contexts[{idx}].context_seal mismatch")
        out.append(
            {
                "context_id": _check_clean_id(raw["context_id"], f"contexts[{idx}].context_id"),
                "run_id": _check_clean_id(raw["run_id"], f"contexts[{idx}].run_id"),
                "doc_kind": dk,
                "target_scope": _check_clean_id(raw["target_scope"], f"contexts[{idx}].target_scope"),
                "industry": ind,
                "a11y_contrast_min_tenths": _require_strict_int(
                    raw["a11y_contrast_min_tenths"], f"contexts[{idx}].a11y_contrast_min_tenths", lo=10, hi=210
                ),
                "a11y_min_font_px": _require_strict_int(
                    raw["a11y_min_font_px"], f"contexts[{idx}].a11y_min_font_px", lo=1, hi=64
                ),
                "a11y_min_touch_target_px": _require_strict_int(
                    raw["a11y_min_touch_target_px"], f"contexts[{idx}].a11y_min_touch_target_px", lo=1, hi=128
                ),
                "a11y_require_focus_ring": _require_strict_bool(
                    raw["a11y_require_focus_ring"], f"contexts[{idx}].a11y_require_focus_ring"
                ),
                "a11y_require_reduced_motion": _require_strict_bool(
                    raw["a11y_require_reduced_motion"], f"contexts[{idx}].a11y_require_reduced_motion"
                ),
                "tokens": _check_tokens(raw["tokens"], f"contexts[{idx}].tokens"),
                "content_digest": _check_opt_sha256(raw["content_digest"], f"contexts[{idx}].content_digest"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"contexts[{idx}].declared_label", max_len=128),
                "context_seal": seal,
            }
        )
    out.sort(key=lambda c: (c["doc_kind"], c["target_scope"], c["context_id"]))
    return out, unsealed


def _normalize_surfaces(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DesignSlopFailure("type_error", "surfaces must be a sequence or null")
    if len(raw_list) > max_records:
        raise DesignSlopFailure("out_of_bounds", f"surfaces exceeds max_surfaces={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DesignSlopFailure("type_error", f"surfaces[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SURFACE_KEYS)
        if unk:
            raise DesignSlopFailure("unknown_key", f"Unknown key(s) in surfaces[{idx}]: {unk}")
        miss = sorted(REQUIRED_SURFACE_KEYS - set(raw.keys()))
        if miss:
            raise DesignSlopFailure("missing_field", f"Missing key(s) in surfaces[{idx}]: {miss}")
        if raw["schema"] != SURFACE_SCHEMA:
            raise DesignSlopFailure("invalid_schema", f"surfaces[{idx}].schema must be {SURFACE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"surfaces[{idx}].recorded_at_utc")
        ind = _check_clean_id(raw["industry"], f"surfaces[{idx}].industry")
        if ind not in KNOWN_INDUSTRIES:
            raise DesignSlopFailure("invalid_industry", f"surfaces[{idx}].industry invalid: {ind!r}")
        st = _check_clean_id(raw["scan_status"], f"surfaces[{idx}].scan_status")
        if st not in SCAN_STATUSES:
            raise DesignSlopFailure("invalid_scan_status", f"surfaces[{idx}].scan_status invalid: {st!r}")
        seal = raw["surface_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _SURFACE_SEAL_RX.match(seal):
                raise DesignSlopFailure("invalid_surface_seal", f"surfaces[{idx}].surface_seal malformed")
            if compute_surface_seal(raw) != seal:
                raise DesignSlopFailure("forged_surface_seal", f"surfaces[{idx}].surface_seal mismatch")
        out.append(
            {
                "surface_id": _check_clean_id(raw["surface_id"], f"surfaces[{idx}].surface_id"),
                "run_id": _check_clean_id(raw["run_id"], f"surfaces[{idx}].run_id"),
                "page_path": _check_clean_page_path(raw["page_path"], f"surfaces[{idx}].page_path"),
                "industry": ind,
                "scan_status": st,
                "scan_digest": _check_opt_sha256(raw["scan_digest"], f"surfaces[{idx}].scan_digest"),
                "observed_signals": _check_signals(raw["observed_signals"], f"surfaces[{idx}].observed_signals"),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"surfaces[{idx}].declared_label", max_len=128),
                "surface_seal": seal,
            }
        )
    out.sort(key=lambda s: (s["surface_id"], s["page_path"]))
    return out, unsealed


def _normalize_findings(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DesignSlopFailure("type_error", "findings must be a sequence or null")
    if len(raw_list) > max_records:
        raise DesignSlopFailure("out_of_bounds", f"findings exceeds max_findings={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DesignSlopFailure("type_error", f"findings[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FINDING_KEYS)
        if unk:
            raise DesignSlopFailure("unknown_key", f"Unknown key(s) in findings[{idx}]: {unk}")
        miss = sorted(REQUIRED_FINDING_KEYS - set(raw.keys()))
        if miss:
            raise DesignSlopFailure("missing_field", f"Missing key(s) in findings[{idx}]: {miss}")
        if raw["schema"] != FINDING_SCHEMA:
            raise DesignSlopFailure("invalid_schema", f"findings[{idx}].schema must be {FINDING_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"findings[{idx}].recorded_at_utc")
        dsev = raw["declared_severity"]
        if dsev is not None and dsev not in SEVERITY_RANK:
            raise DesignSlopFailure("invalid_severity", f"findings[{idx}].declared_severity invalid: {dsev!r}")
        seal = raw["finding_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _FINDING_SEAL_RX.match(seal):
                raise DesignSlopFailure("invalid_finding_seal", f"findings[{idx}].finding_seal malformed")
            if compute_finding_seal(raw) != seal:
                raise DesignSlopFailure("forged_finding_seal", f"findings[{idx}].finding_seal mismatch")
        out.append(
            {
                "finding_id": _check_clean_id(raw["finding_id"], f"findings[{idx}].finding_id"),
                "run_id": _check_clean_id(raw["run_id"], f"findings[{idx}].run_id"),
                "surface_id": _check_clean_id(raw["surface_id"], f"findings[{idx}].surface_id"),
                "rule_id": _check_rule_id(raw["rule_id"], f"findings[{idx}].rule_id"),
                "evidence_digest": _check_opt_sha256(raw["evidence_digest"], f"findings[{idx}].evidence_digest"),
                "evidence_note": _check_opt_text(raw["evidence_note"], f"findings[{idx}].evidence_note", allow_empty=True),
                "declared_severity": dsev,
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"findings[{idx}].declared_label", max_len=128),
                "finding_seal": seal,
            }
        )
    out.sort(key=lambda f: (f["surface_id"], f["rule_id"], f["finding_id"]))
    return out, unsealed


def _normalize_moves(
    raw_list: Sequence[Mapping[str, Any]] | None, *, max_records: int
) -> tuple[list[dict[str, Any]], int]:
    if raw_list is None:
        return [], 0
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DesignSlopFailure("type_error", "moves must be a sequence or null")
    if len(raw_list) > max_records:
        raise DesignSlopFailure("out_of_bounds", f"moves exceeds max_moves={max_records}")
    out: list[dict[str, Any]] = []
    unsealed = 0
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DesignSlopFailure("type_error", f"moves[{idx}] must be a mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_MOVE_KEYS)
        if unk:
            raise DesignSlopFailure("unknown_key", f"Unknown key(s) in moves[{idx}]: {unk}")
        miss = sorted(REQUIRED_MOVE_KEYS - set(raw.keys()))
        if miss:
            raise DesignSlopFailure("missing_field", f"Missing key(s) in moves[{idx}]: {miss}")
        if raw["schema"] != MOVE_SCHEMA:
            raise DesignSlopFailure("invalid_schema", f"moves[{idx}].schema must be {MOVE_SCHEMA!r}")
        rts = raw["recorded_at_utc"]
        if rts is not None:
            parse_iso_utc(rts, f"moves[{idx}].recorded_at_utc")
        mk = _check_clean_id(raw["move_kind"], f"moves[{idx}].move_kind")
        if mk not in MOVE_KINDS:
            raise DesignSlopFailure("invalid_move_kind", f"moves[{idx}].move_kind invalid: {mk!r}")
        seal = raw["move_seal"]
        if seal is None:
            unsealed += 1
        else:
            if not isinstance(seal, str) or not _MOVE_SEAL_RX.match(seal):
                raise DesignSlopFailure("invalid_move_seal", f"moves[{idx}].move_seal malformed")
            if compute_move_seal(raw) != seal:
                raise DesignSlopFailure("forged_move_seal", f"moves[{idx}].move_seal mismatch")
        out.append(
            {
                "move_id": _check_clean_id(raw["move_id"], f"moves[{idx}].move_id"),
                "run_id": _check_clean_id(raw["run_id"], f"moves[{idx}].run_id"),
                "target_surface_id": _check_clean_id(raw["target_surface_id"], f"moves[{idx}].target_surface_id"),
                "move_kind": mk,
                "before_rule_ids": _check_rule_id_list(raw["before_rule_ids"], f"moves[{idx}].before_rule_ids"),
                "after_rule_ids": _check_rule_id_list(raw["after_rule_ids"], f"moves[{idx}].after_rule_ids"),
                "before_finding_count": _require_strict_int(
                    raw["before_finding_count"], f"moves[{idx}].before_finding_count", lo=0, hi=MAX_FINDINGS_CEILING
                ),
                "after_finding_count": _require_strict_int(
                    raw["after_finding_count"], f"moves[{idx}].after_finding_count", lo=0, hi=MAX_FINDINGS_CEILING
                ),
                "before_severity_score": _require_strict_int(
                    raw["before_severity_score"], f"moves[{idx}].before_severity_score", lo=0, hi=1_000_000
                ),
                "after_severity_score": _require_strict_int(
                    raw["after_severity_score"], f"moves[{idx}].after_severity_score", lo=0, hi=1_000_000
                ),
                "before_digest": _check_opt_sha256(raw["before_digest"], f"moves[{idx}].before_digest"),
                "after_digest": _check_opt_sha256(raw["after_digest"], f"moves[{idx}].after_digest"),
                "rationale": _check_opt_text(raw["rationale"], f"moves[{idx}].rationale", allow_empty=True),
                "recorded_at_utc": rts,
                "declared_label": _check_opt_text(raw.get("declared_label"), f"moves[{idx}].declared_label", max_len=128),
                "move_seal": seal,
            }
        )
    out.sort(key=lambda m: (m["target_surface_id"], m["move_kind"], m["move_id"]))
    return out, unsealed


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    leaks: list[str] = []
    for top_field, bare in (("run_id", False), ("node_id", False), ("declared_label", True), ("declared_scope", True)):
        val = report.get(top_field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val, include_bare_hostnames=bare)
            if hits:
                leaks.append(f"{top_field}:{','.join(hits)}")
    for sa in report.get("surface_audits") or ():
        if isinstance(sa, Mapping):
            for field in ("surface_id", "page_path"):
                val = sa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"surface_audits.{field}:{','.join(hits)}")
    for fa in report.get("finding_audits") or ():
        if isinstance(fa, Mapping):
            for field in ("finding_id", "surface_id"):
                val = fa.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"finding_audits.{field}:{','.join(hits)}")
    for ma in report.get("move_audits") or ():
        if isinstance(ma, Mapping):
            for field in ("move_id", "target_surface_id"):
                val = ma.get(field)
                if isinstance(val, str):
                    _, hits = redact_identifiers(val, include_bare_hostnames=True)
                    if hits:
                        leaks.append(f"move_audits.{field}:{','.join(hits)}")
    for list_field in ("contradictions", "caveats", "override_conflicts"):
        for item in report.get(list_field) or ():
            if isinstance(item, str):
                _, hits = redact_identifiers(item, include_bare_hostnames=True)
                if hits:
                    leaks.append(f"{list_field}:{','.join(hits)}")
    return leaks


def evaluate_design_slop_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    contexts: Sequence[Mapping[str, Any]] | None = None,
    surfaces: Sequence[Mapping[str, Any]] | None = None,
    findings: Sequence[Mapping[str, Any]] | None = None,
    moves: Sequence[Mapping[str, Any]] | None = None,
    declared_total_surfaces: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Audit offline design slop tells, context override hierarchy, industry anti-patterns, and named refinement moves."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _check_opt_text(declared_scope, "declared_scope", max_len=128)
    decl_total = _check_opt_int(declared_total_surfaces, "declared_total_surfaces", lo=0, hi=MAX_SURFACES_CEILING)

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    override_conflicts: list[str] = []

    if eff_rid is not None:
        eff_rid, rid_h = redact_identifiers(eff_rid, include_bare_hostnames=False)
        if rid_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_run_id:{eff_rid}")
    if eff_node is not None:
        eff_node, nh = redact_identifiers(eff_node, include_bare_hostnames=False)
        if nh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_node_id:{eff_node}")
    if eff_lbl is not None:
        eff_lbl, lh = redact_identifiers(eff_lbl, include_bare_hostnames=True)
        if lh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_label:{eff_lbl}")
    if eff_scope is not None:
        eff_scope, sh = redact_identifiers(eff_scope, include_bare_hostnames=True)
        if sh:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_declared_scope:{eff_scope}")

    if surface is None:
        eff_surf: str | None = None
        reasons.append("missing_surface")
    else:
        s_clean = _check_clean_id(surface, "surface")
        if s_clean in DE_SCOPED_SURFACES:
            raise DesignSlopFailure("unsupported_surface", f"Surface {s_clean!r} is de-scoped (offline records only)")
        if s_clean not in VALID_SURFACES:
            raise DesignSlopFailure("unsupported_surface", f"Unknown surface {s_clean!r}")
        eff_surf = s_clean

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DesignSlopFailure("future_timestamp", "as_of_utc exceeds current UTC time beyond allowed skew")

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_node is None:
        reasons.append("missing_node_id")

    norm_contexts, ctx_unsealed = _normalize_contexts(contexts, max_records=eff_policy["max_contexts"])
    norm_surfaces, srf_unsealed = _normalize_surfaces(surfaces, max_records=eff_policy["max_surfaces"])
    norm_findings, fnd_unsealed = _normalize_findings(findings, max_records=eff_policy["max_findings"])
    norm_moves, mov_unsealed = _normalize_moves(moves, max_records=eff_policy["max_moves"])

    unsealed_record_count = ctx_unsealed + srf_unsealed + fnd_unsealed + mov_unsealed
    if ctx_unsealed:
        reasons.append("unsealed_context_record")
    if srf_unsealed:
        reasons.append("unsealed_surface_record")
    if fnd_unsealed:
        reasons.append("unsealed_finding_record")
    if mov_unsealed:
        reasons.append("unsealed_move_record")

    missing_gate_count = 0
    stale_record_count = 0
    future_record_count = 0
    duplicate_context_count = 0
    duplicate_surface_count = 0
    duplicate_finding_count = 0
    duplicate_move_count = 0
    is_stale = False

    def _check_freshness(ts_str: str | None, label: str) -> bool:
        nonlocal future_record_count, stale_record_count, is_stale, missing_gate_count
        if ts_str is None:
            missing_gate_count += 1
            reasons.append(f"missing_timestamp_{label}")
            return False
        dt = parse_iso_utc(ts_str, label)
        if as_of_dt is not None:
            if (dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                future_record_count += 1
                refusals.append("future_record_refused")
                contradictions.append(f"future_timestamp:{label}")
                return False
            if (as_of_dt - dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                stale_record_count += 1
                reasons.append(f"stale_record_{label}")
                return False
        return True

    # 1. Deduplicate and audit surfaces first so context/finding/move bindings can be checked.
    unique_surfaces: list[dict[str, Any]] = []
    surface_by_id: dict[str, dict[str, Any]] = {}
    seen_page_paths: set[str] = set()
    for s in norm_surfaces:
        sid = s["surface_id"]
        red_sid, sid_h = redact_identifiers(sid, include_bare_hostnames=True)
        red_pp, pp_h = redact_identifiers(s["page_path"], include_bare_hostnames=True)
        _, dl_h = redact_identifiers(s["declared_label"] or "", include_bare_hostnames=True)
        if sid_h or pp_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_surface:{red_sid}")
        if sid in surface_by_id or s["page_path"] in seen_page_paths:
            duplicate_surface_count += 1
            refusals.append("duplicate_surface_refused")
            contradictions.append(f"duplicate_surface:{red_sid}:{red_pp}")
            continue
        surface_by_id[sid] = s
        seen_page_paths.add(s["page_path"])
        unique_surfaces.append(s)

    # 2. Audit context documents and master vs page override hierarchy.
    unique_contexts: list[dict[str, Any]] = []
    seen_ctx_ids: set[str] = set()
    seen_global_kinds: dict[str, dict[str, Any]] = {}
    page_overrides_by_surface: dict[str, list[dict[str, Any]]] = {}
    a11y_override_widening_count = 0

    for c in norm_contexts:
        cid = c["context_id"]
        red_cid, cid_h = redact_identifiers(cid, include_bare_hostnames=True)
        red_sc, sc_h = redact_identifiers(c["target_scope"], include_bare_hostnames=True)
        _, dl_h = redact_identifiers(c["declared_label"] or "", include_bare_hostnames=True)
        if cid_h or sc_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_context:{red_cid}")
        if cid in seen_ctx_ids:
            duplicate_context_count += 1
            refusals.append("duplicate_context_refused")
            contradictions.append(f"duplicate_context:{red_cid}")
            continue
        seen_ctx_ids.add(cid)
        _check_freshness(c["recorded_at_utc"], f"context.{cid}")
        if eff_rid is not None and c["run_id"] != eff_rid:
            refusals.append("cross_run_context_refused")
            contradictions.append(f"cross_run_context:{red_cid}")
        dig = c["content_digest"]
        if dig is None:
            missing_gate_count += 1
            reasons.append("missing_context_digest")
        elif _is_degenerate_sha256(dig):
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_context_digest:{red_cid}")

        below_policy = (
            c["a11y_contrast_min_tenths"] < eff_policy["a11y_contrast_floor_tenths"]
            or c["a11y_min_font_px"] < eff_policy["a11y_font_px_floor"]
            or c["a11y_min_touch_target_px"] < eff_policy["a11y_touch_target_px_floor"]
            or c["a11y_require_focus_ring"] is not True
            or c["a11y_require_reduced_motion"] is not True
        )
        if below_policy:
            a11y_override_widening_count += 1
            refusals.append("page_override_widens_a11y_floor_refused")
            contradictions.append(f"context_below_a11y_floor:{red_cid}:{c['doc_kind']}")

        dk = c["doc_kind"]
        if dk in REQUIRED_GLOBAL_CONTEXT_KINDS:
            if dk in seen_global_kinds:
                duplicate_context_count += 1
                refusals.append("duplicate_context_refused")
                contradictions.append(f"duplicate_global_context_kind:{dk}:{red_cid}")
            else:
                seen_global_kinds[dk] = c
        else:
            if c["target_scope"] == "global" or c["target_scope"] not in surface_by_id:
                missing_gate_count += 1
                reasons.append("page_override_missing_target_surface")
                contradictions.append(f"page_override_orphan_target:{red_cid}:{red_sc}")
            page_overrides_by_surface.setdefault(c["target_scope"], []).append(c)
        unique_contexts.append(c)

    missing_global_context_kinds = [k for k in REQUIRED_GLOBAL_CONTEXT_KINDS if k not in seen_global_kinds]
    missing_global_context_count = len(missing_global_context_kinds)
    if missing_global_context_count > 0:
        missing_gate_count += missing_global_context_count
        reasons.append("missing_global_context_docs")

    # Compare every PAGE_OVERRIDE against MASTER.md (and warn/block conflicts).
    master_doc = seen_global_kinds.get("MASTER.md")
    master_token_count = len(master_doc["tokens"]) if master_doc is not None else 0
    empty_master_token_count = 1 if (master_doc is not None and master_token_count == 0) else 0
    if empty_master_token_count > 0 and master_doc is not None:
        red_master_cid, _ = redact_identifiers(master_doc["context_id"], include_bare_hostnames=True)
        missing_gate_count += 1
        reasons.append("empty_master_context_tokens")
        caveats.append(f"empty_master_context_tokens:{red_master_cid}")
    surface_override_conflicts: dict[str, int] = {}
    surface_a11y_widened: dict[str, bool] = {}
    for c in unique_contexts:
        if c["doc_kind"] != "PAGE_OVERRIDE":
            continue
        cid = c["context_id"]
        red_cid, _ = redact_identifiers(cid, include_bare_hostnames=True)
        tgt = c["target_scope"]
        red_tgt, _ = redact_identifiers(tgt, include_bare_hostnames=True)
        below_policy = (
            c["a11y_contrast_min_tenths"] < eff_policy["a11y_contrast_floor_tenths"]
            or c["a11y_min_font_px"] < eff_policy["a11y_font_px_floor"]
            or c["a11y_min_touch_target_px"] < eff_policy["a11y_touch_target_px_floor"]
            or c["a11y_require_focus_ring"] is not True
            or c["a11y_require_reduced_motion"] is not True
        )
        widened = below_policy
        widened_vs_master = False
        if master_doc is not None:
            if c["a11y_contrast_min_tenths"] < master_doc["a11y_contrast_min_tenths"]:
                widened = True
                widened_vs_master = True
                override_conflicts.append(
                    f"a11y_contrast_widened:{red_cid}:{red_tgt}:{c['a11y_contrast_min_tenths']}<{master_doc['a11y_contrast_min_tenths']}"
                )
            if c["a11y_min_font_px"] < master_doc["a11y_min_font_px"]:
                widened = True
                widened_vs_master = True
                override_conflicts.append(
                    f"a11y_font_widened:{red_cid}:{red_tgt}:{c['a11y_min_font_px']}<{master_doc['a11y_min_font_px']}"
                )
            if c["a11y_min_touch_target_px"] < master_doc["a11y_min_touch_target_px"]:
                widened = True
                widened_vs_master = True
                override_conflicts.append(
                    f"a11y_touch_target_widened:{red_cid}:{red_tgt}:{c['a11y_min_touch_target_px']}<{master_doc['a11y_min_touch_target_px']}"
                )
            if master_doc["a11y_require_focus_ring"] and not c["a11y_require_focus_ring"]:
                widened = True
                widened_vs_master = True
                override_conflicts.append(f"a11y_focus_ring_weakened:{red_cid}:{red_tgt}")
            if master_doc["a11y_require_reduced_motion"] and not c["a11y_require_reduced_motion"]:
                widened = True
                widened_vs_master = True
                override_conflicts.append(f"a11y_reduced_motion_weakened:{red_cid}:{red_tgt}")
            if c["industry"] != master_doc["industry"]:
                override_conflicts.append(
                    f"industry_override:{red_cid}:{red_tgt}:{master_doc['industry']}->{c['industry']}"
                )
                surface_override_conflicts[tgt] = surface_override_conflicts.get(tgt, 0) + 1
            for tk, tv in sorted(c["tokens"].items()):
                if tk in master_doc["tokens"] and master_doc["tokens"][tk] != tv:
                    override_conflicts.append(
                        f"token_override:{red_cid}:{red_tgt}:{tk}:{master_doc['tokens'][tk]}->{tv}"
                    )
                    surface_override_conflicts[tgt] = surface_override_conflicts.get(tgt, 0) + 1
        if widened:
            surface_a11y_widened[tgt] = True
            if widened_vs_master and not below_policy:
                a11y_override_widening_count += 1
            refusals.append("page_override_widens_a11y_floor_refused")
            contradictions.append(f"page_override_widens_a11y_floor:{red_cid}:{red_tgt}")

    # 3. Audit explicit findings (always derive severity from RULE_BY_ID).
    seen_finding_ids: set[str] = set()
    seen_surface_rules: set[tuple[str, str]] = set()
    finding_audits: list[dict[str, Any]] = []
    active_rules_by_surface: dict[str, set[str]] = {}

    for f in norm_findings:
        fid = f["finding_id"]
        sid = f["surface_id"]
        rid = f["rule_id"]
        rule = RULE_BY_ID[rid]
        red_fid, fid_h = redact_identifiers(fid, include_bare_hostnames=True)
        red_sid, sid_h = redact_identifiers(sid, include_bare_hostnames=True)
        _, note_h = redact_identifiers(f["evidence_note"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(f["declared_label"] or "", include_bare_hostnames=True)
        if fid_h or sid_h or note_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_finding:{red_fid}")
        if fid in seen_finding_ids or (sid, rid) in seen_surface_rules:
            duplicate_finding_count += 1
            refusals.append("duplicate_finding_refused")
            contradictions.append(f"duplicate_finding:{red_fid}:{red_sid}:{rid}")
            continue
        seen_finding_ids.add(fid)
        seen_surface_rules.add((sid, rid))

        _check_freshness(f["recorded_at_utc"], f"finding.{fid}")
        if eff_rid is not None and f["run_id"] != eff_rid:
            refusals.append("cross_run_finding_refused")
            contradictions.append(f"cross_run_finding:{red_fid}")
        if sid not in surface_by_id:
            missing_gate_count += 1
            reasons.append("finding_missing_surface_binding")
            contradictions.append(f"finding_missing_surface:{red_fid}:{red_sid}")

        dig = f["evidence_digest"]
        dig_deg = dig is not None and _is_degenerate_sha256(dig)
        dig_ok = dig is not None and not dig_deg
        if dig is None:
            missing_gate_count += 1
            reasons.append("missing_finding_digest")
        elif dig_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_finding_digest:{red_fid}")

        derived_sev = str(rule["base_severity"])
        decl_sev = f["declared_severity"]
        if decl_sev is not None and SEVERITY_RANK[decl_sev] > SEVERITY_RANK[derived_sev]:
            refusals.append("severity_downgrade_refused")
            contradictions.append(f"severity_downgrade:{red_fid}:{rid}:{decl_sev}_weaker_than_{derived_sev}")

        surf_ind = surface_by_id[sid]["industry"] if sid in surface_by_id else None
        is_ind_ap = bool(rule["industries"]) and (surf_ind in rule["industries"])
        active_rules_by_surface.setdefault(sid, set()).add(rid)
        finding_audits.append(
            {
                "finding_id": red_fid,
                "surface_id": red_sid,
                "rule_id": rid,
                "category": rule["category"],
                "category_priority": rule["category_priority"],
                "derived_severity": derived_sev,
                "declared_severity": decl_sev,
                "is_a11y_floor": bool(rule["is_a11y_floor"]),
                "is_industry_anti_pattern": is_ind_ap,
                "source": "reported",
                "evidence_digest_present": dig_ok,
                "absence_claimable": False,
            }
        )

    # 4. Derive signal-based findings on scanned surfaces (omitted findings cannot hide slop).
    derived_signal_finding_count = 0
    derived_count_by_surface: dict[str, int] = {}
    for s in unique_surfaces:
        sid = s["surface_id"]
        red_sid, _ = redact_identifiers(sid, include_bare_hostnames=True)
        if s["scan_status"] != "scanned":
            continue
        sig_hits = derive_rules_from_signals(s["observed_signals"], policy=eff_policy)
        for rid in sig_hits:
            if (sid, rid) in seen_surface_rules:
                continue
            seen_surface_rules.add((sid, rid))
            derived_signal_finding_count += 1
            derived_count_by_surface[sid] = derived_count_by_surface.get(sid, 0) + 1
            rule = RULE_BY_ID[rid]
            is_ind_ap = bool(rule["industries"]) and (s["industry"] in rule["industries"])
            active_rules_by_surface.setdefault(sid, set()).add(rid)
            refusals.append("signal_finding_omitted_refused")
            contradictions.append(f"omitted_signal_finding:{red_sid}:{rid}")
            finding_audits.append(
                {
                    "finding_id": f"derived:{red_sid}:{rid}",
                    "surface_id": red_sid,
                    "rule_id": rid,
                    "category": rule["category"],
                    "category_priority": rule["category_priority"],
                    "derived_severity": str(rule["base_severity"]),
                    "declared_severity": None,
                    "is_a11y_floor": bool(rule["is_a11y_floor"]),
                    "is_industry_anti_pattern": is_ind_ap,
                    "source": "derived_from_signals",
                    "evidence_digest_present": s["scan_digest"] is not None and not _is_degenerate_sha256(s["scan_digest"]),
                    "absence_claimable": False,
                }
            )

    finding_audits.sort(key=lambda fa: (SEVERITY_RANK[fa["derived_severity"]], fa["category_priority"], fa["surface_id"], fa["rule_id"], fa["finding_id"]))

    # 5. Audit named-move records (polish / quieter / distill).
    seen_move_ids: set[str] = set()
    move_audits: list[dict[str, Any]] = []
    move_improved_count = 0
    move_regressed_count = 0
    move_neutral_count = 0

    for m in norm_moves:
        mid = m["move_id"]
        tsid = m["target_surface_id"]
        red_mid, mid_h = redact_identifiers(mid, include_bare_hostnames=True)
        red_tsid, tsid_h = redact_identifiers(tsid, include_bare_hostnames=True)
        _, rat_h = redact_identifiers(m["rationale"] or "", include_bare_hostnames=True)
        _, dl_h = redact_identifiers(m["declared_label"] or "", include_bare_hostnames=True)
        if mid_h or tsid_h or rat_h or dl_h:
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_move:{red_mid}")
        if mid in seen_move_ids:
            duplicate_move_count += 1
            refusals.append("duplicate_move_refused")
            contradictions.append(f"duplicate_move:{red_mid}")
            continue
        seen_move_ids.add(mid)

        _check_freshness(m["recorded_at_utc"], f"move.{mid}")
        if eff_rid is not None and m["run_id"] != eff_rid:
            refusals.append("cross_run_move_refused")
            contradictions.append(f"cross_run_move:{red_mid}")
        if tsid not in surface_by_id:
            missing_gate_count += 1
            reasons.append("move_missing_target_surface")
            contradictions.append(f"move_orphan_target:{red_mid}:{red_tsid}")

        if not _is_substantive_text(m["rationale"], min_len=eff_policy["min_text_len"]):
            refusals.append("placeholder_rationale_refused")
            contradictions.append(f"placeholder_move_rationale:{red_mid}")

        bd = m["before_digest"]
        ad = m["after_digest"]
        bd_deg = bd is not None and _is_degenerate_sha256(bd)
        ad_deg = ad is not None and _is_degenerate_sha256(ad)
        if bd_deg or ad_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_move_digest:{red_mid}")
        digs_ok = bd is not None and ad is not None and not bd_deg and not ad_deg
        if not digs_ok and not (bd_deg or ad_deg):
            missing_gate_count += 1
            reasons.append("missing_move_digest")
        elif digs_ok:
            if m["before_rule_ids"] != m["after_rule_ids"] and bd == ad:
                refusals.append("move_digest_contradicts_delta_refused")
                contradictions.append(f"move_digest_unchanged_with_rule_delta:{red_mid}")

        der_b_cnt = len(m["before_rule_ids"])
        der_a_cnt = len(m["after_rule_ids"])
        der_b_scr = compute_severity_score(m["before_rule_ids"])
        der_a_scr = compute_severity_score(m["after_rule_ids"])
        if (
            m["before_finding_count"] != der_b_cnt
            or m["after_finding_count"] != der_a_cnt
            or m["before_severity_score"] != der_b_scr
            or m["after_severity_score"] != der_a_scr
        ):
            refusals.append("move_delta_mismatch_refused")
            contradictions.append(f"move_delta_mismatch:{red_mid}")

        # Verify move's after_rule_ids does not omit active findings still present on target surface.
        active_on_target = active_rules_by_surface.get(tsid, set())
        if tsid in surface_by_id and not active_on_target.issubset(set(m["after_rule_ids"])):
            hidden = sorted(active_on_target - set(m["after_rule_ids"]))
            refusals.append("move_hides_active_finding_refused")
            contradictions.append(f"move_hides_active_findings:{red_mid}:{','.join(hidden)}")

        cnt_delta = der_a_cnt - der_b_cnt
        scr_delta = der_a_scr - der_b_scr
        if scr_delta < 0 or (scr_delta == 0 and cnt_delta < 0):
            outcome = "improved"
            move_improved_count += 1
        elif scr_delta > 0 or cnt_delta > 0:
            outcome = "regressed"
            move_regressed_count += 1
            contradictions.append(f"move_regressed:{red_mid}:{m['move_kind']}:delta_score={scr_delta}")
        else:
            outcome = "neutral"
            move_neutral_count += 1

        if m["declared_label"] is not None and _norm_key(m["declared_label"]) in FAVOURABLE_LABELS and outcome != "improved":
            refusals.append("taste_label_contradicts_shape_refused")
            contradictions.append(f"move_label_contradicts_{outcome}:{red_mid}")

        move_audits.append(
            {
                "move_id": red_mid,
                "target_surface_id": red_tsid,
                "move_kind": m["move_kind"],
                "derived_before_count": der_b_cnt,
                "derived_after_count": der_a_cnt,
                "finding_count_delta": cnt_delta,
                "derived_before_score": der_b_scr,
                "derived_after_score": der_a_scr,
                "severity_score_delta": scr_delta,
                "outcome": outcome,
                "digests_valid": digs_ok,
                "absence_claimable": False,
            }
        )

    # 6. Build surface audits and run-level counts (including unscanned surfaces as unknown).
    surface_audits: list[dict[str, Any]] = []
    scanned_surface_count = 0
    unscanned_surface_count = 0
    partial_scan_surface_count = 0
    unknown_scan_surface_count = 0
    incomplete_signal_surface_count = 0
    missing_signal_key_count = 0
    anti_pattern_applicable_surface_count = 0
    anti_pattern_unscanned_surface_count = 0

    fav_run_label = eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS
    for s in unique_surfaces:
        sid = s["surface_id"]
        red_sid, _ = redact_identifiers(sid, include_bare_hostnames=True)
        red_pp, _ = redact_identifiers(s["page_path"], include_bare_hostnames=True)
        s_fresh = _check_freshness(s["recorded_at_utc"], f"surface.{sid}")
        cross_run = eff_rid is not None and s["run_id"] != eff_rid
        if cross_run:
            refusals.append("cross_run_surface_refused")
            contradictions.append(f"cross_run_surface:{red_sid}")

        sd = s["scan_digest"]
        sd_deg = sd is not None and _is_degenerate_sha256(sd)
        sd_ok = sd is not None and not sd_deg
        if sd_deg:
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_surface_digest:{red_sid}")

        ind_has_rules = any(s["industry"] in r["industries"] for r in SLOP_RULES)
        if ind_has_rules:
            anti_pattern_applicable_surface_count += 1

        st = s["scan_status"]
        observed_sig_cnt = len(s["observed_signals"])
        missing_sig_keys: list[str] = []
        missing_sig_cnt = 0
        if st == "scanned":
            scanned_surface_count += 1
            if not sd_ok:
                missing_gate_count += 1
                reasons.append("missing_surface_scan_digest")
            missing_sig_keys = sorted(REQUIRED_SIGNAL_KEYS - set(s["observed_signals"].keys()))
            missing_sig_cnt = len(missing_sig_keys)
            if missing_sig_cnt > 0:
                incomplete_signal_surface_count += 1
                missing_signal_key_count += missing_sig_cnt
                missing_gate_count += missing_sig_cnt
                reasons.append("incomplete_surface_signals")
                caveats.append(f"missing_signal_keys:{red_sid}:{missing_sig_cnt}")
        elif st == "unscanned":
            unscanned_surface_count += 1
            missing_gate_count += 1
            reasons.append("unscanned_surface_present")
            if ind_has_rules:
                anti_pattern_unscanned_surface_count += 1
        elif st == "partial":
            partial_scan_surface_count += 1
            missing_gate_count += 1
            reasons.append("partial_scan_surface_present")
            if ind_has_rules:
                anti_pattern_unscanned_surface_count += 1
        else:
            unknown_scan_surface_count += 1
            missing_gate_count += 1
            reasons.append("unknown_scan_surface_present")
            if ind_has_rules:
                anti_pattern_unscanned_surface_count += 1

        s_fas = [fa for fa in finding_audits if fa["surface_id"] == red_sid]
        s_p0 = sum(1 for fa in s_fas if fa["derived_severity"] == "P0")
        s_p1 = sum(1 for fa in s_fas if fa["derived_severity"] == "P1")
        s_p2 = sum(1 for fa in s_fas if fa["derived_severity"] == "P2")
        s_p3 = sum(1 for fa in s_fas if fa["derived_severity"] == "P3")
        s_ap = sum(1 for fa in s_fas if fa["is_industry_anti_pattern"])
        s_ov_cnt = len(page_overrides_by_surface.get(sid, ()))
        s_ov_conf = surface_override_conflicts.get(sid, 0)
        s_a11y_w = bool(surface_a11y_widened.get(sid, False))

        s_fav = s["declared_label"] is not None and _norm_key(s["declared_label"]) in FAVOURABLE_LABELS
        if st != "scanned" and (s_fav or fav_run_label):
            refusals.append("unscanned_surface_clean_label_refused")
            contradictions.append(f"clean_label_over_unscanned_surface:{red_sid}:{st}")
        if (s_fas or s_a11y_w) and (s_fav or fav_run_label):
            refusals.append("taste_label_contradicts_shape_refused")
            contradictions.append(f"taste_label_contradicts_findings:{red_sid}:findings={len(s_fas)}")

        clean_verified = (
            st == "scanned"
            and sd_ok
            and s_fresh
            and not cross_run
            and s["surface_seal"] is not None
            and missing_sig_cnt == 0
            and len(s_fas) == 0
            and not s_a11y_w
            and s_ov_conf == 0
            and missing_global_context_count == 0
            and empty_master_token_count == 0
        )
        surface_audits.append(
            {
                "surface_id": red_sid,
                "page_path": red_pp,
                "industry": s["industry"],
                "scan_status": st,
                "scan_digest_present": sd_ok,
                "observed_signal_count": observed_sig_cnt,
                "missing_signal_count": missing_sig_cnt,
                "missing_signal_keys": missing_sig_keys,
                "finding_count": len(s_fas),
                "derived_signal_finding_count": derived_count_by_surface.get(sid, 0),
                "p0_count": s_p0,
                "p1_count": s_p1,
                "p2_count": s_p2,
                "p3_count": s_p3,
                "anti_pattern_hit_count": s_ap,
                "page_override_count": s_ov_cnt,
                "override_conflict_count": s_ov_conf,
                "a11y_widened": s_a11y_w,
                "clean_verified": clean_verified,
                "absence_claimable": False,
            }
        )

    # 7. Run-level denominator & verdict synthesis.
    unique_surface_count = len(surface_audits)
    if not surface_audits:
        missing_gate_count += 1
        reasons.append("missing_surfaces")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_surfaces_zero")
            contradictions.append("declared_total_surfaces_zero")
        elif decl_total != unique_surface_count:
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and unique_surface_count < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_surfaces_mismatch:{decl_total}!={unique_surface_count}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_surfaces")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_surfaces_denominator")

    p0_count = sum(1 for fa in finding_audits if fa["derived_severity"] == "P0")
    p1_count = sum(1 for fa in finding_audits if fa["derived_severity"] == "P1")
    p2_count = sum(1 for fa in finding_audits if fa["derived_severity"] == "P2")
    p3_count = sum(1 for fa in finding_audits if fa["derived_severity"] == "P3")
    anti_pattern_hit_count = sum(1 for fa in finding_audits if fa["is_industry_anti_pattern"])
    total_active_finding_count = len(finding_audits)

    if override_conflicts:
        caveats.append(f"override_conflicts_named:{len(override_conflicts)}")

    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or eff_surf is None or eff_node is None or as_of_dt is None
    has_partial_gap = (
        total_active_finding_count > 0
        or move_regressed_count > 0
        or bool(override_conflicts)
    )

    if refusals_sorted:
        verdict = "blocked_design_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        for sa in surface_audits:
            sa["clean_verified"] = False
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not surface_audits
        or missing_global_context_count > 0
        or unscanned_surface_count > 0
        or partial_scan_surface_count > 0
        or unknown_scan_surface_count > 0
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_gap:
        verdict = "partial_slop_gaps"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_clean_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    clean_verified_surface_count = sum(1 for sa in surface_audits if sa["clean_verified"])
    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "complete_clean_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    denom = {
        "rule_catalog_count": RULE_CATALOG_COUNT,
        "context_record_count": len(norm_contexts),
        "unique_context_count": len(unique_contexts),
        "duplicate_context_count": duplicate_context_count,
        "missing_global_context_count": missing_global_context_count,
        "master_token_count": master_token_count,
        "empty_master_token_count": empty_master_token_count,
        "override_conflict_count": len(sorted(set(override_conflicts))),
        "a11y_override_widening_count": a11y_override_widening_count,
        "surface_record_count": len(norm_surfaces),
        "unique_surface_count": unique_surface_count,
        "duplicate_surface_count": duplicate_surface_count,
        "declared_total_surfaces": decl_total if decl_total is not None else 0,
        "scanned_surface_count": scanned_surface_count,
        "unscanned_surface_count": unscanned_surface_count,
        "partial_scan_surface_count": partial_scan_surface_count,
        "unknown_scan_surface_count": unknown_scan_surface_count,
        "incomplete_signal_surface_count": incomplete_signal_surface_count,
        "missing_signal_key_count": missing_signal_key_count,
        "clean_verified_surface_count": clean_verified_surface_count,
        "anti_pattern_applicable_surface_count": anti_pattern_applicable_surface_count,
        "anti_pattern_unscanned_surface_count": anti_pattern_unscanned_surface_count,
        "anti_pattern_hit_count": anti_pattern_hit_count,
        "finding_record_count": len(norm_findings),
        "unique_finding_count": total_active_finding_count - derived_signal_finding_count,
        "duplicate_finding_count": duplicate_finding_count,
        "derived_signal_finding_count": derived_signal_finding_count,
        "p0_count": p0_count,
        "p1_count": p1_count,
        "p2_count": p2_count,
        "p3_count": p3_count,
        "total_active_finding_count": total_active_finding_count,
        "move_record_count": len(norm_moves),
        "unique_move_count": len(move_audits),
        "duplicate_move_count": duplicate_move_count,
        "move_improved_count": move_improved_count,
        "move_regressed_count": move_regressed_count,
        "move_neutral_count": move_neutral_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))
    override_conflicts_sorted = sorted(set(override_conflicts))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="design_slop_detector",
        candidate_verdict=verdict,
        records={"contexts": contexts, "surfaces": surfaces, "findings": findings, "moves": moves},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "rule_catalog_count": RULE_CATALOG_COUNT,
        "rule_category_counts": derive_rule_category_counts(),
        "context_doc_kinds_present": sorted(seen_global_kinds.keys()),
        "missing_global_context_kinds": missing_global_context_kinds,
        "override_conflicts": override_conflicts_sorted,
        "surface_audits": surface_audits,
        "finding_audits": finding_audits,
        "move_audits": move_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_surfaces": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise DesignSlopFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unk:
        raise DesignSlopFailure("unknown_key", f"Unknown key(s) in report: {unk}")
    miss = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if miss:
        raise DesignSlopFailure("missing_report_fields", f"Evaluation report missing field(s): {miss}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DesignSlopFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "live_probe_executed"):
        if report[must_false] is not False:
            raise DesignSlopFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise DesignSlopFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise DesignSlopFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise DesignSlopFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise DesignSlopFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise DesignSlopFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["rule_catalog_count"] != RULE_CATALOG_COUNT:
        raise DesignSlopFailure("rederivation_mismatch", "rule_catalog_count disagrees with SLOP_RULES")
    if report["rule_category_counts"] != derive_rule_category_counts():
        raise DesignSlopFailure("rederivation_mismatch", "rule_category_counts disagrees with SLOP_RULES")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise DesignSlopFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise DesignSlopFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise DesignSlopFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise DesignSlopFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise DesignSlopFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise DesignSlopFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise DesignSlopFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES and report["surface"] != "unknown":
        raise DesignSlopFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise DesignSlopFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise DesignSlopFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    sa_list = report["surface_audits"]
    fa_list = report["finding_audits"]
    ma_list = report["move_audits"]
    if not all(isinstance(x, list) for x in (sa_list, fa_list, ma_list)):
        raise DesignSlopFailure("type_error", "audit collections must be lists")

    s_sc = s_un = s_pa = s_uk = s_cv = s_inc = s_msig = 0
    for sa in sa_list:
        if not isinstance(sa, Mapping) or set(sa.keys()) != REQUIRED_SURFACE_AUDIT_KEYS:
            raise DesignSlopFailure("missing_report_fields", "surface_audit missing/unknown keys")
        if sa["absence_claimable"] is not False:
            raise DesignSlopFailure("invariant_violation", "surface_audit.absence_claimable must be false")
        obs_sc = _require_strict_int(sa["observed_signal_count"], "surface_audit.observed_signal_count", lo=0, hi=len(REQUIRED_SIGNAL_KEYS))
        ms_sc = _require_strict_int(sa["missing_signal_count"], "surface_audit.missing_signal_count", lo=0, hi=len(REQUIRED_SIGNAL_KEYS))
        ms_keys = sa["missing_signal_keys"]
        if not isinstance(ms_keys, list) or not all(isinstance(k, str) and k in REQUIRED_SIGNAL_KEYS for k in ms_keys):
            raise DesignSlopFailure("type_error", "surface_audit.missing_signal_keys must be a list of valid signal keys")
        if ms_keys != sorted(set(ms_keys)) or len(ms_keys) != ms_sc:
            raise DesignSlopFailure("rederivation_mismatch", "surface_audit.missing_signal_keys disagrees with missing_signal_count")
        if sa["scan_status"] == "scanned":
            if obs_sc + ms_sc != len(REQUIRED_SIGNAL_KEYS):
                raise DesignSlopFailure("rederivation_mismatch", "scanned surface observed+missing signals must equal required signal set")
            if ms_sc > 0:
                s_inc += 1
                s_msig += ms_sc
                if sa["clean_verified"] is True:
                    raise DesignSlopFailure("rederivation_mismatch", "surface with missing signals cannot be clean_verified")
        else:
            if ms_sc != 0 or ms_keys:
                raise DesignSlopFailure("rederivation_mismatch", "non-scanned surface must report empty missing_signal_keys")
        if sa["clean_verified"] is True:
            s_cv += 1
        st = sa["scan_status"]
        if st == "scanned":
            s_sc += 1
        elif st == "unscanned":
            s_un += 1
        elif st == "partial":
            s_pa += 1
        elif st == "unknown":
            s_uk += 1
        else:
            raise DesignSlopFailure("invalid_scan_status", f"Invalid scan_status in audit: {st!r}")

    f_p0 = f_p1 = f_p2 = f_p3 = f_ap = f_der = 0
    for fa in fa_list:
        if not isinstance(fa, Mapping) or set(fa.keys()) != REQUIRED_FINDING_AUDIT_KEYS:
            raise DesignSlopFailure("missing_report_fields", "finding_audit missing/unknown keys")
        if fa["absence_claimable"] is not False:
            raise DesignSlopFailure("invariant_violation", "finding_audit.absence_claimable must be false")
        rule = RULE_BY_ID.get(fa["rule_id"])
        if rule is None:
            raise DesignSlopFailure("invalid_rule_id", f"Unknown rule_id in audit: {fa['rule_id']!r}")
        if fa["derived_severity"] != rule["base_severity"]:
            raise DesignSlopFailure("rederivation_mismatch", "finding_audit derived_severity disagrees with catalog")
        ds = fa["derived_severity"]
        if ds == "P0":
            f_p0 += 1
        elif ds == "P1":
            f_p1 += 1
        elif ds == "P2":
            f_p2 += 1
        elif ds == "P3":
            f_p3 += 1
        if fa["is_industry_anti_pattern"] is True:
            f_ap += 1
        if fa["source"] == "derived_from_signals":
            f_der += 1

    m_imp = m_reg = m_neu = 0
    for ma in ma_list:
        if not isinstance(ma, Mapping) or set(ma.keys()) != REQUIRED_MOVE_AUDIT_KEYS:
            raise DesignSlopFailure("missing_report_fields", "move_audit missing/unknown keys")
        if ma["absence_claimable"] is not False:
            raise DesignSlopFailure("invariant_violation", "move_audit.absence_claimable must be false")
        oc = ma["outcome"]
        if oc == "improved":
            m_imp += 1
        elif oc == "regressed":
            m_reg += 1
        elif oc == "neutral":
            m_neu += 1
        else:
            raise DesignSlopFailure("invalid_outcome", f"Invalid move outcome: {oc!r}")

    if denom["rule_catalog_count"] != RULE_CATALOG_COUNT:
        raise DesignSlopFailure("rederivation_mismatch", "denominator.rule_catalog_count mismatch")
    if len(sa_list) != denom["unique_surface_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "surface_audits disagrees with unique_surface_count")
    if denom["unique_surface_count"] + denom["duplicate_surface_count"] != denom["surface_record_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "surface_record_count mismatch")
    if (s_sc, s_un, s_pa, s_uk, s_inc, s_msig, s_cv) != (
        denom["scanned_surface_count"],
        denom["unscanned_surface_count"],
        denom["partial_scan_surface_count"],
        denom["unknown_scan_surface_count"],
        denom["incomplete_signal_surface_count"],
        denom["missing_signal_key_count"],
        denom["clean_verified_surface_count"],
    ):
        raise DesignSlopFailure("rederivation_mismatch", "surface summary counts disagree with surface_audits")
    if denom["empty_master_token_count"] > 1:
        raise DesignSlopFailure("rederivation_mismatch", "empty_master_token_count cannot exceed 1")
    if denom["empty_master_token_count"] == 1 and denom["master_token_count"] != 0:
        raise DesignSlopFailure("rederivation_mismatch", "empty_master_token_count=1 requires master_token_count=0")
    if denom["missing_global_context_count"] > 0 and "MASTER.md" in report["missing_global_context_kinds"]:
        if denom["master_token_count"] != 0 or denom["empty_master_token_count"] != 0:
            raise DesignSlopFailure("rederivation_mismatch", "absent MASTER.md must report zero master_token_count and empty_master_token_count")
    if len(fa_list) != denom["total_active_finding_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "finding_audits disagrees with total_active_finding_count")
    if (f_p0, f_p1, f_p2, f_p3, f_ap, f_der) != (
        denom["p0_count"],
        denom["p1_count"],
        denom["p2_count"],
        denom["p3_count"],
        denom["anti_pattern_hit_count"],
        denom["derived_signal_finding_count"],
    ):
        raise DesignSlopFailure("rederivation_mismatch", "finding summary counts disagree with finding_audits")
    if denom["unique_finding_count"] + denom["derived_signal_finding_count"] != denom["total_active_finding_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "total_active_finding_count mismatch")
    if denom["unique_finding_count"] + denom["duplicate_finding_count"] != denom["finding_record_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "finding_record_count mismatch")
    if len(ma_list) != denom["unique_move_count"]:
        raise DesignSlopFailure("rederivation_mismatch", "move_audits disagrees with unique_move_count")
    if (m_imp, m_reg, m_neu) != (
        denom["move_improved_count"],
        denom["move_regressed_count"],
        denom["move_neutral_count"],
    ):
        raise DesignSlopFailure("rederivation_mismatch", "move summary counts disagree with move_audits")
    if denom["override_conflict_count"] != len(report["override_conflicts"]):
        raise DesignSlopFailure("rederivation_mismatch", "override_conflict_count disagrees with override_conflicts")
    if denom["missing_global_context_count"] != len(report["missing_global_context_kinds"]):
        raise DesignSlopFailure("rederivation_mismatch", "missing_global_context_count mismatch")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise DesignSlopFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    leaks = _scan_report_for_unmasked_identifiers(report)
    if leaks:
        raise DesignSlopFailure("unmasked_identifier_leak", f"Unmasked identifier(s) in report: {leaks}")

    if verdict == "complete_clean_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in VALID_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["override_conflicts"]
            or report["missing_global_context_kinds"]
            or report["declared_total_surfaces"] is None
            or report["declared_total_surfaces"] <= 0
            or report["declared_total_surfaces"] != denom["unique_surface_count"]
            or denom["clean_verified_surface_count"] != denom["unique_surface_count"]
            or denom["unscanned_surface_count"] > 0
            or denom["partial_scan_surface_count"] > 0
            or denom["unknown_scan_surface_count"] > 0
            or denom["incomplete_signal_surface_count"] > 0
            or denom["missing_signal_key_count"] > 0
            or denom["empty_master_token_count"] > 0
            or denom["master_token_count"] == 0
            or denom["total_active_finding_count"] > 0
            or denom["a11y_override_widening_count"] > 0
            or denom["move_regressed_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not sa_list
        ):
            raise DesignSlopFailure("rederivation_mismatch", "complete_clean_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise DesignSlopFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_slop_gaps":
            if (
                denom["total_active_finding_count"] + denom["move_regressed_count"] + denom["override_conflict_count"] <= 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["missing_gate_count"] > 0
                or denom["missing_global_context_count"] > 0
                or denom["unscanned_surface_count"] > 0
                or denom["partial_scan_surface_count"] > 0
                or denom["unknown_scan_surface_count"] > 0
                or denom["incomplete_signal_surface_count"] > 0
                or denom["missing_signal_key_count"] > 0
                or denom["empty_master_token_count"] > 0
            ):
                raise DesignSlopFailure("rederivation_mismatch", "partial_slop_gaps invariants violated")
        if verdict == "blocked_design_violation":
            if denom["clean_verified_surface_count"] != 0 or any(sa["clean_verified"] is True for sa in sa_list):
                raise DesignSlopFailure(
                    "rederivation_mismatch", "blocked_design_violation cannot retain clean_verified surfaces"
                )


def verify_design_slop_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    contexts: Sequence[Mapping[str, Any]] | None = None,
    surfaces: Sequence[Mapping[str, Any]] | None = None,
    findings: Sequence[Mapping[str, Any]] | None = None,
    moves: Sequence[Mapping[str, Any]] | None = None,
    declared_total_surfaces: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal cross-checks, and source re-derivation when source records are supplied."""
    _verify_report_internal_consistency(report)
    if contexts is None and surfaces is None and findings is None and moves is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise DesignSlopFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }
    expected = evaluate_design_slop_audit(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        contexts=contexts,
        surfaces=surfaces,
        findings=findings,
        moves=moves,
        declared_total_surfaces=(
            declared_total_surfaces if declared_total_surfaces is not None else report["declared_total_surfaces"]
        ),
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise DesignSlopFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise DesignSlopFailure("type_error", "verify_source must be a mapping")
        v = verify_design_slop_audit(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_design_slop_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples verbatim."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"design_slop:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "dsd_run_id", str(report["run_id"]))
    _add(subj, "dsd_surface", str(report["surface"]))
    _add(subj, "dsd_verdict", str(report["verdict"]))
    _add(subj, "dsd_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "dsd_partial", str(bool(report["partial"])).lower())
    _add(subj, "dsd_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "dsd_live_probe_executed", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"dsd_{k}", str(d[k]))
    for sa in report["surface_audits"]:
        ssj = f"{subj}:surface:{sa['surface_id']}"
        _add(ssj, "dsd_scan_status", str(sa["scan_status"]))
        _add(ssj, "dsd_industry", str(sa["industry"]))
        _add(ssj, "dsd_observed_signal_count", str(sa["observed_signal_count"]))
        _add(ssj, "dsd_missing_signal_count", str(sa["missing_signal_count"]))
        _add(ssj, "dsd_finding_count", str(sa["finding_count"]))
        _add(ssj, "dsd_anti_pattern_hit_count", str(sa["anti_pattern_hit_count"]))
        _add(ssj, "dsd_a11y_widened", str(bool(sa["a11y_widened"])).lower())
        _add(ssj, "dsd_clean_verified", str(bool(sa["clean_verified"])).lower())
        _add(ssj, "dsd_surface_absence_claimable", "false")
    for fa in report["finding_audits"]:
        fsj = f"{subj}:finding:{fa['finding_id']}"
        _add(fsj, "dsd_rule_id", str(fa["rule_id"]))
        _add(fsj, "dsd_derived_severity", str(fa["derived_severity"]))
        _add(fsj, "dsd_category", str(fa["category"]))
        _add(fsj, "dsd_finding_source", str(fa["source"]))
        _add(fsj, "dsd_finding_absence_claimable", "false")
    for ma in report["move_audits"]:
        msj = f"{subj}:move:{ma['move_id']}"
        _add(msj, "dsd_move_kind", str(ma["move_kind"]))
        _add(msj, "dsd_move_outcome", str(ma["outcome"]))
        _add(msj, "dsd_finding_count_delta", str(ma["finding_count_delta"]))
        _add(msj, "dsd_severity_score_delta", str(ma["severity_score_delta"]))
        _add(msj, "dsd_move_absence_claimable", "false")
    for oc in report["override_conflicts"]:
        _add(subj, "dsd_override_conflict", str(oc))
    for r in report["refusals"]:
        _add(subj, "dsd_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "dsd_contradiction", str(c))
    _add(subj, "dsd_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "dsd_export_verification", export_verification)
    _add(subj, "dsd_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _base_projection(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "promotion_eligible": report["promotion_eligible"],
        "is_stale": report["is_stale"],
        "rule_catalog_count": report["rule_catalog_count"],
        "override_conflicts": list(report["override_conflicts"]),
        "surface_audits": list(report["surface_audits"]),
        "finding_audits": list(report["finding_audits"]),
        "move_audits": list(report["move_audits"]),
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="portal_hub", verify_source=verify_source)
    proj["promotion_gate_passed"] = report["verdict"] == "complete_clean_verified" and report["promotion_eligible"]
    proj["has_design_block"] = report["verdict"] == "blocked_design_violation"
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="model_gateway", verify_source=verify_source)
    proj["safe_to_claim_clean"] = report["verdict"] == "complete_clean_verified" and not report["claim_blocked"]
    proj["must_disclose_slop_or_overrides"] = (
        report["denominator"]["total_active_finding_count"] > 0
        or report["denominator"]["override_conflict_count"] > 0
        or report["denominator"]["a11y_override_widening_count"] > 0
        or report["denominator"]["unscanned_surface_count"] > 0
        or report["denominator"]["move_regressed_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["p0_count"] = report["denominator"]["p0_count"]
    proj["p1_count"] = report["denominator"]["p1_count"]
    proj["a11y_override_widening_count"] = report["denominator"]["a11y_override_widening_count"]
    proj["override_conflict_count"] = report["denominator"]["override_conflict_count"]
    proj["unscanned_surface_count"] = report["denominator"]["unscanned_surface_count"]
    proj["anti_pattern_unscanned_surface_count"] = report["denominator"]["anti_pattern_unscanned_surface_count"]
    proj["move_regressed_count"] = report["denominator"]["move_regressed_count"]
    return proj
