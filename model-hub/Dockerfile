ARG BASE_IMAGE=pytorch/pytorch:2.5.1-cuda12.1-cudnn9-runtime
ARG ULTRALYTICS_VERSION=
ARG INSTALL_ONNX=gpu

FROM ${BASE_IMAGE}

ARG ULTRALYTICS_VERSION
ARG INSTALL_ONNX
# SAM 2 (Apache-2.0) and the CLIP text encoder (MIT), installed from pinned commits.
# The weights are not in the image: see scripts/download_weights.py.
ARG SAM2_COMMIT=2b90b9f5ceec907a1c18123530e92e794ad901a4
ARG CLIP_COMMIT=d05afc436d78f1c48dc0dbf8e5980a9d471f35f6

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MODEL_HUB_HOST=0.0.0.0 \
    MODEL_HUB_PORT=8081 \
    MODEL_HUB_LOG_DIR=/app/logs

WORKDIR /app

RUN if command -v apt-get >/dev/null 2>&1; then \
        apt-get update && \
        apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && \
        rm -rf /var/lib/apt/lists/*; \
    fi

COPY requirements.txt /app/requirements.txt
RUN python -c "import importlib.metadata as m, pathlib; pkgs = ['torch', 'torchvision', 'torchaudio']; lines = []; [lines.append(f'{p}=={m.version(p)}') for p in pkgs if p in {d.metadata['Name'].lower() for d in m.distributions() if d.metadata['Name']}]; pathlib.Path('/tmp/torch-constraints.txt').write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')" && \
    pip install --no-cache-dir -c /tmp/torch-constraints.txt -r /app/requirements.txt && \
    if [ -n "${ULTRALYTICS_VERSION}" ]; then \
        pip install --no-cache-dir -c /tmp/torch-constraints.txt "ultralytics==${ULTRALYTICS_VERSION}"; \
    elif ! python -c "import ultralytics" >/dev/null 2>&1; then \
        pip install --no-cache-dir -c /tmp/torch-constraints.txt ultralytics; \
    fi && \
    if [ "${INSTALL_ONNX}" = "gpu" ]; then \
        pip install --no-cache-dir -c /tmp/torch-constraints.txt onnxruntime-gpu; \
    elif [ "${INSTALL_ONNX}" = "cpu" ]; then \
        pip install --no-cache-dir -c /tmp/torch-constraints.txt onnxruntime; \
    fi && \
    pip install --no-cache-dir -c /tmp/torch-constraints.txt "hydra-core>=1.3.2" "iopath>=0.1.10" ftfy regex tqdm packaging setuptools wheel && \
    SAM2_BUILD_CUDA=0 pip install --no-cache-dir --no-deps --no-build-isolation \
        "https://github.com/facebookresearch/sam2/archive/${SAM2_COMMIT}.zip" \
        "https://github.com/openai/CLIP/archive/${CLIP_COMMIT}.zip" && \
    rm -f /tmp/torch-constraints.txt

COPY registry/ /app/registry/
COPY inference/ /app/inference/
COPY loaders/ /app/loaders/
COPY service/ /app/service/
COPY adapters/ /app/adapters/
COPY scripts/ /app/scripts/

RUN mkdir -p /app/models /app/outputs /app/logs /app/data/registry

EXPOSE 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('MODEL_HUB_PORT', '8081'); urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

ENTRYPOINT []
CMD ["python", "-m", "scripts.serve"]
