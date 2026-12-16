# Netcore service

Creates Netcore CEP lists (by CSV upload) and SMS, WhatsApp and RCS campaigns, by driving the Netcore website in a browser.
Campaigns stop at a verified **Preview**: nothing is ever published or sent.

**New to the project? Start with [docs/ONBOARDING.md](docs/ONBOARDING.md); current status and roadmap:
[docs/HANDOVER.md](docs/HANDOVER.md).**

## Architecture

```text
request ─▶ API ─▶ job store ─▶ worker ─▶ script engine or segment module ─▶ headed Chromium ─▶ Netcore
         FastAPI    SQLite    one at a time      (subprocess)
                                  ╎
                                  └╌╌ agent, in a fresh browser, when the script saved nothing (docs/FALLBACK.md);
                                      in the candidate image only, not deployed
```

| Part | Folder | What it is | Status |
|---|---|---|---|
| API service | `service/` | Endpoints, job store, single worker | **Live-verified** as deployed |
| Script engine | `engines/script/` | Deterministic Playwright campaign workflows | **Live-verified** through Preview (primary engine); Google Analytics fields **offline only** |
| Segment module | `segment/` | Deterministic list creation and CSV upload from S3 | **Live-verified.** Frozen baseline |
| Sign-in recovery | `engines/script/netcore.py` | Recovers from a wrong page after sign-in | **Partly**: deployed; recovery itself tested offline only |
| Campaign agent | `engines/agent/` | Doer, Observer and Teacher for SMS, RCS and WhatsApp | **Partly live** (2026-12-14): RCS reached Preview with every stage verified; WhatsApp and SMS verified Setup and Audience. No run has succeeded yet; the corrections are offline only |
| Agent fallback | `service/fallback.py` | Runs the agent when the script fails before saving anything, for all four operations | Orchestration **live-verified** on WhatsApp, SMS and RCS; **not deployed**: [FALLBACK.md](docs/FALLBACK.md) |
| Segment agent | `engines/agent/modules/segment/` | The same, for lists | **Offline only** |
| Healing agent | none yet | Repairs the script after a failure | **Pending**, [proposal](docs/HEALING_AGENT.md) |
| Publishing, draft cleanup | none | | **Pending**, needs decisions |

