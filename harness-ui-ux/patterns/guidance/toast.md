# Toast

## Anatomy
- Non-blocking notification region using `role="status"` / `aria-live="polite"` (or `role="alert"` only for urgent errors).
- Concise message, optional single undo action, and explicit dismiss button.

## Keyboard
- `Escape`: Dismiss the focused or most recent dismissible toast.
- Never steal focus when a toast appears.

## Touch Targets & Reduced Motion
- Dismiss and action controls must be at least 36-44px (hard floor 24px).
- Slide/fade transitions must respect `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not auto-dismiss critical errors or multi-step instructions quickly.
- Pause auto-dismiss timers on hover and keyboard focus.
