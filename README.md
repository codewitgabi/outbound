# Outbound API

FastAPI service backed by PostgreSQL via SQLAlchemy (async) and Alembic migrations.

## Prerequisites

- Python >= 3.13
- [uv](https://docs.astral.sh/uv/) for dependency management
- PostgreSQL instance (local or remote)

## Setup

1. **Clone the repo and install dependencies**

   ```bash
   git clone <repo-url>
   cd outbound
   uv sync
   ```

   `uv sync` creates a `.venv` and installs exact versions pinned in `uv.lock`.

2. **Configure environment variables**

   ```bash
   cp .env.example .env
   ```

   Fill in `.env` with real values:

   | Variable | Description |
   |---|---|
   | `PORT` | Port the API listens on (default `8000`) |
   | `DATABASE_URL` | Async Postgres DSN, e.g. `postgresql+asyncpg://user:pass@localhost:5432/outbound` |
   | `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` | SQLAlchemy connection pool tuning |
   | `ALLOWED_ORIGINS` | Comma-separated CORS origins |
   | `JWT_SECRET_KEY` | Secret used to sign JWTs — set a strong value, never commit it |
   | `JWT_ALGORITHM` | JWT signing algorithm (default `HS256`) |
   | `JWT_ACCESS_EXPIRE_MINUTES` / `JWT_REFRESH_EXPIRE_DAYS` | Token lifetimes |

   Never commit `.env` — it's already covered by `.gitignore`.

3. **Create the database**

   Make sure the database named in `DATABASE_URL` exists before running migrations:

   ```bash
   createdb outbound
   ```

4. **Run database migrations**

   ```bash
   uv run alembic upgrade head
   ```

5. **Run the API**

   ```bash
   uv run main.py
   ```

   Or via uvicorn directly, with reload for local development:

   ```bash
   uv run uvicorn main:app --reload --port 8000
   ```

   The API will be available at `http://localhost:8000`, with interactive docs at `http://localhost:8000/docs`.

6. **Verify the setup**

   ```bash
   curl http://localhost:8000/health/db
   ```

   A `200` response with the Postgres version confirms the app is connected to the database.

## Database migrations

This project uses Alembic for schema migrations, configured for SQLAlchemy's async engine (`alembic/env.py` reads `DATABASE_URL` from `api.v1.utils.config.config`).

- Generate a new migration after changing models in `api/v1/models/`:

  ```bash
  uv run alembic revision --autogenerate -m "describe the change"
  ```

  Review the generated file in `alembic/versions/` before applying — autogenerate doesn't catch everything (e.g. column renames, some constraint changes).

- Apply pending migrations:

  ```bash
  uv run alembic upgrade head
  ```

- Roll back the last migration:

  ```bash
  uv run alembic downgrade -1
  ```

## Project structure

```
api/
  database.py           # SQLAlchemy async engine, session factory, Base
  response.py            # Shared response helpers
  v1/
    middlewares/          # Error handlers, request logging
    models/               # SQLAlchemy ORM models
    routes/               # FastAPI routers
    schemas/              # Pydantic request/response schemas
    services/             # Business logic
    utils/                 # Config, logging, JWT helpers
alembic/                 # Migration environment and versioned migrations
ai/                       # AI-related modules
main.py                   # FastAPI app entrypoint
```
