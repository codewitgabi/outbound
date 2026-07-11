# Architecture

## Overview

Outbound's backend is a FastAPI service with two cooperating halves:

- A conventional layered REST API (`api/`) for auth and Trip CRUD, backed by PostgreSQL via SQLAlchemy (async) and Alembic.
- An AI orchestration layer (`ai/`) that drives a tool-calling conversation to build up a `Trip`, implemented as a thin adapter on top of the same service layer the REST routes use — it has no privileged access path of its own.

```
┌─────────────┐     ┌──────────────────────────────┐     ┌─────────────┐
│   REST       │────▶│                              │◀────│  AI chat     │
│   routes     │     │   services/  (business logic) │     │  orchestrator│
└─────────────┘     │   — the only DB-writing layer  │     └─────────────┘
                     └──────────────┬───────────────┘
                                    │
                             ┌──────▼──────┐
                             │  models/     │
                             │  (SQLAlchemy)│
                             └──────┬──────┘
                                    │
                              ┌─────▼─────┐
                              │ PostgreSQL │
                              └───────────┘
```

## Layering (`api/`)

| Layer | Responsibility | Location |
|---|---|---|
| `models/` | SQLAlchemy ORM entities — schema and column-level constraints only | `api/v1/models/` |
| `schemas/` | Pydantic request/response contracts, field-level validation | `api/v1/schemas/` |
| `services/` | Business logic and every database mutation; one class per domain concern, exported as a module-level singleton | `api/v1/services/` |
| `routes/` | Thin HTTP adapters — parse request, call a service method, format the response envelope | `api/v1/routes/` |
| `dependencies/` | Reusable FastAPI `Depends()` guards (e.g. JWT auth) | `api/v1/dependencies/` |
| `utils/` | Cross-cutting infrastructure: config, logging, JWT, password hashing, custom OpenAPI generation | `api/v1/utils/` |

Rule enforced throughout: **routes never touch the database directly**, and **the AI layer never touches the database directly** — both go through `services/`. This is what makes `PATCH /trips/{id}` and an AI-confirmed proposal share identical validation (`TripService.update_trip_fields`) rather than two implementations that could drift.

`api/database.py` owns the async engine, session factory, and the `get_db()` dependency every route/service call chain is injected with. `api/response.py` defines the shared success/error envelope (`{success, status_code, message, data}`) and the `SuccessResponse[T]` generic used to document it in OpenAPI. `api/v1/middlewares/errors.py` centralizes exception → HTTP response mapping (validation errors, SQLAlchemy errors, generic exceptions) so routes never format errors themselves.

## Data model

```
User ──1:N── Trip ──1:N── TripEvent
                 └──1:N── TripProposal

Location  (standalone reference table, no FK — looked up by IATA code/city/country)
```

- **`User`** — auth identity (email + argon2 hash).
- **`Trip`** — the central object. Fields: `name`, `origin`, `destinations` (JSON list of `{iata_code, city, country}`), `start_date`/`end_date`, `travelers`, `budget`, `currency`, `preferences` (JSON tag list), `itinerary` (JSON `{summary, source}`), `status` (native Postgres enum: `draft → planning → booking → preparing → travelling → completed`, plus `cancelled`).
- **`TripEvent`** — append-only audit log, one row per lifecycle change *or* AI tool call (`event_type` discriminates: `status_changed`, `fields_updated`, `proposal_created/confirmed/rejected`, `ai_tool_call`, `chat_message`). Doubles as both the Trip audit trail and the AI observability log, and as the storage for recent conversation turns (`chat_message` rows queried back into the model's context each turn).
- **`TripProposal`** — staging table for AI-gathered fields awaiting user confirmation. At most one `pending` proposal per trip; new fields merge into it rather than creating additional rows.
- **`Location`** — static, seeded (via migration) reference table of IATA airport codes used for destination/origin verification.

Status transitions are validated by an explicit graph (`TRIP_STATUS_TRANSITIONS` in `TripService`) — not a database constraint, not a model decision — checked in code before any status write.

## AI orchestration (`ai/`)

```
ai/
  engine.py        # Gemini-primary / OpenAI-fallback client, text + tool-calling
  tools/
    schema.py        # ToolSpec/ToolCall/AgentTurnResult — canonical tool representation,
                      # adapted to each provider's function-calling format
    trip_tools.py     # Tool implementations — thin wrappers around api/v1/services/*
  agent/
    prompts.py        # Versioned system prompt (kept separate from code, like a config)
    orchestrator.py    # The tool-calling loop; the only module that knows both
                        # the AI SDKs and the Trip domain at once
```

**`ai_engine`** is domain-agnostic: it knows how to call Gemini or OpenAI, normalize their tool-call responses into one shape (`AgentTurnResult`), and fall back from one provider to the other on failure. It has no knowledge of `Trip`.

**Tools** (`verify_location`, `stage_proposal`, `confirm_proposal`, `reject_proposal`, `start_booking`) are the only bridge between the model and the database, each a thin handler calling into `api/v1/services/`. Two tiers of privilege:
- *Read/stage* tools (`verify_location`, `stage_proposal`) the model can call freely — read-only lookups or writes to the non-authoritative staging table.
- *Commit* tools (`confirm_proposal`, `start_booking`) write to the live `Trip`, gated entirely by the system prompt to fire only immediately after explicit user confirmation in the conversation.

**The orchestrator** (`run_trip_chat`) drives one HTTP request's worth of conversation: persists the incoming message, rebuilds a *relevant slice* of context (recent chat turns + the trip's current DB state + any pending proposal, all re-queried fresh — never trusted from in-process memory), loops calling `ai_engine.generate_with_tools` and dispatching tool calls (bounded by `MAX_TOOL_ITERATIONS`), and streams progress the whole way via Server-Sent Events (`status`, `tool_call`, `tool_result`, `field_suggestion`, `message`, `proposal`, `trip_updated`, `itinerary`, `error`, `done`).

