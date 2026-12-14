# The automation API with both engines: the script first, the agent as its fallback (docs/FALLBACK.md).
# It adds only the API service to the engines image (the root Dockerfile). docker/service.Dockerfile, which holds no
# agent, stays the rollback image.
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:fallback-engines .
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:fallback-candidate -f docker/fallback.Dockerfile .
ARG BASE=netcore-service:fallback-engines
FROM ${BASE}

USER root
COPY docker/requirements-service.txt /tmp/req/service.txt
RUN python -m venv /opt/venv/service \
    && /opt/venv/service/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/req/service.txt \
    && /opt/venv/service/bin/pip check \
    && rm -rf /tmp/req \
    && install -d -o netcore -g netcore -m 0700 /var/lib/netcore-service
COPY --chown=root:root service /opt/netcore/service

USER netcore
WORKDIR /opt/netcore
# The build fails if the API does not work, or if the agent's entry point does not import. No browser, no Netcore.
RUN /opt/venv/service/bin/python -m unittest discover -s service/tests -t . \
    && cd /opt/netcore/agent && /opt/venv/agent/bin/python -m unittest tests.test_campaign_job

ENTRYPOINT ["netcore-entrypoint", "netcore-service"]
CMD ["api"]
