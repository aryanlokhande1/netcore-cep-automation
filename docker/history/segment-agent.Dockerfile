# Segment agent candidate: the segment candidate plus the segment agent. It installs nothing; the base image's
# layers (both browsers, both venvs) are reused unchanged. Only new files and the four edited engine files are copied.
#   sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:segment-agent-candidate -f docker/history/segment-agent.Dockerfile .
ARG BASE_IMAGE=netcore-service:segment-candidate
FROM ${BASE_IMAGE}

USER root
COPY --chown=root:root engines/agent/modules/segment /opt/netcore/agent/modules/segment
COPY --chown=root:root engines/agent/app/cli.py /opt/netcore/agent/app/cli.py
COPY --chown=root:root engines/agent/modules/login/autonomous.py /opt/netcore/agent/modules/login/autonomous.py
COPY --chown=root:root engines/agent/modules/sms/review.py /opt/netcore/agent/modules/sms/review.py
COPY --chown=root:root engines/agent/modules/whatsapp/workflow.py /opt/netcore/agent/modules/whatsapp/workflow.py
COPY --chown=root:root engines/agent/evals/segment_pages.py engines/agent/evals/segment_upload_probe.py /opt/netcore/agent/evals/
COPY --chown=root:root engines/agent/tests /opt/netcore/agent/tests
COPY --chown=root:root segment /opt/netcore/segment
COPY --chown=root:root viewer /opt/netcore/viewer
COPY --chown=root:root --chmod=0755 docker/bin/ /usr/local/bin/
USER netcore
