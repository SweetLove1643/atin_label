# AI engine test image without torch. Build: docker build -t atinlabel/engine:test -f dev/engine-test.Dockerfile model-hub
# Run: docker run --rm -v "<tree>/model-hub:/src:ro" atinlabel/engine:test
FROM python:3.11-slim
COPY requirements.txt /tmp/
RUN pip install -q --no-cache-dir --root-user-action=ignore -r /tmp/requirements.txt httpx pytest
CMD ["bash", "-c", "cp -r /src /tmp/hub && cd /tmp/hub && MODEL_HUB_ALLOW_NO_KEY=1 python -m pytest -q -rs -p no:cacheprovider"]
