# Local banking UI test environment (isolated)

Use this stack only for synthetic local testing. It does not use your normal Docker volumes or production credentials.

## Start

From the repo root (worktree):

```bash
docker compose -f docker-compose.banking-ui-test.yml up -d --build
docker compose -f docker-compose.banking-ui-test.yml exec backend uv run alembic upgrade head
docker compose -f docker-compose.banking-ui-test.yml exec backend uv run python /app/scripts/dev_seed_banking_ui.py
```

- Frontend: http://localhost:3002
- API: http://localhost:8002
- Postgres: localhost:5434 / `budget_ui_test` / `budget_ui_test`

## Login

- Username: `banking-ui-test`
- Password: `banking-ui-test-password`

Re-run the seed script after migrations to refresh data. It prints one **write** and one **read-only** `bhq_` API key for that user (local stack only).

## Tear down

```bash
docker compose -f docker-compose.banking-ui-test.yml down -v
```

The seed script refuses non-local database hosts.