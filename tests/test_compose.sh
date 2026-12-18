#!/bin/sh
# Run on the Docker host with "sh tests/test_compose.sh". Never read its .env or database.
set -eu
cd "$(dirname "$0")/.."
unset POSTGRES_PASSWORD COMPOSE_FILE

docker compose --env-file /dev/null -f docker-compose.yml config --quiet layout

# Probe only the server entrypoint. Even a failed guard cannot start a real server.
probe_postgres() {
    docker compose --env-file /dev/null -p "toast-probe-$$" -f docker-compose.yml -f - \
        run --rm --no-deps -T postgres postgres --version <<'YAML'
services:
  postgres:
    network_mode: none
    volumes:
      - type: tmpfs
        target: /var/lib/postgresql/data
YAML
}

if reason=$(probe_postgres 2>&1); then
    echo "PostgreSQL accepted a missing password" >&2
    exit 1
fi
printf '%s\n' "$reason" | grep -q 'Set POSTGRES_PASSWORD'
POSTGRES_PASSWORD='test only' probe_postgres | grep -q 'PostgreSQL'
