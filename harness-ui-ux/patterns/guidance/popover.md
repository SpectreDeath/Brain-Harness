# Popover

## Anatomy
- Trigger button with `aria-expanded` and `aria-controls`.
- Non-modal anchored surface (`popover="auto"` or `role="dialog"` without `aria-modal="true"`) with accessible name.

## Keyboard
- `Escape`: Dismiss popover and return focus to trigger.
- `Tab` / `Shift+Tab`: Navigate interactive controls inside the popover and exit naturally.

## Touch Targets & Reduced Motion
- Trigger and internal controls must meet 36-44px preferred target (hard floor 24px).
- Entrance/exit motion must honor `prefers-reduced-motion: reduce`.

## Pitfalls
- Keep popovers anchored inside viewport bounds with collision flipping.
- Use a modal dialog instead of a popover for destructive confirmations.
