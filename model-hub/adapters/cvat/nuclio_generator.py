"""Generate lightweight stdlib-only CVAT Nuclio proxy bundles per registered model."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from adapters.cvat.converter import resolve_output_type
from service.config import (
    DEFAULT_CVAT_NETWORK,
    DEFAULT_NUCLIO_BASE_IMAGE,
    DEFAULT_NUCLIO_MAX_BODY_BYTES,
    DEFAULT_NUCLIO_MAX_WORKERS,
    DEFAULT_NUCLIO_PROJECT,
    DEFAULT_NUCLIO_RUNTIME,
    DEFAULT_NUCLIO_TIMEOUT,
)


def slugify_nuclio_name(model_name: str, prefix: str = "mh") -> str:
    """Convert a Model Hub name into an RFC-1123 compliant Nuclio function name."""
    raw = model_name.strip().lower()
    cleaned = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")
    if prefix:
        prefix_clean = re.sub(r"[^a-z0-9-]+", "-", prefix.strip().lower()).strip("-")
        base = f"{prefix_clean}-{cleaned}" if cleaned else prefix_clean
    else:
        base = cleaned or "model"

    if not base[0].isalpha():
        base = f"m-{base}"

    if len(base) <= 63 and base == f"{prefix}-{raw}" if prefix else base == raw:
        return base.strip("-")

    if len(base) > 63:
        digest = hashlib.sha1(model_name.encode("utf-8")).hexdigest()[:6]
        head = base[: 63 - 7].rstrip("-")
        return f"{head}-{digest}"

    return base.rstrip("-") or "mh-model"


def build_cvat_spec(
    model_info: dict[str, Any],
    *,
    output_type: str = "auto",
) -> list[dict[str, Any]]:
    """Build CVAT serverless label spec from model metadata."""
    shape_type = resolve_output_type(model_info.get("task", "detection"), output_type)
    labels = dict(model_info.get("labels") or {})

    def _sort_key(item: tuple[str, str]) -> tuple[int, Any]:
        k = item[0]
        return (0, int(k)) if str(k).isdigit() else (1, str(k))

    spec: list[dict[str, Any]] = []
    for idx, (raw_id, label_name) in enumerate(sorted(labels.items(), key=_sort_key)):
        id_val = int(raw_id) if str(raw_id).isdigit() else idx
        spec.append(
            {
                "id": id_val,
                "name": str(label_name),
                "type": shape_type,
            }
        )
    return spec


def _yaml_single_quote(value: str) -> str:
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def render_function_yaml(
    model_info: dict[str, Any],
    *,
    hub_url: str,
    api_key: str = "",
    timeout_sec: int = DEFAULT_NUCLIO_TIMEOUT,
    output_type: str = "auto",
    network: str = DEFAULT_CVAT_NETWORK,
    namespace: str = DEFAULT_NUCLIO_PROJECT,
    runtime: str = DEFAULT_NUCLIO_RUNTIME,
    base_image: str = DEFAULT_NUCLIO_BASE_IMAGE,
    max_request_body_size: int = DEFAULT_NUCLIO_MAX_BODY_BYTES,
    max_workers: int = DEFAULT_NUCLIO_MAX_WORKERS,
    slug_prefix: str = "mh",
) -> str:
    """Render deterministic Nuclio function.yaml without requiring PyYAML."""
    model_name = str(model_info["name"])
    slug = slugify_nuclio_name(model_name, prefix=slug_prefix)
    display_name = str(model_info.get("display_name") or model_name)
    resolved_output_type = resolve_output_type(model_info.get("task", "detection"), output_type)
    spec_items = build_cvat_spec(model_info, output_type=resolved_output_type)
    spec_json = json.dumps(spec_items, indent=2, ensure_ascii=False)
    indented_spec = "\n".join(f"      {line}" for line in spec_json.splitlines())
    image_name = f"cvat.modelhub.{slug}"
    description = str(
        model_info.get("description")
        or f"Model Hub proxy for {model_name} ({model_info.get('framework')}/{model_info.get('task')})"
    )

    lines = [
        "metadata:",
        f"  name: {_yaml_single_quote(slug)}",
        f"  namespace: {_yaml_single_quote(namespace)}",
        "  annotations:",
        f"    name: {_yaml_single_quote(display_name)}",
        "    type: 'detector'",
        f"    framework: {_yaml_single_quote(str(model_info.get('framework', 'ultralytics')))}",
        "    spec: |",
        indented_spec,
        "spec:",
        f"  description: {_yaml_single_quote(description)}",
        f"  runtime: {_yaml_single_quote(runtime)}",
        "  handler: 'main:handler'",
        f"  eventTimeout: '{int(timeout_sec)}s'",
        "  env:",
        "    - name: MODEL_HUB_URL",
        f"      value: {_yaml_single_quote(hub_url.rstrip('/'))}",
        "    - name: MODEL_HUB_MODEL",
        f"      value: {_yaml_single_quote(model_name)}",
        "    - name: MODEL_HUB_OUTPUT_TYPE",
        f"      value: {_yaml_single_quote(resolved_output_type)}",
        "    - name: MODEL_HUB_TIMEOUT",
        f"      value: '{int(timeout_sec)}'",
        "    - name: MODEL_HUB_API_KEY",
        f"      value: {_yaml_single_quote(api_key)}",
        "  build:",
        f"    image: {_yaml_single_quote(image_name)}",
        f"    baseImage: {_yaml_single_quote(base_image)}",
        "  triggers:",
        "    myHttpTrigger:",
        "      numWorkers: " + str(int(max_workers)),
        "      kind: 'http'",
        "      workerAvailabilityTimeoutMilliseconds: 10000",
        "      attributes:",
        f"        maxRequestBodySize: {int(max_request_body_size)}",
        "  platform:",
        "    attributes:",
        "      restartPolicy:",
        "        name: 'always'",
        "        maximumRetryCount: 3",
    ]
    if network:
        lines.append(f"      network: {_yaml_single_quote(network)}")
    return "\n".join(lines) + "\n"


def render_main_py() -> str:
    """Return a pure-stdlib Nuclio handler forwarding frames to Model Hub FastAPI."""
    return '''"""Stdlib-only CVAT Nuclio proxy forwarding requests to the Model Hub server."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _parse_body(raw_body):
    if isinstance(raw_body, dict):
        return raw_body
    if isinstance(raw_body, (bytes, bytearray)):
        text = raw_body.decode("utf-8")
    elif isinstance(raw_body, str):
        text = raw_body
    else:
        raise ValueError(f"Unsupported event body type: {type(raw_body).__name__}")
    return json.loads(text)


