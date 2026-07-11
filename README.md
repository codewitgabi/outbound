# Outbound API

FastAPI service backed by PostgreSQL via SQLAlchemy (async) and Alembic migrations.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for design rationale, scaling notes, and answers to the assessment's technical review questions.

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

## Trip Service

The `Trip` is the central object (`api/v1/models/trip.py`). Lifecycle: `draft → planning → booking → preparing → travelling → completed`, with `cancelled` reachable from any non-terminal state. Transitions are validated by a deterministic graph in `TripService` (`api/v1/services/trip.py`) — never by the AI.

**A Trip can only be created via the AI chat flow** (`POST /ai/chat`) — there is no `POST /trips`. Once a trip exists, everything except confirming/rejecting an AI proposal is plain REST — confirmation happens entirely inside the conversation (see below), not via an endpoint:

| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/v1/ai/chat` | Start or continue an AI chat session (SSE). Starts a Draft trip on the first message; proposals are confirmed/rejected by the model itself, mid-conversation. |
| `GET` | `/api/v1/trips` | List the caller's trips |
| `GET` | `/api/v1/trips/{id}` | Get one trip (404 if missing or not yours) |
| `PATCH` | `/api/v1/trips/{id}` | Update fields directly (bypasses the AI, still fully validated) |
| `POST` | `/api/v1/trips/{id}/status` | Transition lifecycle status |
| `DELETE` | `/api/v1/trips/{id}` | Delete a trip |

### AI orchestration (propose → confirm → commit)

`POST /ai/chat` streams Server-Sent Events (`fastapi.sse.EventSourceResponse`) while `ai/agent/orchestrator.py` runs a tool-calling loop against `ai_engine` (Gemini-primary, OpenAI-fallback — same engine as above, extended with `generate_with_tools`). The model has five tools, each scoped to exactly what it needs (least privilege):

| Tool | What it does |
|---|---|
| `verify_location` | Read-only lookup against the seeded IATA reference table — ground truth, never the model's memory. |
| `stage_proposal` | Append-only *staging* write — creates/updates a `TripProposal` row. Never touches the live `Trip`. |
| `confirm_proposal` | Writes the proposal's fields to the live `Trip`. Re-validates them (same Pydantic schema and `TripService` code path as `PATCH /trips/{id}`) before committing. |
| `reject_proposal` | Discards a pending proposal. |
| `start_booking` | Moves a `planning` trip into `booking`. Just a status flip — no real booking integration. |

- **The model still can't commit on its own initiative.** `confirm_proposal`/`reject_proposal`/`start_booking` are gated entirely by the system prompt: the model may only call them right after the user has just given clear, explicit confirmation in the conversation (e.g. "yes", "confirm", "let's start booking") — the human-confirmation step guard.txt requires is the chat message itself, not a separate API call. The current pending proposal's exact `proposal_id` is re-injected into the model's context fresh on every turn (never trusted from chat memory), so it can't confirm the wrong thing or hallucinate an id.
- The agent won't propose anything until it has gathered the necessary fields — at least one verified destination, `start_date`, `end_date`, and `travelers` — asking follow-up questions one at a time until it does (`ai/agent/prompts.py`).
- A bare country ("Nigeria") is never accepted as a destination — `verify_location` returns multiple ambiguous matches, surfaced as a `field_suggestion` event (`select: "single" | "multiple"` + labeled options) so the client can prompt the user to pick.
- Once `confirm_proposal` succeeds and the necessary fields are complete, a short placeholder itinerary is generated automatically (plain `ai_engine.generate_text` — no tool-calling needed for a creative-writing step with no ground truth to check) and saved onto the trip in the same call — unless the user already staged their own itinerary, which is kept as-is.
- **Status transitions are deterministic, not model-decided.** The first successful `confirm_proposal` with the necessary fields present automatically moves the trip `draft → planning` (`TripService.transition_status`, same validated graph the REST `/status` endpoint uses) — the model doesn't choose this, it just happens as a consequence of the fields being complete. `planning → booking` only happens via the explicit `start_booking` tool call, itself gated on the user asking for it.
- Every tool call is logged to `trip_events` (input, output, provider) as an audit trail, regardless of which tool it was.
- SSE event types: `status` (what the agent is doing right now), `tool_call`, `tool_result`, `field_suggestion`, `message` (the agent's reply — sent as one complete event, not token-streamed), `proposal`, `trip_updated`, `itinerary`, `error`, `done`.

### Manual testing: `script/trip_chat_tester.html`

A self-contained, dependency-free HTML page for exercising the chat flow by hand — signup/login, send messages, watch every SSE event render live, click through `field_suggestion` options, and confirm/reject proposals. The Confirm/Reject buttons don't call any API directly — they just send a plain chat message ("Yes, please confirm this proposal.") on your behalf, exactly like typing it yourself, since that's genuinely how confirmation works now.

1. Start the API (`uv run uvicorn main:app --reload` or `docker compose up`).
2. Serve the tester over HTTP so its origin isn't blocked by CORS (opening it as a bare `file://` page usually won't work):
   ```bash
   cd script && python -m http.server 5500
   ```
   Then open `http://localhost:5500/trip_chat_tester.html`.
