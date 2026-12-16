#!/usr/bin/env bash
# Start the backend for local development, from any folder:
#   scripts/dev_server.sh                  database up (if needed), then uvicorn on :8010
#   MTG_API_PORT=8020 scripts/dev_server.sh   another port
#   scripts/dev_server.sh --log-level debug   extra arguments go to uvicorn
#
# Starts the Docker database and waits until it is healthy, refuses a port that is already
# taken (saying which process holds it), then runs uvicorn with --reload. Ctrl+C stops the
# server; the database keeps running (`docker compose down` stops it, keeping its data).
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
port="${MTG_API_PORT:-8010}"

fail() {
    echo "dev_server: $*" >&2
    exit 1
}

[[ "$port" =~ ^[0-9]+$ ]] || fail "MTG_API_PORT must be a number"
command -v uv >/dev/null || fail "uv is not installed (https://docs.astral.sh/uv/)"
command -v docker >/dev/null || fail "docker is not installed"
docker info >/dev/null 2>&1 || fail "Docker is not running (start OrbStack or Docker Desktop)"

cd "$repo_root"
if [[ "$(docker inspect -f '{{.State.Health.Status}}' mtg_deckbuilder_db 2>/dev/null)" != "healthy" ]]; then
    echo "dev_server: starting the database..."
    docker compose up -d --wait db >/dev/null 2>&1 ||
        fail "the database did not become healthy (see: docker compose logs db)"
fi

if holder="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | awk 'NR == 2 { print $1 " (pid " $2 ")" }')" &&
    [[ -n "$holder" ]]; then
    fail "port $port is already in use by $holder; stop it, or set MTG_API_PORT"
fi

echo "dev_server: http://localhost:$port (card browser), http://localhost:$port/docs (API explorer)"
exec uv run --project backend uvicorn app.main:app --app-dir backend --port "$port" \
    --reload --reload-dir backend/app "$@"
