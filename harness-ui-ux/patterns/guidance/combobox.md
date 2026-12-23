# Combobox

## Anatomy
- Text `<input role="combobox">` with `aria-expanded`, `aria-controls`, `aria-autocomplete`, and `aria-activedescendant`.
- Popup container with `role="listbox"` containing `role="option"` children with stable IDs.

## Keyboard
- `ArrowDown` / `ArrowUp`: Open popup and move active option highlight.
- `Enter`: Commit active option and close popup.
- `Escape`: Dismiss popup without losing typed text (or clear per product spec).
- `Home` / `End`: Jump to first / last option when navigating list.

## Touch Targets & Reduced Motion
- Input and option rows should be at least 44px tall (hard floor 24px).
- Popup open/close motion must respect `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not steal DOM focus from the input when moving through options; use `aria-activedescendant`.
- Announce filtered result count changes via a polite live region.
