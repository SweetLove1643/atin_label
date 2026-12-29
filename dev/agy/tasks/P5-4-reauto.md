# P5-4: re-run auto annotation on an image

Read all of `docs/06-editor.md` part 6.1, 6.2 and 6.4. This is the most important feature of the product. Depends on P5-3 and P3-2 (presets).

- The merge rule is a pure function in `cvat-core` (inputs: existing objects, new results, mode, selected labels, region; output: objects to add and to remove), fully unit tested with manual, auto, semi-auto and file sources, tracks, tags, hidden and locked objects. Locked objects are never removed.
- Preview results are drawn dashed, are not part of the saved data, and cannot be saved by autosave.
- Accept is exactly one undo step. Leaving the frame, switching workspace or a newer request discards the preview; a late response never lands on the wrong frame.
- The same modes for "from this image to image N" through the background request, with the backend applying the same rule. Share test cases between both implementations through one JSON file.
- Shortcuts are registered in the existing shortcut system and must not collide.

Acceptance: unit tests, type check, lint and UI build pass; backend tests pass.

Added 2026-12-27:
- Undo button for a whole autolabel run on a task or job, using `GET /api/lambda/snapshots` and `POST /api/lambda/snapshots/<id>/restore` (P5-3): list of runs, warning when annotations changed since the run, confirmation, reload of the annotations after a restore. Refuse while the editor has unsaved changes.
- The single frame path in `tools-control.tsx` drops `shape.score` and `element.score`: keep them.
