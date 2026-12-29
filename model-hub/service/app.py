"""FastAPI HTTP server exposing Model Hub models and CVAT prediction endpoints."""

import asyncio
import hmac
import json
import logging
import math
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from registry.manager import (
    _UNSET,
    ensure_model_codes,
    ensure_registry_file,
    get_default_registry_file,
    normalize_imgsz,
)
from service.config import (
    DEFAULT_IDLE_UNLOAD_SECONDS,
    DEFAULT_INSPECT_MEMORY_MB,
    DEFAULT_INSPECT_TIMEOUT_SECONDS,
    DEFAULT_MAX_EMBEDDING_MB,
    DEFAULT_MAX_EMBEDDINGS,
    DEFAULT_MAX_MODELS,
    DEFAULT_MAX_UPLOAD_MB,
    DEFAULT_STAGING_TTL_SECONDS,
    DEFAULT_VRAM_FRACTION,
    get_env_float,
    get_env_int,
    get_env_optional_str,
    get_env_str,
)
from service.inspector import (
    InspectionError,
    InspectionRuntimeUnavailableError,
    InspectionTimeoutError,
)
from service.logging_config import DEFAULT_LOG_DIR, should_log_http_request, truncate_sensitive_value
from service.management import (
    LabelChangeConfirmationRequiredError,
    ModelHubConflictError,
    ModelInUseError,
    ModelManager,
    PayloadTooLargeError,
    UploadInterruptedError,
)
from service.naming import validate_safe_model_name, validate_upload_id
from service.runtime import (
    EmbeddingNotFoundError,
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
    InteractRequest = None  # type: ignore[assignment,misc]
    ReloadRequest = None  # type: ignore[assignment,misc]
    InspectUploadRequest = None  # type: ignore[assignment,misc]
    RegisterModelRequest = None  # type: ignore[assignment,misc]
    UpdateModelRequest = None  # type: ignore[assignment,misc]
    ReplaceWeightsRequest = None  # type: ignore[assignment,misc]
    RollbackModelRequest = None  # type: ignore[assignment,misc]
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

    class InteractRequest(BaseModel):
        model_config = ConfigDict(extra="ignore")

        frame_key: str = Field(..., min_length=1, max_length=256)
        pos_points: list[list[float]] = Field(default_factory=list)
        neg_points: list[list[float]] = Field(default_factory=list)
        obj_bbox: list[Any] | None = None
        output_type: str = Field(default="mask", pattern="^(auto|mask|polygon)$")
        polygon_epsilon: float = Field(default=1.0, ge=0.0)
        multimask_output: bool | None = None
        device: str | None = None

    class InspectUploadRequest(BaseModel):
        framework: str = "auto"
        task: str = "auto"

    class RegisterModelRequest(BaseModel):
        upload_id: str
        name: str | None = None
        project: str | None = None
        arch: str | None = None
        purpose: str | None = None
        allow_custom_name: bool = False
        kind: str | None = None
        display_name: str | None = None
        description: str | None = None
        framework: str = "auto"
        task: str = "auto"
        labels: dict[str, str] | list[str] | None = None
        conf: float | None = Field(default=None, ge=0.0, le=1.0)
        iou: float | None = Field(default=None, ge=0.0, le=1.0)
        imgsz: int | list[int] | str | None = None
        device: str | None = None
        enabled: bool = True
        loader_config: dict[str, Any] | None = None
        skip_inspect: bool = False

        @field_validator("imgsz")
        @classmethod
        def _validate_imgsz(cls, value: Any) -> int | list[int] | None:
            if value is None:
                return None
            return normalize_imgsz(value)

    class UpdateModelRequest(BaseModel):
        display_name: str | None = None
        description: str | None = None
        conf: float | None = Field(default=None, ge=0.0, le=1.0)
        iou: float | None = Field(default=None, ge=0.0, le=1.0)
        imgsz: int | list[int] | str | None = None
        device: str | None = None
        enabled: bool | None = None
        labels: dict[str, str] | list[str] | None = None
        defaults: dict[str, Any] | None = None

        @field_validator("imgsz")
        @classmethod
        def _validate_imgsz(cls, value: Any) -> int | list[int] | None:
            if value is None:
                return None
            return normalize_imgsz(value)

    class ReplaceWeightsRequest(BaseModel):
        upload_id: str
        framework: str | None = None
        task: str | None = None
        labels: dict[str, str] | list[str] | None = None
        imgsz: int | list[int] | str | None = None
        confirm_label_change: bool = False
        skip_inspect: bool = False

        @field_validator("imgsz")
        @classmethod
        def _validate_imgsz(cls, value: Any) -> int | list[int] | None:
            if value is None:
                return None
            return normalize_imgsz(value)

    class RollbackModelRequest(BaseModel):
        version: int | None = None
        confirm_label_change: bool = False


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
) -> tuple[int, Any]:
    """Map runtime and validation exceptions to HTTP status code and detail."""
    if isinstance(exc, EmbeddingNotFoundError):
        logger.info("Embedding cache miss: %s", exc)
        return 428, exc.detail_payload
    if isinstance(exc, EngineOutOfMemoryError):
        logger.error("Out of memory during request: %s", exc)
        detail = str(exc) or "GPU/memory temporarily exhausted; cached memory freed, please retry"
        return 503, detail
    if isinstance(exc, PayloadTooLargeError):
        logger.warning("Payload too large: %s", exc)
        return 413, str(exc)
    if isinstance(exc, LabelChangeConfirmationRequiredError):
        logger.warning("Label change confirmation required: %s", exc)
        return 409, exc.detail_payload
    if isinstance(exc, (ModelHubConflictError, ModelInUseError)):
        logger.warning("Conflict error: %s", exc)
        return 409, str(exc)
    if isinstance(exc, InspectionTimeoutError):
        logger.warning("Weight inspection timed out: %s", exc)
        return 504, str(exc)
    if isinstance(exc, InspectionError):
        logger.warning("Weight inspection failed: %s", exc)
        return 422, str(exc)
    if isinstance(exc, InspectionRuntimeUnavailableError):
        logger.error("Inspection runtime unavailable: %s", exc)
        return 501, str(exc)
    if isinstance(exc, UploadInterruptedError):
        logger.warning("Upload interrupted: %s", exc)
        return 400, str(exc)
    if is_oom_error(exc):
        if on_oom is not None:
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