### Propose → confirm → commit

```
user message
     │
     ▼
verify_location (read-only)  ──▶  stage_proposal (writes TripProposal, not Trip)
     │                                        │
     │                              user reviews & responds
     │                                        │
     └──────────────────────────▶  confirm_proposal (writes Trip, re-validates
                                     everything through TripService)
```

This is the one pattern the whole AI layer is built around: the model can gather and stage as much as it wants, but only a separate, explicitly-triggered commit step — validated through the exact same code path a REST `PATCH` would use — ever mutates the live `Trip`.

## Request flow

**Plain REST** (e.g. `PATCH /trips/{id}`): route → `Depends(get_db)` + `Depends(CurrentUser)` → `TripService` method (validates, mutates, logs a `TripEvent`, commits) → response envelope.

**AI chat** (`POST /ai/chat`): route is itself an async-generator FastAPI endpoint (`response_class=EventSourceResponse`) → delegates immediately to `run_trip_chat`, which streams SSE frames as the orchestrator loop progresses → the underlying DB session stays open for the full duration of the stream (FastAPI's dependency exit stack wraps response sending, not just the handler call).

## Auth

Stateless JWT bearer tokens (`api/v1/utils/jwt_tokens.py`), argon2 password hashing, a DB-backed revocation list (`TokenBlocklist`) checked on every authenticated request so logout is real rather than relying solely on token expiry. `CurrentUser` (`api/v1/dependencies/auth.py`) is the single reusable dependency every protected route and the AI chat route both depend on.

## Persistence & migrations

Async SQLAlchemy 2.0 (`asyncpg` driver) against PostgreSQL. Alembic migrations are autogenerated from models, then hand-reviewed; `alembic/env.py` imports `api.v1.models` so every model is registered before autogenerate runs. Reference data (the IATA location seed set) is loaded via a dedicated data migration, separate from schema migrations.

## Observability

Structured JSON logging (`api/v1/utils/logger.py`) throughout, with a request-ID-tagged middleware (`LoggingMiddleware`) logging start/completion/failure of every HTTP request. `TripEvent` rows provide a queryable, per-trip audit trail independent of log aggregation.

## Deployment

Multi-stage `Dockerfile` (uv-managed venv, non-root runtime image) plus `docker-compose.yml` (API + Postgres). `entrypoint.sh` runs pending Alembic migrations before starting `uvicorn`, so the schema is always current on container start.

## Testing

`tests/` mirrors the `services` / `ai` / `routes` layering. Runs against a real Postgres instance with each test wrapped in a rolled-back SAVEPOINT transaction for isolation (no separate test database). AI provider calls are stubbed at the `ai_engine` boundary — no test makes a live Gemini/OpenAI call — so the tool-calling loop, the propose/merge/confirm state machine, and the "never touches the live Trip without confirmation" guarantee are all exercised deterministically.
