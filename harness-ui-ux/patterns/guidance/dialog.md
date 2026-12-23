# Dialog

## Anatomy
- Modal surface with `role="dialog"`, `aria-modal="true"`, `aria-labelledby`, and optional `aria-describedby`.
- Distinct backdrop, heading, body content, and explicit close control.

## Keyboard
- Move focus to the first safe interactive control (or heading) on open.
- Trap `Tab` and `Shift+Tab` inside the modal while open.
- `Escape`: Always close the dialog (unless blocking mandatory data loss confirmation with explicit Cancel/Confirm controls).
- Restore focus to the invoking trigger on close.

## Touch Targets & Reduced Motion
- Close and footer action buttons must meet 44x44px (hard floor 24x24px).
- Backdrop fade and panel scale animations must honor `prefers-reduced-motion: reduce`.

## Pitfalls
- Never create a keyboard trap without a clear close button and `Escape` handler.
- Prevent background scroll and mark background content `inert`.
