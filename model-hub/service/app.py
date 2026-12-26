"""FastAPI HTTP server exposing Model Hub models and CVAT prediction endpoints."""

import asyncio
import hmac
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from registry.manager import normalize_imgsz
from service.config import (
    DEFAULT_IDLE_UNLOAD_SECONDS,
    DEFAULT_MAX_MODELS,
    DEFAULT_VRAM_FRACTION,
    get_env_float,
    get_env_int,
    get_env_optional_str,
    get_env_str,
)
from service.logging_config import DEFAULT_LOG_DIR, should_log_http_request, truncate_sensitive_value
from service.runtime import (
    EngineOutOfMemoryError,
    ModelCache,
    PredictionService,
    configure_vram_fraction,
    is_oom_error,
)

logger = logging.getLogger(__name__)

try:
    from pydantic import BaseModel, ConfigDict, Field, field_validator
except ImportError:  # pragma: no cover - pydantic is required only when running HTTP server
    PredictRequest = None  # type: ignore[assignment,misc]
    ReloadRequest = None  # type: ignore[assignment,misc]
else:

    class PredictRequest(BaseModel):
        model_config = ConfigDict(extra="ignore")

        image: str = Field(..., description="Base64 encoded image (raw or data URI)")
        conf: float | None = Field(default=None, ge=0.0, le=1.0)
        threshold: float | None = Field(default=None, ge=0.0, le=1.0)
        iou: float | None = Field(default=None, ge=0.0, le=1.0)
        imgsz: int | list[int] | str | None = Field(
            default=None,
            description="Square int (e.g. 640, 1280) or [height, width] (e.g. [736, 1280])",
        )
        device: str | None = None
        format: str = Field(default="standard", pattern="^(standard|cvat)$")
        output_type: str = Field(default="auto", pattern="^(auto|rectangle|polygon)$")
        filename: str = "frame.jpg"
        polygon_epsilon: float = Field(default=1.0, ge=0.0)

        @field_validator("imgsz")
        @classmethod
        def _validate_imgsz(cls, value: Any) -> int | list[int] | None:
            if value is None:
                return None
            return normalize_imgsz(value)

    class ReloadRequest(BaseModel):
        model: str | None = None


def resolve_api_key_config(
    *,
    api_key: str | None = None,
    allow_no_key: bool | None = None,
) -> tuple[str, bool]:
    """Resolve API key and explicit unauthenticated-mode override."""
    resolved_key = (
        api_key.strip() if api_key is not None else get_env_str("MODEL_HUB_API_KEY", "")
    )
    resolved_allow_no_key = (
        bool(allow_no_key)
        if allow_no_key is not None
        else (os.getenv("MODEL_HUB_ALLOW_NO_KEY", "").strip() == "1")
    )
    if not resolved_key and not resolved_allow_no_key:
        raise RuntimeError(
            "MODEL_HUB_API_KEY is required to start Model Hub "
            "(set MODEL_HUB_ALLOW_NO_KEY=1 to explicitly allow unauthenticated local mode)"
        )
    return resolved_key, resolved_allow_no_key


def is_valid_api_key(provided_key: str | None, expected_key: str) -> bool:
    """Validate an incoming X-API-Key against the configured expected key."""
    if not expected_key or not provided_key:
        return False
    return hmac.compare_digest(
        provided_key.encode("utf-8"),
        expected_key.encode("utf-8"),
    )


def map_exception_to_http(
    exc: Exception,
    *,
    on_oom: Callable[[], Any] | None = None,
) -> tuple[int, str]:
    """Map runtime and validation exceptions to HTTP status code and detail."""
    if isinstance(exc, EngineOutOfMemoryError) or is_oom_error(exc):
        if not isinstance(exc, EngineOutOfMemoryError) and on_oom is not None:
            try:
                on_oom()
            except Exception:
                logger.warning("Failed during OOM cleanup callback", exc_info=True)
        logger.error("Out of memory during request: %s", exc)
        detail = str(exc) or "GPU/memory temporarily exhausted; cached memory freed, please retry"
        return 503, detail
    if isinstance(exc, (KeyError, FileNotFoundError)):
        logger.warning("Resource not found: %s", exc)
        return 404, str(exc)
    if isinstance(exc, ValueError):
        if "cuda" in str(exc).lower():
            logger.error("CUDA configuration/device error: %s", exc)
            return 500, str(exc)
        logger.warning("Invalid request value: %s", exc)
        return 400, str(exc)
    if isinstance(exc, NotImplementedError):
        logger.error("Not implemented: %s", exc)
        return 501, str(exc)
    logger.exception("Inference error: %s", exc)
    return 500, str(exc)


