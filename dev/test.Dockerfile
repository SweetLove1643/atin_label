# Backend image plus test dependencies and private redis and OPA servers.
# Build: docker build -t atinlabel/server:test -f dev/test.Dockerfile cvat/requirements
FROM openpolicyagent/opa:1.12.2-static AS opa

FROM atinlabel/server:dev
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -yqq --no-install-recommends redis-server >/dev/null
COPY --from=opa /opa /usr/local/bin/opa
COPY . /tmp/requirements/
RUN python -m ensurepip >/dev/null && grep -hE '^(fakeredis|coverage|lupa|sortedcontainers|django-silk|django-extensions|gprof2dot|sqlparse|autopep8|pycodestyle)' /tmp/requirements/*.txt | sort -u > /tmp/test.txt \
    && python -m pip install -q -r /tmp/test.txt
RUN printf '%s\n' '#!/bin/bash' \
    'redis-server --port 6379 --save "" --daemonize yes >/dev/null' \
    'redis-server --port 6666 --save "" --daemonize yes >/dev/null' \
    'opa run --server --addr=127.0.0.1:8181 --log-level=error --ignore="*test*" $(ls -d /opt/cvat/cvat/apps/*/rules) >/tmp/opa.log 2>&1 &' \
    'for i in $(seq 50); do curl -sf localhost:8181/health >/dev/null && break; sleep 0.1; done' \
    'exec python manage.py test --noinput "$@"' > /usr/local/bin/run-tests && chmod +x /usr/local/bin/run-tests
# Some tests create temporary folders in the working directory.
RUN chown 1000:1000 /opt/cvat
USER 1000:1000
ENTRYPOINT ["run-tests"]
