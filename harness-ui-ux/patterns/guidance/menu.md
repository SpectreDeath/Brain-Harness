# Menu

## Anatomy
- Trigger button with `aria-haspopup="menu"`, `aria-expanded`, and `aria-controls`.
- Popup container with `role="menu"` holding `role="menuitem"`, `menuitemcheckbox`, or `menuitemradio` children.

## Keyboard
- `ArrowDown` / `ArrowUp`: Move focus through enabled menu items wrapping or clamping consistently.
- `Enter` / `Space`: Invoke focused command and close menu.
- `Escape`: Close menu and return focus to trigger.
- `Home` / `End`: Jump to first / last enabled item.

## Touch Targets & Reduced Motion
- Menu items should be at least 36-44px tall (hard floor 24px).
- Open/close slide or fade transitions must respect `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not use `role="menu"` for standard site navigation links.
- Do not trap `Tab` inside a menu; Tab closes the menu and continues normal focus order.
