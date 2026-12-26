# P4-3: statistics on project, task and job

Read `docs/05-giao-dien-va-thong-ke.md` sections 5.2, 5.4 and 5.5. Depends on P4-1 and P4-2.

- Statistic cards, a Statistics tab, and progress bars in lists. Charts use the existing `chart.js`, loaded only when the tab opens. Each chart has a table view and CSV export (escape cells that start with `=`, `+`, `-`, `@`).
- Label colours match the project's label colours. Every number shows its definition in a tooltip.
- The job drawer replaces the old statistics modal. With unsaved changes it uses client-side numbers and says so. Clicking a label filters frames containing it.
- Loading, empty, error and "calculated at" states.

Acceptance: type check, lint and UI build pass.