def _execute_health(
    svc: PredictionService,
    *,
    resolved_key: str,
    x_api_key: str | None = None,
) -> dict[str, Any]:
    return svc.health(detailed=is_valid_api_key(x_api_key, resolved_key))


async def _execute_predict_base64(
    svc: PredictionService,
    model_name: str,
    payload: Any,
) -> Any:
    effective_conf = payload.conf if payload.conf is not None else payload.threshold
    return await asyncio.to_thread(
        svc.predict_base64,
        model_name,
        payload.image,
        conf=effective_conf,
        iou=payload.iou,
        imgsz=payload.imgsz,
        device=payload.device,
        filename=payload.filename,
        output_format=payload.format,
        cvat_output_type=payload.output_type,
        polygon_epsilon=payload.polygon_epsilon,
    )


async def _execute_predict_file(
    svc: PredictionService,
    model_name: str,
    raw_bytes: bytes,
    *,
    conf: float | None = None,
    iou: float | None = None,
    imgsz: str | None = None,
    device: str | None = None,
    filename: str = "upload.jpg",
    output_format: str = "standard",
    cvat_output_type: str = "auto",
    polygon_epsilon: float = 1.0,
) -> Any:
    parsed_imgsz = normalize_imgsz(imgsz) if imgsz is not None else None
    return await asyncio.to_thread(
        svc.predict_bytes,
        model_name,
        raw_bytes,
        conf=conf,
        iou=iou,
        imgsz=parsed_imgsz,
        device=device,
        filename=filename,
        output_format=output_format,
        cvat_output_type=cvat_output_type,
        polygon_epsilon=polygon_epsilon,
    )


