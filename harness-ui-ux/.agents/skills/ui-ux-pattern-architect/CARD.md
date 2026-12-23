```ascii
┌──────────────────────────────────────────────────────────────────────┐
│ SKILL: ui-ux-pattern-architect                                       │
│ Category: ui_ux_design_systems                                       │
│ Version: 1.0.0                                                       │
│ Invocation: /ui-ux-pattern-architect                                 │
│ Triggers: "ui pattern", "touch target", "keyboard", "reduced motion",│
│           "design tokens", "component inventory"                     │
│ Requires: none (self-contained)                                      │
│ Target: Pattern guidance lookup, a11y gates & declared-root inventory│
└──────────────────────────────────────────────────────────────────────┘
```

# UI/UX Pattern Architect — Companion Summary Card

## Pipeline Stages

| Stage | Operation | Output Model |
| --- | --- | --- |
| **1. Pattern Lookup** | `load_pattern_index()` / `lookup_pattern()` | Inert validated JSON index + markdown guidance |
| **2. Accessibility Gates** | `run_a11y_gates()` | `ev:<sha256>` gate verdict (`touch_targets`, `keyboard`, `reduced_motion`) |
| **3. Declared-Root Inventory** | `inventory_declared_roots()` | Read-only in-place design tokens & components with `sha256:<hex>` digests |
| **4. Bundle & KG Export** | `run_pipeline()` / `export_kg_triples()` | `uiuxb:<sha256>` bundle + `uiux_core.kg_triples/1` |

## Mandatory Invariants Checklist

- [ ] **Pure Stdlib Only**: Zero third-party or `harness.*` imports in `uiux_core` or `ui_ux_cli.py`.
- [ ] **Data Never Executed**: `patterns/index.json` is parsed strictly with `json.loads` and validated; disallowed executable keys are rejected.
- [ ] **Failing A11y Gates**: `check-a11y --gate` exits non-zero on touch-target, keyboard, or reduced-motion violations.
- [ ] **In-Place Declared Roots**: Never copy, mutate, or follow escaping symlinks outside declared roots.
