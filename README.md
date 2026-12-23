# FastFort Playground

A small, runnable FastAPI application that shows
[FastFort](https://github.com/Matnazar-Matnazarov/fastfort) working with a real PostgreSQL
database: the admin interface, session sign-in, a REST API, and Alembic migrations.

It is a demonstration, not a production template. **The records API has no authentication**, so
anyone who can reach a deployment can read, change, and delete its records. Use test data only.

## What is inside

- FastAPI with an async SQLAlchemy session on `asyncpg`
- FastFort 1.3.5 mounted at `/admin`, with one registered model (`Record`)
- An admin account created at startup from environment variables
- Alembic migrations
- Tests that run against a real, temporary PostgreSQL database

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Python 3.12, and Docker (for PostgreSQL).

```bash
git clone https://github.com/Matnazar-Matnazarov/fastfort-playground.git
cd fastfort-playground

uv sync --frozen
cp .env.example .env
uv run fastfort generate-secret      # put the result in .env as SECRET_KEY
```

Set `ADMIN_PASSWORD` in `.env` too (at least 10 characters, not a common password). Then:

```bash
docker compose up -d db
uv run alembic upgrade head
uv run uvicorn app.main:app --port 8000
```

Open <http://localhost:8000/admin/> and sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD`.

## Configuration

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | yes | PostgreSQL URL. `postgres://` and `postgresql://` both work, including `?sslmode=require`. |
| `SECRET_KEY` | yes | Signs sessions, CSRF tokens, and JWTs. At least 32 random characters. |
| `ADMIN_USERNAME` | for the admin | Account created or updated at startup. |
| `ADMIN_PASSWORD` | for the admin | Its password. Change the value and restart to rotate it. |
| `APP_ENV` | no | `development` (default), `test`, or `production`. |

`production` marks the session cookie `Secure`, so signing in then requires HTTPS.

Never commit `.env`. Use a different `SECRET_KEY` and `ADMIN_PASSWORD` for every deployment, and
set them in the platform's secret settings, not in `deploy.toml`.

## Endpoints

| Path | Purpose |
| --- | --- |
| `/admin/` | FastFort admin |
| `/docs` | OpenAPI documentation |
| `/api/v1/records` | Create, list, read, update, and delete records |
| `/health` | The process is running |
| `/health/ready` | 200 only when PostgreSQL responds and the schema is migrated |

## Deploy

| Step | Command |
| --- | --- |
| Install | `uv sync --frozen --no-dev` |
| Migrate | `uv run alembic upgrade head` |
| Start | `uv run uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}` |

`deploy.toml` holds the same commands for [Rivtor](https://rivtor.com), and the `Dockerfile` builds
an image that runs as a non-root user.

## Test

```bash
docker compose up -d db
uv run pytest
uv run ruff check .
```

The tests create a temporary database, migrate it, and drop it at the end. Set `TEST_DATABASE_URL`
to use another PostgreSQL server.

## License

[MIT](LICENSE)