async def _handle_request_logging(
    request: Any,
    call_next: Any,
    *,
    error_response_factory: Any,
) -> Any:
    """Log HTTP requests while suppressing successful GET /health checks."""
    req_id = uuid.uuid4().hex[:8]
    t0 = time.perf_counter()
    client_host = request.client.host if request.client else "-"
    try:
        response = await call_next(request)
    except Exception:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.exception(
            "[%s] Unhandled error %s %s from=%s elapsed=%.1fms",
            req_id,
            request.method,
            request.url.path,
            client_host,
            elapsed_ms,
        )
        return error_response_factory(
            status_code=500,
            content={"detail": "Internal Server Error", "request_id": req_id},
            headers={"X-Request-ID": req_id},
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    response.headers["X-Request-ID"] = req_id
    if should_log_http_request(request.method, request.url.path, response.status_code):
        log_fn = logger.info if response.status_code < 400 else logger.warning
        log_fn(
            "[%s] %s %s -> %d (%.1fms, client=%s)",
            req_id,
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            client_host,
        )
    return response


def create_app(
    *,
    max_cached_models: int | None = None,
    default_device: str | None = None,
    api_key: str | None = None,
    allow_no_key: bool | None = None,
    idle_unload_seconds: float | None = None,
    vram_fraction: float | None = None,
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
    preload_models: list[str] | None = None,
    log_dir: Path | str | None = None,
    cuda_info: dict[str, Any] | None = None,
) -> Any:
    """Create and configure the FastAPI application."""
    resolved_key, resolved_allow_no_key = resolve_api_key_config(
        api_key=api_key,
        allow_no_key=allow_no_key,
    )

    try:
        from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
        from fastapi.exceptions import RequestValidationError
        from fastapi.responses import JSONResponse
    except ImportError as exc:
        raise RuntimeError(
            "fastapi and pydantic are required to start the Model Hub HTTP service"
        ) from exc

    if PredictRequest is None or ReloadRequest is None:
        raise RuntimeError("pydantic is required to start the Model Hub HTTP service")

    resolved_max = (
        int(max_cached_models)
        if max_cached_models is not None
        else get_env_int("MODEL_HUB_MAX_MODELS", DEFAULT_MAX_MODELS)
    )
    resolved_device = (
        default_device
        if default_device is not None
        else get_env_optional_str("MODEL_HUB_DEVICE")
    )
    resolved_idle_unload = (
        float(idle_unload_seconds)
        if idle_unload_seconds is not None
        else get_env_float("MODEL_HUB_IDLE_UNLOAD_SECONDS", DEFAULT_IDLE_UNLOAD_SECONDS)
    )
    resolved_vram_fraction = (
        float(vram_fraction)
        if vram_fraction is not None
        else get_env_float("MODEL_HUB_VRAM_FRACTION", DEFAULT_VRAM_FRACTION)
    )
    resolved_log_dir = (
        log_dir
        if log_dir is not None
        else get_env_str("MODEL_HUB_LOG_DIR", str(DEFAULT_LOG_DIR))
    )

    if preload_models is not None:
        resolved_preload = list(preload_models)
    else:
        raw_preload = get_env_str("MODEL_HUB_PRELOAD_MODELS", "")
        resolved_preload = [m.strip() for m in raw_preload.split(",") if m.strip()]

    vram_status = configure_vram_fraction(resolved_vram_fraction, device=resolved_device)

    cache = ModelCache(
        max_models=resolved_max,
        registry_file=registry_file,
        models_dir=models_dir,
        idle_unload_seconds=resolved_idle_unload,
    )
    svc = PredictionService(
        cache,
        default_device=resolved_device,
        registry_file=registry_file,
        log_dir=resolved_log_dir,
        cuda_info=cuda_info,
    )

    def verify_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
        if not resolved_key:
            return
        if not is_valid_api_key(x_api_key, resolved_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if resolved_preload:
            logger.info("Preloading models at startup: %s", resolved_preload)
            await asyncio.to_thread(svc.preload_models, resolved_preload)
        yield
        logger.info("Shutting down Model Hub; unloading cached models")
        cache.close()

    app = FastAPI(title="CVAT Model Hub API", version="1.0.0", lifespan=lifespan)
    app.state.model_cache = cache
    app.state.prediction_service = svc
    app.state.vram_status = vram_status
    app.state.allow_no_key = resolved_allow_no_key

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next: Any) -> Any:
        return await _handle_request_logging(
            request,
            call_next,
            error_response_factory=JSONResponse,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = truncate_sensitive_value(exc.errors())
        logger.warning(
            "Request validation failed on %s %s: %s",
            request.method,
            request.url.path,
            safe_errors,
        )
        return JSONResponse(
            status_code=422,
            content={"detail": safe_errors},
        )

    def _raise_http(exc: Exception) -> None:
        status_code, detail = map_exception_to_http(exc, on_oom=svc.cache.handle_oom)
        raise HTTPException(status_code=status_code, detail=detail) from exc

    @app.get("/health")
    async def health(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> dict[str, Any]:
        return _execute_health(svc, resolved_key=resolved_key, x_api_key=x_api_key)

    @app.get("/v1/models", dependencies=[Depends(verify_api_key)])
    def api_list_models() -> dict[str, Any]:
        models = svc.list_models()
        return {"models": models, "count": len(models)}

    @app.get("/v1/models/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_get_model(model_name: str) -> dict[str, Any]:
        try:
            return svc.get_model(model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.get("/v1/functions", dependencies=[Depends(verify_api_key)])
    def api_list_functions() -> dict[str, Any]:
        functions = svc.list_functions()
        return {"functions": functions, "count": len(functions)}

    @app.get("/v1/functions/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_get_function(model_name: str) -> dict[str, Any]:
        try:
            return svc.get_function(model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/reload", dependencies=[Depends(verify_api_key)])
    def api_reload_models(payload: ReloadRequest | None = Body(default=None)) -> dict[str, Any]:
        target = payload.model if payload is not None else None
        return svc.reload_models(model_name=target)

    @app.post("/v1/models/{model_name}/predict", dependencies=[Depends(verify_api_key)])
    async def api_predict(model_name: str, payload: PredictRequest = Body(...)) -> Any:
        try:
            return await _execute_predict_base64(svc, model_name, payload)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/predict-file", dependencies=[Depends(verify_api_key)])
    async def api_predict_file(
        model_name: str,
        file: UploadFile = File(...),
        conf: float | None = Query(default=None, ge=0.0, le=1.0),
        iou: float | None = Query(default=None, ge=0.0, le=1.0),
        imgsz: str | None = Query(default=None, description="Square int or HxW / H,W"),
        device: str | None = Query(default=None),
        format: str = Query(default="standard", pattern="^(standard|cvat)$"),
        output_type: str = Query(default="auto", pattern="^(auto|rectangle|polygon)$"),
        polygon_epsilon: float = Query(default=1.0, ge=0.0),
    ) -> Any:
        raw_bytes = await file.read()
        try:
            return await _execute_predict_file(
                svc,
                model_name,
                raw_bytes,
                conf=conf,
                iou=iou,
                imgsz=imgsz,
                device=device,
                filename=file.filename or "upload.jpg",
                output_format=format,
                cvat_output_type=output_type,
                polygon_epsilon=polygon_epsilon,
            )
        except Exception as exc:
            _raise_http(exc)

    return app
