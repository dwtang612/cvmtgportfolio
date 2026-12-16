#!/usr/bin/env bash
# Open psql on the hosted Supabase database, using the psql inside the local Postgres
# container (docker compose up -d), so nothing extra is installed on this machine.
#
#   scripts/supabase_psql.sh                    interactive prompt, as the owner (postgres)
#   scripts/supabase_psql.sh < db/schema.sql    run a file; stops at the first error
#   SUPABASE_DB_ROLE=mtg_app scripts/supabase_psql.sh   log in as another role
#
# Reads two settings from the repo's .env (git-ignored), neither of them secret:
#   SUPABASE_URL=https://<ref>.supabase.co
#   SUPABASE_POOLER_HOST=<host from Supabase: Connect, Session pooler>
#
# The password is asked for on every run, from the terminal (never from a redirected file),
# and handed to the container through the environment: it is not saved, not echoed, not in
# shell history, and not on any command line `ps` can see.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
env_file="${SUPABASE_ENV_FILE:-$repo_root/.env}"
container="mtg_deckbuilder_db"
role="${SUPABASE_DB_ROLE:-postgres}"

fail() {
    echo "supabase_psql: $*" >&2
    exit 1
}

# One KEY=value line from the env file, quotes stripped. The file is never sourced, so
# nothing else in it is run or exported.
env_value() {
    local line
    line="$(grep -E "^$1=" "$env_file" 2>/dev/null | tail -n 1)" || true
    line="${line#*=}"
    line="${line%\"}"
    line="${line#\"}"
    line="${line%\'}"
    line="${line#\'}"
    printf '%s' "$line"
}

[[ -f "$env_file" ]] || fail "no .env file at $env_file (copy .env.example)"
url="$(env_value SUPABASE_URL)"
host="$(env_value SUPABASE_POOLER_HOST)"
[[ -n "$url" ]] || fail "SUPABASE_URL is not set in .env"
[[ -n "$host" ]] || fail "SUPABASE_POOLER_HOST is not set in .env (Supabase: Connect, Session pooler, the host between @ and :5432)"

ref="${url#https://}"
ref="${ref%%.*}"
[[ "$ref" =~ ^[a-z0-9]+$ ]] || fail "SUPABASE_URL does not look like https://<ref>.supabase.co"
[[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || fail "SUPABASE_POOLER_HOST should be a bare host name, like aws-0-us-east-1.pooler.supabase.com"
[[ "$role" =~ ^[a-z_][a-z0-9_]*$ ]] || fail "SUPABASE_DB_ROLE is not a valid role name"

[[ "$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" == "true" ]] ||
    fail "the $container container is not running (docker compose up -d)"

{ : </dev/tty; } 2>/dev/null || fail "needs a terminal to ask for the password"
read -r -s -p "Supabase password for $role: " password </dev/tty
echo >&2
[[ -n "$password" ]] || fail "no password given"

conn="postgresql://${role}.${ref}@${host}:5432/postgres?sslmode=require"
if [[ -t 0 ]]; then
    PGPASSWORD="$password" exec docker exec -it -e PGPASSWORD "$container" psql "$conn" "$@"
else
    PGPASSWORD="$password" exec docker exec -i -e PGPASSWORD "$container" \
        psql -v ON_ERROR_STOP=1 "$conn" "$@"
fi
