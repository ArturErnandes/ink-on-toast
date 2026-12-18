#!/bin/sh
# Run on the Docker host with "sh tests/test_compose.sh". Never read its .env or database.
set -eu
cd "$(dirname "$0")/.."
unset POSTGRES_PASSWORD COMPOSE_FILE PRINT_ENABLED PRINT_QUEUE

docker compose --env-file /dev/null -f docker-compose.yml config --quiet layout

# Resolve the profiles without starting either print service or opening a socket.
docker compose --env-file /dev/null -f docker-compose.yml --profile tools --profile printing \
    config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
offline = services["print"]
assert offline["network_mode"] == "none"
assert not offline.get("depends_on") and not offline.get("environment")
assert [v["target"] for v in offline["volumes"]] == ["/app/data/layout"]
assert offline["volumes"][0]["read_only"]
client = services["print-cups"]
assert client["environment"]["PRINT_ENABLED"] == "0"
assert client["environment"]["CUPS_SERVER"] == "/run/cups/cups.sock"
assert all(config["networks"][n]["internal"] for n in client["networks"])
volumes = {v["target"]: v for v in client["volumes"]}
assert volumes["/app/data/layout"]["read_only"]
assert not volumes["/run/cups/cups.sock"].get("bind", {}).get("create_host_path", False)
'

# Probe only the server entrypoint. Even a failed guard cannot start a real server.
probe_postgres() {
    docker compose --env-file /dev/null -p "toast-probe-$$" -f docker-compose.yml -f - \
        run --rm --no-deps -T postgres postgres --version <<'YAML'
services:
  postgres:
    networks: !reset []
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
