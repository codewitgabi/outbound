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
   | `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | SQLAlchemy connection pool tuning |
   | `ALLOWED_ORIGINS` | Comma-separated CORS origins |
   | `JWT_SECRET_KEY` | Secret used to sign JWTs — set a strong value, never commit it |
   | `JWT_ALGORITHM` | JWT signing algorithm (default `HS256`) |
   | `JWT_ACCESS_EXPIRE_MINUTES` | Access token lifetime, in minutes |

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

## Running with Docker

The stack (API + Postgres) can also be run via Docker Compose — no local Python/uv/Postgres install required.

1. **Configure environment variables**

   ```bash
   cp .env.example .env
   ```

   `docker-compose.yml` overrides `DATABASE_URL` to point at the `db` service, so you only need to set the remaining values (`JWT_SECRET_KEY`, `ALLOWED_ORIGINS`, etc.) in `.env`.

2. **Build and start the stack**

   ```bash
   docker compose up --build
   ```

   This starts a `postgres:16-alpine` container, waits for it to report healthy, then builds and starts the API container. The API's entrypoint (`entrypoint.sh`) runs `alembic upgrade head` before starting `uvicorn`, so the schema is always up to date on boot.

3. **Verify**

   ```bash
   curl http://localhost:8000/health/db
   ```

4. **Common commands**

   ```bash
   docker compose up -d          # start in the background
   docker compose logs -f api    # tail API logs
   docker compose down           # stop and remove containers
   docker compose down -v        # also wipe the Postgres volume
   ```

   To run a one-off Alembic command inside the container (e.g. generate a migration against the containerized DB):

   ```bash
   docker compose exec api alembic revision --autogenerate -m "describe the change"
   ```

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

## AI engine

`ai/engine.py` exposes a single `ai_engine` instance (`from ai import ai_engine`) for text generation. It tries **Gemini first**; on any failure it transparently falls back to **OpenAI**. If both fail, it raises `ai.AIEngineError`.

```python
from ai import ai_engine, AIEngineError

try:
    text = await ai_engine.generate_text("Summarize this ticket", system_instruction="Be concise.")
except AIEngineError:
    ...  # both providers failed
```

Configure via `.env`:

| Variable | Description |
|---|---|
| `GEMINI_API_KEY` | Gemini API key (primary provider) |
| `GEMINI_MODEL` | Gemini model name (default `gemini-2.0-flash`) |
| `OPENAI_API_KEY` | OpenAI API key (fallback provider) |
| `OPENAI_MODEL` | OpenAI model name (default `gpt-4.1-mini`) |

## Project structure

```
api/
  database.py           # SQLAlchemy async engine, session factory, Base
  response.py            # Shared response helpers
  v1/
    dependencies/          # Reusable FastAPI dependencies (e.g. auth guards)
    middlewares/          # Error handlers, request logging
    models/               # SQLAlchemy ORM models
    routes/               # FastAPI routers
    schemas/              # Pydantic request/response schemas
    services/             # Business logic, one class instance exported per file
    utils/                 # Config, logging, JWT, password hashing helpers
alembic/                 # Migration environment and versioned migrations
ai/                       # AI engine: Gemini primary, OpenAI fallback (see "AI engine" above)
main.py                   # FastAPI app entrypoint
Dockerfile                # Multi-stage build (uv-managed venv) for the API
docker-compose.yml        # API + Postgres for local/dev use
entrypoint.sh              # Runs pending migrations, then starts uvicorn
```
