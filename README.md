# PersonalBestie

**An AI training coach in production: grounded tool calling, two MCP servers, and blue-green deploys on a single VPS.**

Log a workout by hand or by telling the coach what you did. It answers from your own training history, and you can connect the AI assistant you already use.

**[Try the app](https://app.personalbestie.com)** (guest mode, no account needed) · [AI layer](#ai-layer) · [Deployment](#deployment) · [Connect over MCP](docs/mcp.md) · [Design docs](backend/docs/rfcs/README.md)

[![Backend CI](https://github.com/ndleyton/pe-be/actions/workflows/backend.yml/badge.svg?branch=main)](https://github.com/ndleyton/pe-be/actions/workflows/backend.yml)
[![Frontend CI](https://github.com/ndleyton/pe-be/actions/workflows/frontend.yml/badge.svg?branch=main)](https://github.com/ndleyton/pe-be/actions/workflows/frontend.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

<p align="center">
  <img src="docs/images/chat.jpg" width="30%" alt="Chat coach logging a three-mile run and showing a Workout Logged card">
  <img src="docs/images/finish-recap.jpg" width="30%" alt="AI recap citing a new barbell row personal record and 89 pulldown reps across 6 sets">
  <img src="docs/images/finish-workout.jpg" width="30%" alt="Finished workout summary with a muscle map and sets per muscle group">
</p>
<p align="center"><sub>Logging by chat · recap built from logged sets · muscle summary</sub></p>

## Try it in 10 seconds

The exercise catalog is a public MCP server. No token needed:

```bash
curl -s https://app.personalbestie.com/api/mcp/catalog/ -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_exercises","arguments":{"query":"bench press","limit":2}}}'
```

To let your assistant review your training, create routines, or log workouts, see [Connect over MCP](docs/mcp.md).

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br/>React 19, guest data in IndexedDB"] --> Render["Render<br/>static site and /api proxy"]
    Assistant["AI assistant<br/>MCP client"] --> Render
    Render --> Caddy

    subgraph VPS["Single Hetzner VPS, Docker Compose"]
        Caddy["Caddy<br/>TLS and rate limits"] -->|live color| Blue["FastAPI blue"]
        Caddy -.->|standby color| Green["FastAPI green"]
        Blue --> DB[("PostgreSQL 17")]
        Green --> DB
        Timers["systemd timers"] --> Jobs["One-off job containers"]
        Jobs --> DB
    end

    Blue --> Gemini["Google Gemini"]
    Blue --> Langfuse["Langfuse<br/>traces and prompts"]
```

Either color can be live. Only one receives traffic, and the other is stopped after a verified deploy.

## AI layer

The model decides *what* to do. Application code owns *how* it happens: validation, database access, writes, and the numbers the model is given.

- **Typed tools.** Chat calls Gemini with five application-owned tools: log a workout, create a routine, look up past performance, summarize a workout, and suggest substitutions. Arguments are validated with Pydantic, and tool rounds are capped. See [`chat/service.py`](backend/src/chat/service.py) and [`chat/llm_client.py`](backend/src/chat/llm_client.py).
- **Recaps from computed metrics.** Sets, reps, volume and records are calculated in Python, with separate comparisons for left and right sides. When loads are missing or use incompatible units, the prompt says so and tells the model not to claim a regression. See [`workouts/recap.py`](backend/src/workouts/recap.py).
- **MCP with least privilege.** A public read-only catalog and a private trainer server are separate. Personal access tokens carry `trainer:read` and `trainer:write` scopes, and writes require an idempotency key so a retry cannot log a workout twice. See [`src/mcp/`](backend/src/mcp).
- **Anchored image generation.** Exercise illustrations use the first frame, or an uploaded reference, as a visual anchor for later movement phases. See [`genai/google_images.py`](backend/src/genai/google_images.py).
- **Tracing and prompt management.** Chat, parsing and recaps are traced in Langfuse on a separate OpenTelemetry provider, so prompts stay out of general telemetry. See [Langfuse integration](backend/LANGFUSE_INTEGRATION.md).

**Known gap:** there is no offline eval suite yet, so model quality is observed through traces rather than measured against a fixed dataset.

## Deployment

The backend, database and reverse proxy run on one VPS. Releases are started by hand from [GitHub Actions](.github/workflows/deploy-vps.yml) during a supervised window. The workflow then:

1. Builds the idle color while the live one keeps serving.
2. Takes a database dump and checks that the archive is readable.
3. Runs migrations, which must work with both the old and new code.
4. Starts the idle color and waits for `/health/ready`. If it never becomes ready, the deploy fails and live traffic is not touched.
5. Switches Caddy, then verifies through both the origin and the public API.
6. Rolls Caddy back if verification fails. Otherwise, it stops the old color.

Recurring jobs run from [systemd timers](backend/deploy/systemd/README.md), and database backups follow an [encrypted, pulled off-host runbook](backend/deploy/backups/README.md). The frontend deploys separately through Render.

**Tradeoff:** one VPS keeps operations small but remains a single point of failure. [RFC 0011](backend/docs/rfcs/0011-zero-downtime-backend-deploys.md) covers the alternatives, and [`blue-green.sh`](backend/deploy/blue-green.sh) is the switch itself.

## Stack

| Area | Tools |
| --- | --- |
| Backend | Python 3.11–3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL, uv |
| Frontend | React 19, TypeScript, Vite, TanStack Query, Zustand, Tailwind CSS v4 |
| AI | Google Gemini through `google-genai`, MCP, Langfuse |
| Operations | Docker Compose, Caddy, GitHub Actions, systemd, OpenTelemetry, Hetzner, Render |
| Testing | pytest with an 80% coverage gate, Vitest, Playwright |

## Run locally

You need [uv](https://docs.astral.sh/uv/), Node.js 22 with Corepack, and Docker for PostgreSQL.

**1. Database**

```bash
docker compose up db -d
```

**2. Backend**, from [`backend/`](backend)

```bash
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```

**3. Frontend**, from [`pe-be-tracker-frontend/`](pe-be-tracker-frontend)

```bash
corepack enable
pnpm install
cp env.example .env.development
pnpm run dev
```

Open `http://localhost:5173`. Signing in needs your own Google OAuth client, and AI features need `GOOGLE_AI_KEY`. Both are configured in `backend/.env`; see [`backend/.env.example`](backend/.env.example).

## Tests

| From | Command | Checks |
| --- | --- | --- |
| `backend/` | `uv run pytest` | Tests and coverage, against a dedicated test database |
| `backend/` | `uv run ruff check .` | Lint |
| `pe-be-tracker-frontend/` | `pnpm test` | Unit tests |
| `pe-be-tracker-frontend/` | `pnpm run typecheck` | Types |
| `pe-be-tracker-frontend/` | `pnpm run lint` | Lint |
| `pe-be-tracker-frontend/` | `pnpm run test:e2e` | Playwright end-to-end tests |

## Learn more and contribute

- [Design docs](backend/docs/rfcs/README.md): the reasoning behind the larger changes
- [CI/CD](.github/ci-cd.md): workflows, deployment and rollback
- [CONTRIBUTING.md](CONTRIBUTING.md): setup, conventions and pull requests
- [AGENTS.md](AGENTS.md): repository instructions for coding agents

## License

[MIT](LICENSE)
