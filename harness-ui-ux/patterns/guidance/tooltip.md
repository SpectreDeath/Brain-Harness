# Tooltip

## Anatomy
- Non-interactive hint container with `role="tooltip"` linked from the trigger via `aria-describedby`.
- Appears on both pointer hover and keyboard focus.

## Keyboard
- `Escape`: Dismiss visible tooltip without moving focus.
- Do not place focusable elements inside a tooltip.

## Touch Targets & Reduced Motion
- Ensure the underlying trigger control meets at least 24x24px (44x44px preferred).
- Fade/scale delays must fall back instantaneously under `prefers-reduced-motion: reduce`.

## Pitfalls
- Never hide essential instructions or form constraints solely inside tooltips.
- Allow users to move pointer onto the tooltip without it vanishing (WCAG 1.4.13).
