# Tabs

## Anatomy
- Container with `role="tablist"` and accessible label.
- Peer buttons with `role="tab"`, `aria-selected`, `aria-controls`, and roving `tabindex` (`0` on active, `-1` on others).
- Associated content panels with `role="tabpanel"` and `aria-labelledby`.

## Keyboard
- `ArrowLeft` / `ArrowRight`: Move between tabs (adapt to vertical orientation with `ArrowUp`/`ArrowDown`).
- `Home` / `End`: Jump to first / last tab.
- `Enter` / `Space`: Activate focused tab (manual activation mode).

## Touch Targets & Reduced Motion
- Tab buttons should be at least 44px tall (hard floor 24px).
- Active underline indicator slide transitions must respect `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not nest tablists deeply where keyboard context becomes ambiguous.
- Keep inactive panels hidden via `hidden` so focus never lands inside invisible content.
