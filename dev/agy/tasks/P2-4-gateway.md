# P2-4: call the AI engine directly, remove Nuclio

Read `docs/03-autolabel-nhanh-va-an-toan.md` section 3.4. Depends on P2-3 (`GET /v1/functions`).

- `cvat/apps/lambda_manager/gateways.py` with `AIEngineGateway`. Settings `AI_ENGINE_URL`, `AI_ENGINE_API_KEY`, timeouts. The key never appears in logs, errors or API responses.
- Keep `/api/lambda/...` request and response formats, and roi, mapping and attribute handling.
- Then remove Nuclio: settings, `components/serverless`, `serverless/`, `nuctl` references, `model-hub/adapters/cvat` parts that only serve Nuclio and their deploy scripts and tests. Keep a compatible value for `ModelProviders` in the UI.
- Add a CPU `ai_engine` service to `docker-compose.dev-local.yml` (profile `ai`, `mem_limit` 2g, no published port) and a GPU one to `docker-compose.yml`.
- The model registry must survive replacing the container. Today it is `/app/registry/models.json` inside the image, so an update loses every added model. Add `MODEL_HUB_REGISTRY_FILE` (default unchanged) and set it to a path in the persistent `ai_engine` data volume in both compose files, on a directory mount because the file is replaced atomically. Create it when missing. Test it.
- Give the engine the network alias `ai-engine` and use that host name (no underscore) in `AI_ENGINE_URL`.

Acceptance: `manage.py test cvat.apps.lambda_manager` passes; `git grep -il nuclio` is empty or every hit is explained; both compose files validate.