3. Make sure that origin is allowed — set `ALLOWED_ORIGINS=http://localhost:5500` in `.env` (or `*` for local testing only), then restart the API.
4. Sign up / log in from the sidebar, then just chat. The API base URL is editable in the sidebar if you're pointing at Docker or a different port.

Note: with `GEMINI_API_KEY`/`OPENAI_API_KEY` unset, the chat will correctly stream `status → error (ai_unavailable) → done` — that's the intended fallback-exhausted behavior, not a bug. Add real keys to see the full tool-calling flow.

## Testing

```bash
uv run pytest
```

Tests run against the real database in `DATABASE_URL` (see [Assumptions & tradeoffs](#assumptions--tradeoffs)), each wrapped in a rolled-back SAVEPOINT transaction for isolation — nothing persists. AI provider calls are stubbed (`unittest.mock.AsyncMock` on `ai_engine.generate_with_tools`); no test hits Gemini/OpenAI for real.

- `tests/services/` — `TripService` status-transition matrix, field validation, ownership scoping; `LocationService` search/verify.
- `tests/ai/` — tool-schema adapters (Gemini/OpenAI shape parity); the orchestrator's tool-call loop, asserting a proposal gets staged **without** the live `Trip` row ever changing.
- `tests/routes/` — full CRUD + auth + 404-not-leaked over HTTP (`httpx.AsyncClient` + `ASGITransport`, in-process, no server needed).

## Assumptions & tradeoffs

- **Location verification uses a small offline IATA dataset** (`api/v1/utils/location_seed_data.py`, ~100 airports, seeded via migration), not a live geocoding API. It's real, ground-truth data and fully deterministic/offline, but coverage is limited — a production build would swap `LocationService.search` for a real provider (Amadeus, Mapbox, etc.) behind the same interface.
- **`cancelled`** was added to the status lifecycle beyond the brief's suggested list — every real trip lifecycle needs an escape hatch from a non-terminal state.
- **The chat's final reply is sent as one complete SSE event, not token-streamed.** Status/tool-call events are streamed live (the actual requirement — visibility into what the agent is doing); token-level prose streaming was cut as scope, since it adds real complexity (provider-specific streaming + tool-call detection) for a UX nicety, not a correctness requirement.
- **`TripProposal` has no background expiry job** — `expires_at` is checked lazily on confirm/reject (marks `expired` if past due) rather than swept by a scheduled task. A real deployment would want a cron/worker for this (see "background job interface" — deliberately not built here to stay in scope).
- **Tests run against the real dev Postgres (Neon), not an isolated test DB.** Convenient for this exercise (no second DB to provision), but a live network dependency makes CI slower and occasionally flaky (seen: transient DNS/connection resets on a ~2-3 minute full run). A production setup would point tests at a local/ephemeral Postgres (e.g. `testcontainers` or a Docker Compose service).
- **`PATCH /trips/{id}` and AI-confirmed proposals share one validation path** (`TripService.update_trip_fields`) — deliberate, so business rules (date ordering, budget, IATA resolution) can't drift between the two entry points.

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
ai/
  engine.py                # Gemini-primary/OpenAI-fallback text + tool-calling engine
  tools/                   # Tool schema + adapters, trip-agent tool implementations
  agent/                   # System prompt + orchestration loop (ai/agent/orchestrator.py)
tests/                    # pytest — services, ai (stubbed), routes (in-process HTTP)
script/
  trip_chat_tester.html     # Standalone browser test client for the AI chat SSE flow
main.py                   # FastAPI app entrypoint
Dockerfile                # Multi-stage build (uv-managed venv) for the API
docker-compose.yml        # API + Postgres for local/dev use
entrypoint.sh              # Runs pending migrations, then starts uvicorn
```
