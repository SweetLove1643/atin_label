# P3-1: model management API on the AI engine

Read `docs/04-quan-ly-model.md` sections 4.1 and 4.5. Scope: `model-hub/`. Implement with tests for every failure case in the phase exit list: damaged file, duplicate name, `../`, interrupted upload, two simultaneous registrations, deleting a model in use.

`.pt` files can run code when loaded: inspect them in a short-lived subprocess with a timeout and memory limit, so a bad file cannot take the service down. State in the README that only trusted files may be uploaded.

Acceptance: `python -m pytest -q` in `model-hub` passes.
