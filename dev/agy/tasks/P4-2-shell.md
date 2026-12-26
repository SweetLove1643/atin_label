# P4-2: application shell and theme

Read `docs/05-giao-dien-va-thong-ke.md` sections 5.1 and 5.4 introduction. Build the collapsible left navigation, breadcrumbs, one theme definition with light and dark modes through the Ant Design theme API, and the "My work" home page. The choice of theme is remembered and defaults to the system setting.

- Replace hard-coded colours in SCSS used by the changed pages with CSS variables generated from the theme. The annotation canvas background and object colours must not change.
- Keep every existing route and its URL. The annotation page keeps its own full-screen layout.
- Works at 1366x768 without horizontal scrolling. Keyboard focus is visible.

Acceptance: type check, lint and UI build pass (node container described in P1-3).

## Startup (measured in a real browser)

Opening `/tasks` takes 5.4 s when the AI engine is off, of which 4.0 s is spent waiting for `HEAD /api/lambda/functions` before the page is rendered (`cvat-app.tsx`). Fix:

- The app must render and load page data without waiting for the AI engine check, the plugin list, invitations, requests or annotation formats. Only authentication and what a page itself needs may block it. Pages that need a late value show their own loading state. The Models entry appears when the check finishes.
- Remove the `user-agreements` call and its state: the backend has no such endpoint, so every page load logs a 404.
- `GET /api/users/self` is called twice per load and `GET /api/schema/` (about 350 ms) blocks rendering; load each once and do not block on the schema.
- Do not load fonts from fonts.googleapis.com: the app must work without internet access. Bundle the font or use the system font stack.

Acceptance addition: list the requests that still happen before the first page content is shown.