Acceptance results and limitations: [docs/API.md](docs/API.md#live-acceptance-2026-12-11), [docs/HANDOVER.md](docs/HANDOVER.md).

## Technology

Python 3.11, Docker Compose and Chromium under Xvfb. Each part has its own pinned environment.

- **API:** FastAPI, Uvicorn, SQLite
- **Script and segment:** Playwright 1.64, Boto3
- **Agent:** LangGraph, Deep Agents, Stagehand, MCP, OpenAI
- **Watching a run:** TigerVNC and noVNC, view-only

## Repository structure

```text
service/            API service: endpoints, worker, tests, example payloads     active, frozen
engines/script/     script engine                                               active, frozen
segment/            segment module; handoff/ prepares input for the agent       active, frozen
engines/agent/      agent engine                                                active development
  app/ browser/ deep_agents/ learning/ modules/     code
  skills/ knowledge/                                approved skills, strategies and knowledge
  tests/ evals/                                     tests and local checks
  AGENTS.md docs/                                   the agent's rules and design documents
.agents/skills/     working instructions for coding agents that change the agent
viewer/             browser display and exploratory browser

Dockerfile                  image with both engines: agent development, operator runs
docker/service.Dockerfile   production image: API, script engine and segment module, no agent
docker/fallback.Dockerfile  candidate image: the API with both engines
docker/bin/                 commands inside the images
docker/history/             recipes of older images on the host, for rollback
compose.service*.yaml       production
compose.*.yaml              development and operator runs
config/                     settings templates
tools/ smoke/               agent state and viewer tools; image smoke test
docs/                       documentation; docs/archive/ is historical
```

Folder names are fixed by the Docker builds. `hard-coded-script` is a separate branch with its own history; never merge it.

| Compose file | For |
|---|---|
| `compose.service.yaml`, `compose.service-viewer.yaml` | **Production API**; its optional viewer |
| `compose.fallback.yaml`, `compose.fallback-test.yaml` | Agent fallback for the API; its live test in a project of its own |
| `compose.yaml` | Base for one-off containers: `offline` (no network) and `engines` |
| `compose.private.yaml`, `compose.runtime.yaml` | Overlays: private fixtures; real settings |
| `compose.segment.yaml`, `compose.segment-agent.yaml` | Segment script; segment agent |
| `compose.viewer.yaml`, `compose.explore*.yaml` | Watching a run; exploring by hand |

## Setup

Docker commands need `sudo` on the host. Private files live outside the repository, in `/srv/netcore-private`:

| File | Holds | Guide |
|---|---|---|
| `.env` | Netcore login and engine settings | [ENV_SETUP.md](docs/ENV_SETUP.md) |
| `service.env` | API mode, allowed S3 prefixes, sign-in limits | [API.md](docs/API.md#deploying) |
| `api-key` | The API's key | [API.md](docs/API.md#deploying) |
| `fixtures/` | The agent's approved payloads | [PRIVATE_PROVISIONING.md](docs/PRIVATE_PROVISIONING.md) |

AWS access comes from the instance role. Keep no `.env` file in this folder: Compose reads it automatically.

**Build and start the API:**

```bash
cd /srv/netcore/Netcore_service
sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:api -f docker/service.Dockerfile .
sudo docker compose --env-file /srv/netcore-private/service.env -f compose.service.yaml up -d
curl -s http://127.0.0.1:8090/health
```

In validate mode, the default, nothing reaches Netcore.

**Build the image with both engines** for agent work. Use a new tag, so that no rollback image is overwritten:

```bash
sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:engines-<date> .
```

## API

| Endpoint | Does |
|---|---|
| `POST /make_segment` | Creates a list and uploads a CSV from S3 |
| `POST /make_campaign_sms`, `/make_campaign_whatsapp`, `/make_campaign_rcs` | Configures a campaign up to Preview |
| `GET /jobs/{job_id}` | Status and result of a job |
| `GET /health`, `GET /docs` | Health; Swagger |

```bash
KEY=$(sudo cat /srv/netcore-private/api-key)
curl -s http://127.0.0.1:8090/make_campaign_sms -H "Authorization: Bearer $KEY" -H "Idempotency-Key: sms-001" \
  -H "Content-Type: application/json" --data-binary @payload.json
curl -s http://127.0.0.1:8090/jobs/<job_id> -H "Authorization: Bearer $KEY"
```

Example payloads: `service/examples/`. Job states, errors and deployment: [docs/API.md](docs/API.md).

## Development

1. Read [CLAUDE.md](CLAUDE.md) (hard rules), and for agent work [engines/agent/AGENTS.md](engines/agent/AGENTS.md).
2. Branch from `main`. Do not change the frozen parts without approval.
3. Make the smallest change, with a test. Never delete a test or loosen a safety check to make something pass.
4. Run the tests below and report what was tested offline and what live. Live runs and paid model calls need explicit
   authorization each time.
5. Never commit credentials, payloads, customer data or run output. **The GitHub repository is public.**

### Tests

Nothing here contacts Netcore.

```bash
# API, on the host (the HTTP tests run in the image build)
python3.11 -m unittest discover -s service/tests -t .

# Script engine and segment module (37 tests), in the API image. The fallback's tests: docs/FALLBACK.md
for d in script segment; do
  sudo docker run --rm --init --network none --cap-drop ALL --cap-add SYS_CHROOT \
    --security-opt no-new-privileges --security-opt seccomp=./docker/seccomp/chromium-seccomp.json \
    --shm-size 256m --tmpfs /tmp:mode=1777 -w /opt/netcore/$d \
    --entrypoint /opt/venv/script/bin/python netcore-service:api -m unittest discover -s tests
done

# Agent, in the image with both engines: 170 known failures on empty volumes (163 expected on the deployed volumes), docs/AGENT_AUDIT.md
export NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_IMAGE=netcore-service:engines-<date>
sudo -E docker compose -f compose.yaml -f compose.private.yaml run --rm -w /opt/netcore/agent offline \
  netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider tests
```

## More documentation

| Document | About |
|---|---|
| [ONBOARDING.md](docs/ONBOARDING.md) | Start here: reading order, how it works, your branch |
| [HANDOVER.md](docs/HANDOVER.md) | Current status, live evidence, architecture diagrams, deployment, the roadmap |
| [INTEGRATION.md](docs/INTEGRATION.md) | For the website developer: the four operations, calls, polling, errors, the S3 contract |
| [API.md](docs/API.md) | The API, deployment, acceptance results, limitations |
| [FALLBACK.md](docs/FALLBACK.md) | The agent fallback: rules, evidence, tests, the live test's commands |
| [HEALING_AGENT.md](docs/HEALING_AGENT.md) | Where the healing agent plugs in, and what is missing |
| [AGENT_AUDIT.md](docs/AGENT_AUDIT.md) | The agent: root causes, live findings and corrections, speed, the known failing tests |
| [EXECUTION_RESULT.md](docs/EXECUTION_RESULT.md) | The script engine's result file |
| [SEGMENT_MODULE.md](docs/SEGMENT_MODULE.md), [SEGMENT_AGENT.md](docs/SEGMENT_AGENT.md) | Lists: the script; the agent |
| [BROWSER_VIEWER.md](docs/BROWSER_VIEWER.md) | Watching a run; exploring by hand |
| [engines/script/README.md](engines/script/README.md), [engines/agent/README.md](engines/agent/README.md) | Each engine's own README |