def init_context(context):
    context.user_data.hub_url = os.environ["MODEL_HUB_URL"].rstrip("/")
    context.user_data.model_name = os.environ["MODEL_HUB_MODEL"]
    context.user_data.output_type = os.environ.get("MODEL_HUB_OUTPUT_TYPE", "auto")
    context.user_data.timeout = float(os.environ.get("MODEL_HUB_TIMEOUT", "120"))
    context.user_data.api_key = os.environ.get("MODEL_HUB_API_KEY", "")
    context.logger.info(
        f"Initialized Model Hub proxy for '{context.user_data.model_name}' -> {context.user_data.hub_url} "
        f"(output_type={context.user_data.output_type}, timeout={context.user_data.timeout}s)"
    )


def handler(context, event):
    t0 = time.perf_counter()
    try:
        data = _parse_body(event.body)
    except Exception as exc:
        context.logger.error(f"Invalid request body from CVAT: {exc}")
        return context.Response(
            body=json.dumps({"error": f"Invalid request body: {exc}"}),
            headers={},
            content_type="application/json",
            status_code=400,
        )

    image_b64 = data.get("image")
    if not image_b64:
        context.logger.error(f"Missing 'image' field in request payload (keys={list(data.keys())})")
        return context.Response(
            body=json.dumps({"error": "Missing 'image' field in request payload"}),
            headers={},
            content_type="application/json",
            status_code=400,
        )

    payload = {
        "image": image_b64,
        "format": "cvat",
        "output_type": getattr(context.user_data, "output_type", "auto"),
    }
    raw_threshold = data.get("threshold")
    if raw_threshold not in (None, ""):
        try:
            payload["threshold"] = float(raw_threshold)
        except (TypeError, ValueError) as exc:
            context.logger.error(f"Invalid threshold={raw_threshold!r}: {exc}")
            return context.Response(
                body=json.dumps({"error": f"Invalid threshold value: {raw_threshold!r}"}),
                headers={},
                content_type="application/json",
                status_code=400,
            )

    model_slug = urllib.parse.quote(context.user_data.model_name, safe="")
    target_url = f"{context.user_data.hub_url}/v1/models/{model_slug}/predict"
    headers = {"Content-Type": "application/json"}
    api_key = getattr(context.user_data, "api_key", "")
    if api_key:
        headers["X-API-Key"] = api_key

    context.logger.info(
        f"Forwarding predict request to {target_url} (image_b64_len={len(image_b64)}, "
        f"threshold={payload.get('threshold')}, keys={list(data.keys())})"
    )

    req = urllib.request.Request(
        target_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with _HTTP_OPENER.open(req, timeout=context.user_data.timeout) as resp:
            resp_body = resp.read().decode("utf-8")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            req_id = "-"
            if hasattr(resp, "headers") and resp.headers is not None:
                req_id = resp.headers.get("X-Request-ID", "-")
            det_count = "?"
            try:
                parsed = json.loads(resp_body)
                if isinstance(parsed, list):
                    det_count = len(parsed)
            except Exception:
                pass
            context.logger.info(
                f"Model Hub OK status={resp.status} req_id={req_id} detections={det_count} elapsed={elapsed_ms:.1f}ms"
            )
            return context.Response(
                body=resp_body,
                headers={},
                content_type="application/json",
                status_code=resp.status,
            )
    except urllib.error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        err_text = exc.read().decode("utf-8", errors="replace")[:500]
        context.logger.error(
            f"Model Hub HTTPError code={exc.code} url={target_url} elapsed={elapsed_ms:.1f}ms body={err_text}"
        )
        return context.Response(
            body=json.dumps({"error": f"Model Hub HTTP {exc.code}: {err_text}"}),
            headers={},
            content_type="application/json",
            status_code=exc.code if 400 <= exc.code < 500 else 502,
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        context.logger.error(
            f"Model Hub request failed url={target_url} elapsed={elapsed_ms:.1f}ms error={exc!r}"
        )
        return context.Response(
            body=json.dumps({"error": f"Model Hub unreachable ({target_url}): {exc}"}),
            headers={},
            content_type="application/json",
            status_code=502,
        )
'''


def generate_nuclio_bundle(
    model_info: dict[str, Any],
    output_root: Path | str,
    *,
    hub_url: str,
    api_key: str = "",
    timeout_sec: int = DEFAULT_NUCLIO_TIMEOUT,
    output_type: str = "auto",
    network: str = DEFAULT_CVAT_NETWORK,
    namespace: str = DEFAULT_NUCLIO_PROJECT,
    runtime: str = DEFAULT_NUCLIO_RUNTIME,
    base_image: str = DEFAULT_NUCLIO_BASE_IMAGE,
    max_request_body_size: int = DEFAULT_NUCLIO_MAX_BODY_BYTES,
    max_workers: int = DEFAULT_NUCLIO_MAX_WORKERS,
    slug_prefix: str = "mh",
) -> dict[str, Any]:
    """Write function.yaml + main.py under output_root/<slug>/ with LF endings."""
    slug = slugify_nuclio_name(str(model_info["name"]), prefix=slug_prefix)
    bundle_dir = Path(output_root) / slug
    bundle_dir.mkdir(parents=True, exist_ok=True)

    function_yaml_path = bundle_dir / "function.yaml"
    main_py_path = bundle_dir / "main.py"

    yaml_text = render_function_yaml(
        model_info,
        hub_url=hub_url,
        api_key=api_key,
        timeout_sec=timeout_sec,
        output_type=output_type,
        network=network,
        namespace=namespace,
        runtime=runtime,
        base_image=base_image,
        max_request_body_size=max_request_body_size,
        max_workers=max_workers,
        slug_prefix=slug_prefix,
    )
    main_text = render_main_py()

    with open(function_yaml_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(yaml_text)
    with open(main_py_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(main_text)

    return {
        "slug": slug,
        "bundle_dir": bundle_dir,
        "function_yaml": function_yaml_path,
        "main_py": main_py_path,
        "image_name": f"cvat.modelhub.{slug}",
    }
