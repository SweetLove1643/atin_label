# P1-1: own identity

Read `docs/02-tach-app-va-tinh-gon.md` sections 2.1 and 2.2. The app is called "ATIN Label" and runs on the same host as an existing CVAT, on another port. Browsers share cookies between ports, so every cookie name must differ.

1. Cookies: session `atinlabel_sessionid`, CSRF `atinlabel_csrftoken`, and `atinlabel_sessionfresh`. Define the names once in `cvat/settings/base.py`; `iam/middleware.py`, `iam/schema.py` and tests read them from settings. Update `cvat-core/src/axios-config.ts` and `cvat/schema.yml`. The header stays `X-CSRFToken`. Search the whole repository, including nginx config, for other uses.
2. `cvat-sdk/cvat_sdk/core/client.py`: must log in to both this app and an original CVAT server. Detect which cookie names the server set; do not hardcode one pair.
3. Browser storage keys are per origin, including the port; leave them alone.
4. Branding: one module `cvat-ui/src/branding.ts` with name, tagline and links. Use it for the page title, header, login pages, About, and user-visible sentences that say "CVAT" about this product. Keep "CVAT" in export format names, the Python SDK and CLI names, and `ModelProviders.CVAT`. A simple text-based SVG logo is fine, readable on light and dark.
5. About dialog: state "Based on CVAT, MIT License" with the copyright holders. Keep all licence headers and `LICENSE`.
6. Do not rename packages, folders, database tables or internal identifiers.

Acceptance: `python -m compileall -q cvat/settings cvat/apps/iam cvat-sdk/cvat_sdk/core`; `git grep -nE "['\"](sessionid|csrftoken|sessionfresh)['\"]"` returns only the SDK detection code and tests for it; list every remaining visible "CVAT" string you kept and why.
