# Netcore service: both execution engines in one Linux image, each in its own Python venv.
#   /opt/netcore/script  deterministic Python + Playwright engine (Scripts_automation @ 4ee7908)
#   /opt/netcore/agent   Doer-Teacher agent engine on Stagehand 4.4.0 (Netcore_agent @ afe221a)
# No secrets, payloads, profiles or run history are copied into the image (see .dockerignore).

# Same base digest as the reviewed Netcore_agent image (Python 3.11, Debian 12 bookworm).
FROM python:3.11-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39

# Agent browser: Debian Chromium with its sandbox, as in the tested agent image. The previously
# pinned 156.0.8078.79-1~deb12u1 is no longer published; .129 is the same milestone's
# bookworm-security update. Xvfb provides the virtual display for headed runs of both engines;
# TigerVNC's Xvnc replaces it only when the optional viewer is enabled (Phase 2C,
# docs/BROWSER_VIEWER.md). Debian sources are switched to HTTPS (plain HTTP to deb.debian.org times
# out on the EC2 host); later apt runs, including `playwright install --with-deps`, use them too.
# docker/apt-https.sh refuses active plain-HTTP sources and any failed index download.
ARG CHROMIUM_VERSION=156.0.8078.129-1~deb12u1
ARG TIGERVNC_VERSION=1.12.0+dfsg-8
COPY --chmod=0644 docker/apt-https.sh /tmp/apt-https.sh
RUN set -eu; \
    test -n "${TIGERVNC_VERSION:-}"; \
    sh /tmp/apt-https.sh; \
    apt-get install -y --no-install-recommends \
        ca-certificates procps xauth xvfb fonts-liberation \
        "tigervnc-standalone-server=${TIGERVNC_VERSION}" \
        "chromium=${CHROMIUM_VERSION}" "chromium-sandbox=${CHROMIUM_VERSION}"; \
    rm -rf /var/lib/apt/lists/* /tmp/apt-https.sh

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright

# Script engine runtime: its own venv with its own pins (python-dotenv and tzdata differ from the
# agent's) and Playwright's bundled Chromium build, which is what playwright==1.64.1 was verified on.
# Segment module: Boto3 (hash-pinned, docker/requirements-script-segment.txt) in the same venv.
COPY engines/script/requirements.txt /tmp/req/script.txt
COPY docker/requirements-script-segment.txt /tmp/req/script-segment.txt
RUN python -m venv /opt/venv/script \
    && /opt/venv/script/bin/pip install --no-cache-dir -r /tmp/req/script.txt \
    && /opt/venv/script/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/req/script-segment.txt \
    && /opt/venv/script/bin/pip check \
    && /opt/venv/script/bin/python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/req/script.txt /tmp/req/script-segment.txt

# Agent engine runtime: the agent lock, plus the MCP pins its SMS and RCS paths import.
COPY engines/agent/requirements.lock.txt /tmp/req/agent.lock.txt
COPY docker/requirements-agent-mcp.txt /tmp/req/agent-mcp.txt
RUN python -m venv /opt/venv/agent \
    && /opt/venv/agent/bin/pip install --no-cache-dir -r /tmp/req/agent.lock.txt \
    && /opt/venv/agent/bin/pip install --no-cache-dir -c /tmp/req/agent.lock.txt -r /tmp/req/agent-mcp.txt \
    && /opt/venv/agent/bin/pip check \
    && rm -rf /tmp/req

# deep_agents/evidence.py loads tiktoken's public o200k_base encoding at import time. Fetch it at
# build time so imports and offline smoke tests do not need network access at run time.
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
RUN /opt/venv/agent/bin/python -c "import tiktoken; tiktoken.get_encoding('o200k_base')" \
    && chmod -R a+rX /opt/tiktoken-cache

# Non-root runtime user (same UID as the agent image, so existing tmpfs/volume conventions hold).
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin netcore

COPY --chown=root:root engines/script /opt/netcore/script
COPY --chown=root:root engines/agent /opt/netcore/agent
COPY --chown=root:root smoke /opt/netcore/smoke
COPY --chown=root:root tools /opt/netcore/tools
COPY --chown=root:root viewer /opt/netcore/viewer
COPY --chown=root:root segment /opt/netcore/segment
COPY --chown=root:root --chmod=0755 docker/bin/ /usr/local/bin/

# Source stays root-owned and read-only to the runtime user. Only these paths are writable, and
# compose.yaml mounts a named volume (or tmpfs for profiles) on each of them:
#   script/runs                     events.jsonl and Playwright traces per run
#   script/versions                 reserved for future repaired script versions
#   agent/outputs, agent/.runtime-state, agent/learning/{strategies,attempts,
#   cycles,whatsapp_setup,pass1_candidates}, agent/skills (seeded from the image on first use)
#   agent/profiles                  fresh per-run browser profiles (tmpfs)
# The .env links resolve only when a secret is mounted at run time (compose.yaml secrets).
RUN set -eu \
    && install -d -o netcore -g netcore -m 0750 \
        /opt/netcore/script/runs /opt/netcore/script/versions \
        /opt/netcore/agent/outputs /opt/netcore/agent/.runtime-state \
        /opt/netcore/agent/profiles \
        /opt/netcore/agent/learning/strategies /opt/netcore/agent/learning/attempts \
        /opt/netcore/agent/learning/cycles /opt/netcore/agent/learning/whatsapp_setup \
        /opt/netcore/agent/learning/pass1_candidates \
    && chown -R netcore:netcore /opt/netcore/agent/skills \
    && ln -s /run/secrets/script_env /opt/netcore/script/.env \
    && ln -s /run/secrets/agent_env /opt/netcore/agent/.env

USER netcore
WORKDIR /opt/netcore
ENV CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium \
    HEADLESS=false \
    NETCORE_SKILL_HISTORY_DIR=.runtime-state/skill_history/login

ENTRYPOINT ["netcore-entrypoint"]
CMD ["netcore-info"]
