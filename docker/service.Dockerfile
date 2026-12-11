# Production image of the automation API: the script engine, the segment module and the API service.
# It starts from a public base image pinned by digest and needs no earlier netcore-service image. It does not hold the
# agent engine, so agent work cannot affect it. The root Dockerfile builds the image with both engines.
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:api -f docker/service.Dockerfile .
# The base, apt and script-venv steps repeat the root Dockerfile's: keep their pins equal.
FROM python:3.11-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39

# Xvfb is the display of unattended runs; Xvnc replaces it only with compose.service-viewer.yaml.
ARG TIGERVNC_VERSION=1.12.0+dfsg-8
COPY --chmod=0644 docker/apt-https.sh /tmp/apt-https.sh
RUN set -eu; \
    sh /tmp/apt-https.sh; \
    apt-get install -y --no-install-recommends \
        ca-certificates procps xauth xvfb fonts-liberation \
        "tigervnc-standalone-server=${TIGERVNC_VERSION}"; \
    rm -rf /var/lib/apt/lists/* /tmp/apt-https.sh

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

# Script engine: its own venv, with Playwright's Chromium
COPY engines/script/requirements.txt /tmp/req/script.txt
COPY docker/requirements-script-segment.txt /tmp/req/script-segment.txt
RUN python -m venv /opt/venv/script \
    && /opt/venv/script/bin/pip install --no-cache-dir -r /tmp/req/script.txt \
    && /opt/venv/script/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/req/script-segment.txt \
    && /opt/venv/script/bin/pip check \
    && /opt/venv/script/bin/python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# API service: its own venv
COPY docker/requirements-service.txt /tmp/req/service.txt
RUN python -m venv /opt/venv/service \
    && /opt/venv/service/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/req/service.txt \
    && /opt/venv/service/bin/pip check \
    && rm -rf /tmp/req

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin netcore
COPY --chown=root:root engines/script /opt/netcore/script
COPY --chown=root:root segment /opt/netcore/segment
COPY --chown=root:root viewer /opt/netcore/viewer
COPY --chown=root:root service /opt/netcore/service
COPY --chown=root:root --chmod=0755 docker/bin/ /usr/local/bin/
RUN set -eu \
    && install -d -o netcore -g netcore -m 0700 /opt/netcore/script/runs /var/lib/netcore-service \
    && ln -s /run/secrets/script_env /opt/netcore/script/.env

USER netcore
WORKDIR /opt/netcore
# The build fails if the API does not work. Fake engines and payload checks only: no browser, no Netcore.
RUN /opt/venv/service/bin/python -m unittest discover -s service/tests -t .

ENTRYPOINT ["netcore-entrypoint", "netcore-service"]
CMD ["api"]
