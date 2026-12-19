# The API container for Google Cloud Run (docs/architecture.md, "Deployment").
# Build from the repo root:  docker build -t mtg_api .
# Base images are pinned by digest, like the GitHub Actions: a moved tag cannot change what
# ships. Upgrade by pulling the new tag and copying its digest here.

# ---- build: install the locked dependencies into a virtual environment ----
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend

# Dependencies first, so a code-only change reuses this layer.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/app ./app
RUN uv sync --frozen --no-dev

# ---- runtime: no uv, no compilers, not root ----
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /app/backend
COPY --from=build --chown=root:root /app/backend /app/backend

ENV PATH="/app/backend/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8080
USER app
EXPOSE 8080

# --proxy-headers: Google's front end ends TLS and sets X-Forwarded-Proto, so the HTTPS rule
# sees the original scheme. Allowing any forwarder is safe only because Cloud Run accepts
# traffic from its front end alone; the client IP for rate limits comes from
# TRUSTED_CLIENT_IP_HEADER, read in app/api/limits.py.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\" --proxy-headers --forwarded-allow-ips '*' --no-server-header"]
