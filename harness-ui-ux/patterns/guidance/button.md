# Button

## Anatomy
- Prefer native `<button type="button|submit|reset">`.
- Accessible name via visible label text or `aria-label` (for icon-only controls).
- Explicit states: `default`, `hover`, `focus-visible`, `active`, `disabled`, `aria-busy` (when loading).

## Keyboard
- `Enter` / `Space`: Activate button action.
- Keep `disabled` buttons clear in contrast or use `aria-disabled="true"` when focusability is required for explanation.

## Touch Targets & Reduced Motion
- Minimum 44x44px for primary actions; hard floor 24x24px.
- Press feedback transitions must honor `prefers-reduced-motion: reduce`.

## Pitfalls
- Avoid `<div onclick>` without `role="button"`, `tabindex="0"`, and key handlers.
- Never swap navigation links for buttons; use `<a>` for route changes.
