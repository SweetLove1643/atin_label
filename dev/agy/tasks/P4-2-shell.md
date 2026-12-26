# P4-2: application shell and theme

Read `docs/05-giao-dien-va-thong-ke.md` sections 5.1 and 5.4 introduction. Build the collapsible left navigation, breadcrumbs, one theme definition with light and dark modes through the Ant Design theme API, and the "My work" home page. The choice of theme is remembered and defaults to the system setting.

- Replace hard-coded colours in SCSS used by the changed pages with CSS variables generated from the theme. The annotation canvas background and object colours must not change.
- Keep every existing route and its URL. The annotation page keeps its own full-screen layout.
- Works at 1366x768 without horizontal scrolling. Keyboard focus is visible.

Acceptance: type check, lint and UI build pass (node container described in P1-3).
