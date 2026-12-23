# Checkbox

## Anatomy
- Native `<input type="checkbox">` paired with an explicit `<label for="...">`.
- Supports `checked`, `unchecked`, and `indeterminate` (`aria-checked="mixed"`).

## Keyboard
- `Space`: Toggle checked state.
- `Tab` / `Shift+Tab`: Enter and leave checkbox controls naturally.

## Touch Targets & Reduced Motion
- Expand the clickable hit area via the label wrapper to at least 24x24px (44x44px recommended on touch).
- Checkmark draw animations must fall back instantly under `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not use checkboxes for immediate system settings where a switch is clearer.
- Never rely on color alone to distinguish checked vs indeterminate states.
