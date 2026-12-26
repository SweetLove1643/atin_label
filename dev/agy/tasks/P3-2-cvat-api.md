# P3-2: model management API in the app

Read `docs/04-quan-ly-model.md` sections 4.2 and 4.7. Administrators manage models; others only list and use them. Stream uploads. Validate every proxied path parameter against the engine's name rules.

Presets are a new model in `lambda_manager` (first migration of that app, or a sensible existing app; explain) with project-level permissions: project members read, those who can edit the project write.

Acceptance: `manage.py test cvat.apps.lambda_manager` passes, with tests for admin, normal user, and anonymous on each endpoint; `opa test` passes for changed rules; `makemigrations --check` is clean.
