"""Stdlib-only CVAT Nuclio proxy forwarding requests to the Model Hub server."""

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
