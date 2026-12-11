# Phase 2C viewer candidate: the Phase 2B candidate plus TigerVNC's Xvnc and the viewer files.
# The base image's layers (Chromium, both venvs, engine sources) are reused unchanged.
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:phase2c-candidate -f docker/history/viewer.Dockerfile .
# The full Dockerfile installs the same pinned package and copies the same files.
ARG BASE_IMAGE=netcore-service:phase2b-candidate
FROM ${BASE_IMAGE}

# Debian sources are switched to HTTPS (plain HTTP to deb.debian.org times out on the EC2 host);
# docker/apt-https.sh refuses active plain-HTTP sources and any failed index download.
ARG TIGERVNC_VERSION=1.12.0+dfsg-8
USER root
COPY --chmod=0644 docker/apt-https.sh /tmp/apt-https.sh
RUN set -eu; \
    test -n "${TIGERVNC_VERSION:-}" || { echo "pass --build-arg TIGERVNC_VERSION=<version>" >&2; exit 1; }; \
    sh /tmp/apt-https.sh; \
    apt-get install -y --no-install-recommends "tigervnc-standalone-server=${TIGERVNC_VERSION}"; \
    rm -rf /var/lib/apt/lists/* /tmp/apt-https.sh; \
    command -v Xvnc
COPY --chown=root:root viewer /opt/netcore/viewer
COPY --chown=root:root --chmod=0755 docker/bin/ /usr/local/bin/
LABEL org.netcore.tigervnc-standalone-server="${TIGERVNC_VERSION}"
USER netcore