def _require_safe_model_name(model_name: str) -> str:
    ok, reason = validate_safe_model_name(model_name)
    if not ok:
        raise ValueError(reason)
    return model_name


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
    text_prompts: str | None = None,
) -> Any:
    parsed_prompts = None
    if text_prompts is not None:
        try:
            parsed_prompts = json.loads(text_prompts)
        except json.JSONDecodeError as exc:
            raise ValueError("'text_prompts' must be a JSON list of strings") from exc
        if parsed_prompts is None:
            raise ValueError("'text_prompts' must be a JSON list of strings")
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
        **({"text_prompts": parsed_prompts} if parsed_prompts is not None else {}),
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
    max_embeddings: int | None = None,
    max_embedding_mb: float | None = None,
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
    max_upload_mb: float | None = None,
    staging_ttl_seconds: float | None = None,
    inspect_timeout_seconds: float | None = None,
    inspect_memory_mb: int | None = None,
    inspector: Callable[..., dict[str, Any]] | None = None,
    gpu_info_provider: Callable[[], dict[str, Any]] | None = None,
    vram_probe: Callable[[], tuple[int, int] | None] | None = None,
) -> Any:
    """Create and configure the FastAPI application."""
    resolved_key, resolved_allow_no_key = resolve_api_key_config(
        api_key=api_key,
        allow_no_key=allow_no_key,
    )

    try:
        from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
        from fastapi.exceptions import RequestValidationError
        from fastapi.responses import JSONResponse
        from starlette.datastructures import UploadFile as StarletteUploadFile
        from starlette.requests import ClientDisconnect
    except ImportError as exc:
        raise RuntimeError(
            "fastapi and pydantic are required to start the Model Hub HTTP service"
        ) from exc

    try:
        from python_multipart.exceptions import MultipartParseError, ParseError as MultipartBaseParseError
    except ImportError:  # pragma: no cover
        MultipartParseError = ValueError  # type: ignore[misc,assignment]
        MultipartBaseParseError = ValueError  # type: ignore[misc,assignment]

    if PredictRequest is None or ReloadRequest is None or InteractRequest is None:
        raise RuntimeError("pydantic is required to start the Model Hub HTTP service")

    resolved_max = (
        int(max_cached_models)
        if max_cached_models is not None
        else get_env_int("MODEL_HUB_MAX_MODELS", DEFAULT_MAX_MODELS)
    )
    resolved_max_embeddings = (
        int(max_embeddings)
        if max_embeddings is not None
        else get_env_int("MODEL_HUB_MAX_EMBEDDINGS", DEFAULT_MAX_EMBEDDINGS)
    )
    resolved_max_embedding_mb = (
        float(max_embedding_mb)
        if max_embedding_mb is not None
        else get_env_float("MODEL_HUB_MAX_EMBEDDING_MB", DEFAULT_MAX_EMBEDDING_MB)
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
    resolved_max_upload_mb = (
        float(max_upload_mb)
        if max_upload_mb is not None
        else get_env_float("MODEL_HUB_MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB)
    )
    resolved_staging_ttl = (
        float(staging_ttl_seconds)
        if staging_ttl_seconds is not None
        else get_env_float("MODEL_HUB_STAGING_TTL_SECONDS", DEFAULT_STAGING_TTL_SECONDS)
    )
    resolved_inspect_timeout = (
        float(inspect_timeout_seconds)
        if inspect_timeout_seconds is not None
        else get_env_float("MODEL_HUB_INSPECT_TIMEOUT_SECONDS", DEFAULT_INSPECT_TIMEOUT_SECONDS)
    )
    resolved_inspect_memory = (
        int(inspect_memory_mb)
        if inspect_memory_mb is not None
        else get_env_int("MODEL_HUB_INSPECT_MEMORY_MB", DEFAULT_INSPECT_MEMORY_MB)
    )

    if preload_models is not None:
        resolved_preload = list(preload_models)
    else:
        raw_preload = get_env_str("MODEL_HUB_PRELOAD_MODELS", "")
        resolved_preload = [m.strip() for m in raw_preload.split(",") if m.strip()]

    vram_status = configure_vram_fraction(resolved_vram_fraction, device=resolved_device)

    resolved_registry_file = (
        Path(registry_file) if registry_file is not None else get_default_registry_file()
    )
    ensure_registry_file(resolved_registry_file)

    cache = ModelCache(
        max_models=resolved_max,
        registry_file=resolved_registry_file,
        models_dir=models_dir,
        idle_unload_seconds=resolved_idle_unload,
        max_embeddings=resolved_max_embeddings,
        max_embedding_mb=resolved_max_embedding_mb,
        vram_fraction=resolved_vram_fraction,
        vram_probe=vram_probe,
    )
    svc = PredictionService(
        cache,
        default_device=resolved_device,
        registry_file=resolved_registry_file,
        log_dir=resolved_log_dir,
        cuda_info=cuda_info,
    )
    manager = ModelManager(
        cache,
        registry_file=resolved_registry_file,
        models_dir=models_dir,
        max_upload_mb=resolved_max_upload_mb,
        staging_ttl_seconds=resolved_staging_ttl,
        inspect_timeout_seconds=resolved_inspect_timeout,
        inspect_memory_mb=resolved_inspect_memory,
        inspector=inspector,
        gpu_info_provider=gpu_info_provider,
    )

    def verify_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
        if not resolved_key:
            return
        if not is_valid_api_key(x_api_key, resolved_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")

    def _assign_missing_codes() -> None:
        try:
            ensure_model_codes(resolved_registry_file)
        except (OSError, ValueError):
            logger.exception("Could not store the model codes in the registry")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await asyncio.to_thread(manager.cleanup_stale_staging)
        await asyncio.to_thread(_assign_missing_codes)
        if resolved_preload:
            logger.info("Preloading models at startup: %s", resolved_preload)
            await asyncio.to_thread(svc.preload_models, resolved_preload)
        yield
        logger.info("Shutting down Model Hub; unloading cached models")
        cache.close()

    app = FastAPI(title="CVAT Model Hub API", version="1.0.0", lifespan=lifespan)
    app.state.registry_file = resolved_registry_file
    app.state.model_cache = cache
    app.state.embedding_cache = cache.embedding_cache
    app.state.prediction_service = svc
    app.state.model_manager = manager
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

    def _enrich_model_record(record: dict[str, Any], loaded_set: set[str]) -> dict[str, Any]:
        item = dict(record)
        name = str(item.get("name", ""))
        item.setdefault("enabled", True)
        item.setdefault("version", 1)
        item["loaded"] = name in loaded_set
        item["in_use"] = cache.in_use_count(name)
        return item

    @app.get("/health")
    async def health(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> dict[str, Any]:
        return _execute_health(svc, resolved_key=resolved_key, x_api_key=x_api_key)

    @app.get("/v1/system", dependencies=[Depends(verify_api_key)])
    async def api_system_info() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(manager.system_info)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/uploads", status_code=201, dependencies=[Depends(verify_api_key)])
    async def api_upload_weight(
        request: Request,
        filename: str | None = Query(default=None),
        expected_sha256: str | None = Query(default=None),
        x_filename: str | None = Header(default=None, alias="X-Filename"),
    ) -> dict[str, Any]:
        content_type = (request.headers.get("content-type") or "").lower()
        is_multipart = "multipart/form-data" in content_type

        content_length_raw = request.headers.get("content-length")
        content_length: int | None = None
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw)
            except ValueError as exc:
                _raise_http(ValueError(f"Invalid Content-Length header: {content_length_raw!r}"))
            if content_length < 0:
                _raise_http(ValueError("Content-Length must be non-negative"))
            max_allowed = (
                manager.max_upload_bytes + 65536 if is_multipart else manager.max_upload_bytes
            )
            if content_length > max_allowed:
                _raise_http(
                    PayloadTooLargeError(
                        f"Upload size {content_length} bytes exceeds limit of {manager.max_upload_mb:g} MB"
                    )
                )

        if is_multipart:
            form = None
            try:
                try:
                    form = await request.form()
                except (ClientDisconnect, MultipartParseError, MultipartBaseParseError) as exc:
                    raise UploadInterruptedError(f"Multipart upload interrupted: {exc}") from exc

                upload_file = form.get("file")
                if upload_file is None or isinstance(upload_file, str):
                    upload_file = next(
                        (v for v in form.values() if isinstance(v, StarletteUploadFile) or hasattr(v, "read")),
                        None,
                    )
                if upload_file is None or isinstance(upload_file, str):
                    raise ValueError("Missing 'file' field in multipart upload")

                resolved_name = (
                    filename
                    if filename is not None
                    else (x_filename if x_filename is not None else (getattr(upload_file, "filename", None) or ""))
                )

                async def _multipart_chunks():
                    try:
                        while True:
                            chunk = await upload_file.read(1024 * 1024)
                            if not chunk:
                                break
                            yield chunk
                    except ClientDisconnect as exc:
                        raise UploadInterruptedError("Upload stream disconnected before completion") from exc

                return await manager.save_upload_stream(
                    resolved_name,
                    _multipart_chunks(),
                    expected_sha256=expected_sha256,
                )
            except Exception as exc:
                _raise_http(exc)
            finally:
                if form is not None:
                    await form.close()

        resolved_name = filename if filename is not None else (x_filename or "")
        if not resolved_name:
            _raise_http(ValueError("Missing filename query parameter or X-Filename header"))

        async def _raw_chunks():
            try:
                async for chunk in request.stream():
                    yield chunk
            except ClientDisconnect as exc:
                raise UploadInterruptedError("Upload stream disconnected before completion") from exc

        try:
            return await manager.save_upload_stream(
                resolved_name,
                _raw_chunks(),
                expected_size=content_length,
                expected_sha256=expected_sha256,
            )
        except Exception as exc:
            _raise_http(exc)

    @app.delete("/v1/uploads/{upload_id}", dependencies=[Depends(verify_api_key)])
    def api_delete_upload(upload_id: str) -> dict[str, Any]:
        try:
            validate_upload_id(upload_id)
            return manager.delete_upload(upload_id)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/uploads/{upload_id}/inspect", dependencies=[Depends(verify_api_key)])
    async def api_inspect_upload(
        upload_id: str,
        payload: InspectUploadRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        try:
            validate_upload_id(upload_id)
            req = payload if payload is not None else InspectUploadRequest()
            return await asyncio.to_thread(
                manager.inspect_upload,
                upload_id,
                framework=req.framework,
                task=req.task,
            )
        except Exception as exc:
            _raise_http(exc)

    @app.get("/v1/models", dependencies=[Depends(verify_api_key)])
    def api_list_models() -> dict[str, Any]:
        loaded_set = set(cache.loaded_models())
        models = [_enrich_model_record(m, loaded_set) for m in svc.list_models()]
        return {"models": models, "count": len(models)}

    @app.post("/v1/models", status_code=201, dependencies=[Depends(verify_api_key)])
    async def api_register_model(payload: RegisterModelRequest = Body(...)) -> dict[str, Any]:
        try:
            record = await asyncio.to_thread(
                manager.register_from_upload,
                upload_id=payload.upload_id,
                name=payload.name,
                project=payload.project,
                arch=payload.arch,
                purpose=payload.purpose,
                allow_custom_name=payload.allow_custom_name,
                kind=payload.kind,
                display_name=payload.display_name,
                description=payload.description,
                framework=payload.framework,
                task=payload.task,
                labels=payload.labels,
                conf=payload.conf,
                iou=payload.iou,
                imgsz=payload.imgsz,
                device=payload.device,
                enabled=payload.enabled,
                loader_config=payload.loader_config,
                skip_inspect=payload.skip_inspect,
            )
            return _enrich_model_record(record, set(cache.loaded_models()))
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/reload", dependencies=[Depends(verify_api_key)])
    def api_reload_models(payload: ReloadRequest | None = Body(default=None)) -> dict[str, Any]:
        target = payload.model if payload is not None else None
        if target is not None:
            try:
                _require_safe_model_name(target)
            except Exception as exc:
                _raise_http(exc)
        _assign_missing_codes()
        return svc.reload_models(model_name=target)

    @app.get("/v1/models/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_get_model(model_name: str) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            record = svc.get_model(model_name)
            return _enrich_model_record(record, set(cache.loaded_models()))
        except Exception as exc:
            _raise_http(exc)

    @app.patch("/v1/models/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_update_model(
        model_name: str,
        payload: UpdateModelRequest = Body(...),
    ) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            fields_set = payload.model_fields_set
            kwargs: dict[str, Any] = {}
            if "display_name" in fields_set:
                kwargs["display_name"] = payload.display_name
            if "description" in fields_set:
                kwargs["description"] = payload.description
            if "labels" in fields_set:
                if payload.labels is None:
                    raise ValueError("labels cannot be null")
                kwargs["labels"] = payload.labels
            if "enabled" in fields_set:
                if payload.enabled is None:
                    raise ValueError("enabled cannot be null")
                kwargs["enabled"] = payload.enabled

            defaults_patch: dict[str, Any] = {}
            if "defaults" in fields_set and payload.defaults is not None:
                defaults_patch.update(payload.defaults)
            for key in ("conf", "iou", "imgsz", "device"):
                if key in fields_set:
                    val = getattr(payload, key)
                    if key == "device":
                        defaults_patch["device"] = val
                    elif val is not None:
                        defaults_patch[key] = val
                    else:
                        raise ValueError(f"{key} cannot be null")
            if defaults_patch:
                kwargs["defaults"] = defaults_patch

            if not kwargs:
                raise ValueError("No update fields specified")

            updated = manager.update_model_metadata(model_name, **kwargs)
            return _enrich_model_record(updated, set(cache.loaded_models()))
        except Exception as exc:
            _raise_http(exc)

    @app.delete("/v1/models/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_delete_model(
        model_name: str,
        delete_weights: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return manager.delete_model(model_name, delete_weights=delete_weights)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/load", dependencies=[Depends(verify_api_key)])
    async def api_load_model(model_name: str) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return await asyncio.to_thread(svc.load_model, model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/unload", dependencies=[Depends(verify_api_key)])
    async def api_unload_model(model_name: str) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return await asyncio.to_thread(svc.unload_model, model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.get("/v1/models/{model_name}/versions", dependencies=[Depends(verify_api_key)])
    def api_list_model_versions(model_name: str) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return manager.list_versions(model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/weights", dependencies=[Depends(verify_api_key)])
    async def api_replace_model_weights(
        model_name: str,
        payload: ReplaceWeightsRequest = Body(...),
    ) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            updated = await asyncio.to_thread(
                manager.replace_weights,
                model_name,
                payload.upload_id,
                framework=payload.framework,
                task=payload.task,
                labels=payload.labels,
                imgsz=payload.imgsz,
                confirm_label_change=payload.confirm_label_change,
                skip_inspect=payload.skip_inspect,
            )
            return _enrich_model_record(updated, set(cache.loaded_models()))
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/rollback", dependencies=[Depends(verify_api_key)])
    async def api_rollback_model(
        model_name: str,
        payload: RollbackModelRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            req = payload if payload is not None else RollbackModelRequest()
            updated = await asyncio.to_thread(
                manager.rollback_model,
                model_name,
                version=req.version,
                confirm_label_change=req.confirm_label_change,
            )
            return _enrich_model_record(updated, set(cache.loaded_models()))
        except Exception as exc:
            _raise_http(exc)

    @app.get("/v1/functions", dependencies=[Depends(verify_api_key)])
    def api_list_functions() -> dict[str, Any]:
        functions = svc.list_functions()
        return {"functions": functions, "count": len(functions)}

    @app.get("/v1/functions/{model_name}", dependencies=[Depends(verify_api_key)])
    def api_get_function(model_name: str) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return svc.get_function(model_name)
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/predict", dependencies=[Depends(verify_api_key)])
    async def api_predict(model_name: str, payload: PredictRequest = Body(...)) -> Any:
        try:
            _require_safe_model_name(model_name)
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
        text_prompts: str | None = Form(default=None, description="JSON list of strings"),
    ) -> Any:
        raw_bytes = await file.read()
        try:
            _require_safe_model_name(model_name)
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
                text_prompts=text_prompts,
            )
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/encode", dependencies=[Depends(verify_api_key)])
    async def api_encode(
        model_name: str,
        file: UploadFile = File(...),
        frame_key: str = Query(..., min_length=1, max_length=256),
        device: str | None = Query(default=None),
        force: bool = Query(default=False),
    ) -> dict[str, Any]:
        raw_bytes = await file.read()
        try:
            _require_safe_model_name(model_name)
            return await asyncio.to_thread(
                svc.encode_image_bytes,
                model_name,
                raw_bytes,
                frame_key=frame_key,
                device=device,
                filename=file.filename or "frame.jpg",
                force=force,
            )
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/interact", dependencies=[Depends(verify_api_key)])
    async def api_interact(
        model_name: str,
        payload: InteractRequest = Body(...),
    ) -> dict[str, Any]:
        try:
            _require_safe_model_name(model_name)
            return await asyncio.to_thread(
                svc.interact,
                model_name,
                frame_key=payload.frame_key,
                pos_points=payload.pos_points,
                neg_points=payload.neg_points,
                obj_bbox=payload.obj_bbox,
                output_type=payload.output_type,
                polygon_epsilon=payload.polygon_epsilon,
                multimask_output=payload.multimask_output,
                device=payload.device,
            )
        except Exception as exc:
            _raise_http(exc)

    @app.post("/v1/models/{model_name}/interact-file", dependencies=[Depends(verify_api_key)])
    async def api_interact_file(
        model_name: str,
        file: UploadFile = File(...),
        frame_key: str = Query(..., min_length=1, max_length=256),
        prompts: str = Form(default="{}"),
    ) -> dict[str, Any]:
        raw_bytes = await file.read()
        try:
            _require_safe_model_name(model_name)
            try:
                parsed_prompts = json.loads(prompts) if prompts else {}
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in 'prompts' form field: {exc}") from exc
            if not isinstance(parsed_prompts, dict):
                raise ValueError("'prompts' form field must be a JSON object")

            raw_eps = parsed_prompts.get("polygon_epsilon", 1.0)
            if isinstance(raw_eps, bool):
                raise ValueError("polygon_epsilon must be a number >= 0")
            polygon_epsilon = float(raw_eps)
            if not math.isfinite(polygon_epsilon) or polygon_epsilon < 0.0:
                raise ValueError("polygon_epsilon must be a finite number >= 0")

            return await asyncio.to_thread(
                svc.interact_bytes,
                model_name,
                raw_bytes,
                frame_key=frame_key,
                pos_points=parsed_prompts.get("pos_points"),
                neg_points=parsed_prompts.get("neg_points"),
                obj_bbox=parsed_prompts.get("obj_bbox"),
                output_type=str(parsed_prompts.get("output_type", "mask")),
                polygon_epsilon=polygon_epsilon,
                multimask_output=parsed_prompts.get("multimask_output"),
                device=parsed_prompts.get("device"),
                filename=file.filename or "frame.jpg",
            )
        except Exception as exc:
            _raise_http(exc)

    return app
