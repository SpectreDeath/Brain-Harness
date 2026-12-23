# harness-ui-ux Operational Context

## Boundaries & Contracts
- **Zero New Dependencies:** Pure Python stdlib across `_tools/uiux_core/` and `ui_ux_cli.py`.
- **Inert Pattern Index:** `patterns/index.json` (`uiux_core.pattern_index/1`) is validated strictly with `json.loads`; disallowed keys (`eval`, `exec`, `script`, `code`, `command`, `cmd`, `handler`, `__proto__`, `constructor`) and path escapes are rejected.
- **Accessibility Gates:**
  - `touch_targets`: 24x24px AA floor (`--strict` enforces 44x44px).
  - `keyboard`: focusability, no positive `tabindex`, `Enter`/`Space` for clickable non-native controls, `focus-visible`, Escape exit for modals/dialogs, arrow-key navigation for composite widgets.
  - `reduced_motion`: rejects unguarded non-essential motion, infinite unguarded animations, and flashing > 3Hz.
- **Declared-Root Inventory:** Read-only in-place scan under explicit `declared_roots` entries with realpath confinement, symlink-escape rejection, file/byte budgets, and secret-name redaction.
- **Interchange Ports:** Requires `json/any`; provides `pipeline_report/1`, `envelope/1`, `bundle/2` (`uiuxb:<sha256>`), and `kg_triples/1`.
