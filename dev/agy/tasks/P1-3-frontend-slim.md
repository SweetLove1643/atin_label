# P1-3: remove unused frontend features

Read `docs/02-tach-app-va-tinh-gon.md` section 2.4.

Remove from `cvat-ui` and `cvat-core`: webhooks, consensus, quality control pages and settings, analytics pages, GitHub star prompt, promotional e-mail consent. Include routes, menu items, actions, reducers, selectors, notification keys, config strings, styles, API client classes, and tests.

- Keep the reviewer's issues and comments. In `review-reducer.ts`, `issues-aggregator.tsx`, `canvas-wrapper.tsx`, `issues-list.tsx` and `object-item-details.tsx` remove only the quality conflict parts.
- Keep Ground Truth jobs, validation modes in the create task form, replica jobs, `ChunkQuality` and `image_quality`.
- `cvat-core/src/annotations.ts`, `session*.ts` and `annotations-objects/utils.ts` need careful partial edits. `Source.CONSENSUS` stays.
- Remove packages that nothing imports any more from `package.json`, only if `yarn.lock` can be updated consistently; otherwise list them.

Node.js is not installed on the host. Use the `node:lts-slim` container with a named volume `atinlabel_dev_node_modules` for dependencies (`docker run --rm -m 4g ...`).

Acceptance: type check and lint of the changed packages pass, and `yarn run build:cvat-ui` succeeds in that container. Paste the last lines.
