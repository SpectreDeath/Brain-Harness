# Listbox

## Anatomy
- Container with `role="listbox"` and accessible label (`aria-label` or `aria-labelledby`).
- Child items with `role="option"` and `aria-selected="true|false"`.
- Optional `aria-multiselectable="true"` for multi-select lists.

## Keyboard
- `ArrowDown` / `ArrowUp`: Move active option using roving `tabindex` or `aria-activedescendant`.
- `Home` / `End`: Jump to first / last option.
- `Enter` / `Space`: Select or toggle active option.

## Touch Targets & Reduced Motion
- Option rows should target 36-44px height (hard floor 24px).
- Active highlight transitions must fall back instantaneously under `prefers-reduced-motion: reduce`.

## Pitfalls
- Do not put unrelated interactive buttons inside `role="option"`.
- Keep scroll-into-view smooth only when reduced motion is not requested.
