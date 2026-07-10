# syntax=docker/dockerfile:1

# ---- builder: resolve deps and build the venv ----
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim /uv /uvx /bin/

# Build tools for any dependency without a prebuilt wheel for this platform/Python
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install dependencies first so this layer is cached until pyproject.toml/uv.lock change
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Now add the source and install the project itself
COPY . .
RUN uv sync --frozen --no-dev

# ---- runtime: slim image with just the built venv + source ----
FROM python:3.13-slim

RUN groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app

COPY --from=builder --chown=app:app /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER app

EXPOSE 8000

ENTRYPOINT ["./entrypoint.sh"]
