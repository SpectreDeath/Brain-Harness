# Switch

## Anatomy
- Native button or checkbox with `role="switch"` and `aria-checked="true|false"`.
- Visible label communicating the setting name; optional explicit On/Off text state.

## Keyboard
- `Space` / `Enter`: Toggle switch state immediately.

## Touch Targets & Reduced Motion
- Provide at least a 44x44px clickable target (hard floor 24x24px).
- Thumb sliding transitions must respect `prefers-reduced-motion: reduce` and switch immediately.

## Pitfalls
- Do not combine `role="switch"` with `aria-checked="mixed"`.
- Avoid requiring a separate Save button for switch controls unless clearly signaled.
