# Segment candidate: the Phase 2C viewer candidate plus Boto3 in the script venv and the segment
# module. The base image's layers are reused unchanged.
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:segment-candidate -f docker/history/segment.Dockerfile .
# The full Dockerfile installs the same pins and copies the same files.
ARG BASE_IMAGE=netcore-service:phase2c-candidate
FROM ${BASE_IMAGE}

USER root
COPY docker/requirements-script-segment.txt /tmp/req/script-segment.txt
RUN set -eu; \
    /opt/venv/script/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/req/script-segment.txt; \
    /opt/venv/script/bin/pip check; \
    rm -f /tmp/req/script-segment.txt; \
    /opt/venv/script/bin/python -c "import boto3, botocore; print('boto3', boto3.__version__, 'botocore', botocore.__version__)"
COPY --chown=root:root viewer /opt/netcore/viewer
COPY --chown=root:root segment /opt/netcore/segment
COPY --chown=root:root --chmod=0755 docker/bin/ /usr/local/bin/
USER netcore
