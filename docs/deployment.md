# Deployment

## Local development

```bash
cp .env.example .env
# Set JWT_SECRET_KEY (and ENCRYPTION_KEY if you store API keys on users).

docker compose -f docker-compose.dev.yml up --build
docker compose -f docker-compose.dev.yml exec backend uv run alembic upgrade head
```

Open the frontend at http://localhost:3000 (Vite dev server). API docs: http://localhost:8000/docs. The MCP server listens on `127.0.0.1:${MCP_PORT:-8004}` (`/mcp`). Postgres is published on the host at `${POSTGRES_PORT:-5432}` for inspection.

## Standalone

Run BudgetHQ without the VPS control panel or shared `postgres-net`:

```bash
cp .env.example .env
docker compose -f docker-compose.standalone.yml up --build -d
docker compose -f docker-compose.standalone.yml run --rm --no-deps backend bash /app/run_migrations.sh
```

Open http://localhost:3000. The backend listens on `127.0.0.1:${BACKEND_PORT:-8000}` for `/docs`. The MCP server listens on `127.0.0.1:${MCP_PORT:-8004}`. Postgres runs in Compose only (no host port).

**Updates:** `docker compose -f docker-compose.standalone.yml up --build -d`

**Logs:** `docker compose -f docker-compose.standalone.yml logs -f`

**Database dump:** `docker compose -f docker-compose.standalone.yml exec postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backup.sql`

**Restore:** pipe SQL into `docker compose -f docker-compose.standalone.yml exec -T postgres psql -U "$POSTGRES_USER" "$POSTGRES_DB"`

Put your own reverse proxy and firewall in front before exposing the frontend port on a public host.

## Budget period snapshots

Budget periods before 2027-01 are frozen ([#126](https://github.com/andrewallkin/budgethq/issues/126)). Migration `058_frozen_budget_periods` saves them once, before any other data changes, so take a database dump before deploying it. Each row holds the figures the Budget Analysis page showed, and the API's answer at the time for audit. 2027-01 is saved only as a baseline and stays live.

Saved rows are never updated. Downgrading past `058` deletes them, and upgrading again saves whatever the database holds at that point, so restore the dump rather than re-running it.

## Deploying the money model (#126)

Do these in order:

1. Take a database dump before merging.
2. Deploy. Migrations 058 to 061 run together and roll back together if a check fails. The reason is in the deploy log.
3. **Straight after deploying, set every account's type on the Accounts page, with Vehicle Finance as a loan.** The migration leaves every type empty and nothing is guessed. The 2027-01 loan figures are only right once this is done, because that is when payments into the loan are paired and the loan account's own interest stops counting. Accounts, Home, Banking and Budget Analysis show a prompt until every account has a type.
4. Read the logs of the first few syncs. Duplicate merging starts in log-only mode, so they say what would be merged without changing anything.
5. When those look right, set `INVESTEC_SYNC_MERGE_MODE=apply` in the production environment and redeploy. Until then, duplicates are still possible.

Setting types and syncing can update receiving accounts and categories. Downgrading doesn't undo those, so restore the dump to go all the way back.

## This VPS

The [vps-control-panel](https://github.com/andrewallkin/vps-control-panel) deploys this repository’s `docker-compose.yml` in **image mode**:

- CI builds and pushes `backend`, `frontend`, and `mcp` images to Docker Hub. The MCP image is the same backend Dockerfile, tagged separately, and the Compose service starts it with `python -m app.mcp.server`.
- The panel writes production `.env` (including `POSTGRES_*` aimed at the shared Postgres instance and Docker image tags `DOCKER_IMAGE_BACKEND`, `DOCKER_IMAGE_FRONTEND`, and `DOCKER_IMAGE_MCP`).
- The stack joins the external Docker network `postgres-net` (no Postgres service in this file). Backend and MCP both use that network.
- Host ports bind to `127.0.0.1`, including MCP on `MCP_PORT` (default 8004). The panel’s nginx and Cloudflare terminate TLS and route the public `/mcp` path to that service.
- Migrations run with `docker compose run --rm --no-deps backend bash /app/run_migrations.sh`.
- Health checks use `GET /api/health`.

No hostnames, allocated ports, or credentials for this environment belong in the application repository.