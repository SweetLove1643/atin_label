"""FastAPI HTTP server exposing Model Hub models and CVAT prediction endpoints."""

import hmac
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from registry.manager import normalize_imgsz
from service.config import DEFAULT_MAX_MODELS, get_env_int, get_env_optional_str, get_env_str
from service.logging_config import DEFAULT_LOG_DIR, should_log_http_request, truncate_sensitive_value
from service.runtime import ModelCache, PredictionService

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
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
    preload_models: list[str] | None = None,
    log_dir: Path | str | None = None,
    cuda_info: dict[str, Any] | None = None,
) -> Any:
    """Create and configure the FastAPI application."""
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
    resolved_key = api_key if api_key is not None else get_env_str("MODEL_HUB_API_KEY", "")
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

    cache = ModelCache(
        max_models=resolved_max,
        registry_file=registry_file,
        models_dir=models_dir,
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
        if not x_api_key or not hmac.compare_digest(x_api_key, resolved_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if resolved_preload:
            logger.info("Preloading models at startup: %s", resolved_preload)
            svc.preload_models(resolved_preload)
        yield
        logger.info("Shutting down Model Hub; unloading cached models")
        cache.reload()

    app = FastAPI(title="CVAT Model Hub API", version="1.0.0", lifespan=lifespan)
    app.state.model_cache = cache
    app.state.prediction_service = svc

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
        if isinstance(exc, (KeyError, FileNotFoundError)):
            logger.warning("Resource not found: %s", exc)
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if isinstance(exc, ValueError):
            if "cuda" in str(exc).lower():
                logger.error("CUDA configuration/device error: %s", exc)
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            logger.warning("Invalid request value: %s", exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if isinstance(exc, NotImplementedError):
            logger.error("Not implemented: %s", exc)
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        logger.exception("Inference error: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/health")
    def health() -> dict[str, Any]:
        return svc.health()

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

    @app.post("/v1/models/reload", dependencies=[Depends(verify_api_key)])
    def api_reload_models(payload: ReloadRequest | None = Body(default=None)) -> dict[str, Any]:
        target = payload.model if payload is not None else None
        return svc.reload_models(model_name=target)

    @app.post("/v1/models/{model_name}/predict", dependencies=[Depends(verify_api_key)])
    def api_predict(model_name: str, payload: PredictRequest = Body(...)) -> Any:
        effective_conf = payload.conf if payload.conf is not None else payload.threshold
        try:
            return svc.predict_base64(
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
            parsed_imgsz = normalize_imgsz(imgsz) if imgsz is not None else None
            return svc.predict_bytes(
                model_name,
                raw_bytes,
                conf=conf,
                iou=iou,
                imgsz=parsed_imgsz,
                device=device,
                filename=file.filename or "upload.jpg",
                output_format=format,
                cvat_output_type=output_type,
                polygon_epsilon=polygon_epsilon,
            )
        except Exception as exc:
            _raise_http(exc)

    return app
