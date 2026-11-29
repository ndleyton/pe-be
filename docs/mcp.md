# Connect your AI assistant (MCP)

Your training history can inform conversations with the AI assistant you already use. PersonalBestie exposes two Model Context Protocol (MCP) servers over **Streamable HTTP**:

| Server | URL | Access |
| --- | --- | --- |
| Exercise catalog | `https://app.personalbestie.com/api/mcp/catalog/` | Public, read-only exercise search, details, muscle taxonomy, and substitutions. |
| Personal trainer | `https://app.personalbestie.com/api/mcp/trainer/` | Personal access token required for workout history, routines, workout logging, and recaps. |

## Connect to your account

1. Sign in to [PersonalBestie](https://app.personalbestie.com) and open **Personal Access Tokens / MCP** in your profile settings.
2. Create a token with `trainer:read` to review your training. Include both `trainer:read` and `trainer:write` to create routines, log workouts, and generate recaps.
3. Copy the token when it is shown; it is displayed only once.
4. In an MCP client that supports Streamable HTTP and custom bearer authentication, add the trainer URL above and configure `Authorization: Bearer <your-token>`.

Keep the trailing slash in the server URL. Revoke tokens from your profile settings whenever you want to remove access. The public catalog needs no token.

Try asking your connected assistant:

- “Review my recent workouts and summarize my progress.”
- “Find an alternative to bench press using dumbbells.”
- “Create a three-day routine based on my recent training.”

## Run locally

The normal FastAPI startup also mounts each MCP endpoint when `MCP_ENABLED` and its corresponding catalog or trainer setting are enabled:

- Catalog: `http://localhost:8000/api/mcp/catalog/`
- Trainer: `http://localhost:8000/api/mcp/trainer/`

Use the [local setup](../README.md#run-locally) to configure the database and apply migrations. For a client that launches a local stdio process, run these from `backend/`:

```bash
uv run python -m src.mcp.cli catalog
PE_BE_USER_ID=<your-user-id> uv run python -m src.mcp.cli trainer
```

Trainer stdio is a trusted local mode: it grants access as the specified database user without a PAT. Use the authenticated HTTP endpoint for remote connections.

## Deploy on the VM

MCP runs inside the existing backend container. Set these values in `backend/.env.production` when deploying by hand:

```dotenv
MCP_ENABLED=true
MCP_CATALOG_ENABLED=true
MCP_TRAINER_ENABLED=true
MCP_PUBLIC_BASE_URL=https://app.personalbestie.com/api/mcp
MCP_ALLOWED_HOSTS=app.personalbestie.com,origin-api.personalbestie.com
MCP_ALLOWED_ORIGINS=https://app.personalbestie.com
MCP_ALLOW_TRUSTED_STDIO_USER=false
MCP_PAT_PEPPER=<persistent-random-secret>
```

Generate the pepper once with `openssl rand -hex 32`. Keep it private and retain it across deployments; changing it invalidates existing tokens. Substitute your own domains when self-hosting. The public proxy must forward `/api/mcp/*` and the `Authorization` header to the backend.

The [Deploy VPS workflow](../.github/workflows/deploy-vps.yml) writes these settings on every deploy and refuses to run without the `MCP_PAT_PEPPER` secret. Change values there, because manual edits to `.env.production` are overwritten. Self-hosters must also replace the domains hardcoded in that file.
