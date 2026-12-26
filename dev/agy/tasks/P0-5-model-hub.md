# P0-5: small Model Hub fixes

Read `docs/01-nen-tang.md` section 0.5. Scope: `model-hub/` only.

1. Preload: a model name that is not registered must log exactly one warning line and must not stop startup or log a traceback.
2. `.env.example`: leave `MODEL_HUB_PRELOAD_MODELS` empty, with a comment showing the format. Do not read or edit `.env`.
3. Do not log successful `GET /health` requests. Failed ones, and every other request, are still logged.
4. `tests/test_registry.py::test_read_existing_production_registry` and `tests/test_remove_model.py::test_run_remove_model_by_absolute_path_from_outside_cwd` depend on the real `registry/models.json`. Make them use a registry created in `tmp_path`. Do not weaken what they check, and do not modify `registry/models.json`.

Add tests for 1 and 3.

Acceptance: from `model-hub`, `python -m pytest -q` has no failures.
