# Accordion

## Anatomy
- Container wrapping a sequence of disclosure items.
- Header heading (`h2`-`h4`) containing a native `button` trigger with `aria-expanded` and `aria-controls`.
- Associated region/panel with `id` matching `aria-controls` and `aria-labelledby`.

## Keyboard
- `Enter` / `Space`: Toggle expansion of the focused header panel.
- `ArrowDown` / `ArrowUp`: Move focus between accordion headers (optional but recommended).
- `Home` / `End`: Move focus to first / last header.

## Touch Targets & Reduced Motion
- Header triggers must be at least 44x44px (hard floor 24x24px per WCAG 2.5.8).
- Collapse/expand height transitions must respect `prefers-reduced-motion: reduce` by switching instantaneously.

## Pitfalls
- Never make the heading itself clickable without a semantic `button`.
- Do not hide focusable controls inside collapsed panels without `hidden` or `inert`.
