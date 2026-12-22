#!/bin/sh
# Run on the Docker host with "sh tests/test_compose.sh". Never read its .env or database.
set -eu
cd "$(dirname "$0")/.."
unset TELEGRAM_BOT_TOKEN TELEGRAM_OWNER_ID TELEGRAM_CUSTOM_EMOJI
unset POSTGRES_PASSWORD COMPOSE_FILE PRINT_ENABLED PRINT_QUEUE

docker compose --env-file /dev/null -f docker-compose.yml config --quiet layout

# Resolve the profiles without starting either print service or opening a socket.
docker compose --env-file /dev/null -f docker-compose.yml --profile tools --profile printing --profile telegram --profile llm \
    config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
lab = services["llm"]
assert lab["profiles"] == ["llm"] and lab["network_mode"]=="none"
assert lab["read_only"] and lab["cap_drop"] == ["ALL"]
assert not any(lab.get(k) for k in ("ports", "depends_on", "devices","environment","privileged"))
lab_mounts = {v["target"]: v for v in lab["volumes"]}
assert set(lab_mounts) == {"/app/data/llm/models", "/app/data/llm/results"}
assert lab_mounts["/app/data/llm/models"]["read_only"]
assert not lab_mounts["/app/data/llm/results"].get("read_only")
assert lab["mem_limit"] == lab["memswap_limit"]
assert int(lab["mem_limit"]) == 2400 * 2**20
news = services["news"]
assert news["profiles"] == ["tools"]
assert news["build"]["target"] == "news"
assert news["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
assert set(news["networks"]) == {"default"}
assert set(news["environment"]) == {
    "POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_DB", "POSTGRES_PASSWORD"
}
assert news["read_only"] and not news.get("volumes") and not news.get("ports")
bot = services["bot"]
assert bot["profiles"] == ["telegram"]
assert bot["build"]["target"] == "bot"
assert bot["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
assert set(bot["networks"]) == {"default"}
assert bot["read_only"] and not bot.get("volumes") and not bot.get("ports")
bot_vars = {"TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_ID", "TELEGRAM_CUSTOM_EMOJI"}
assert set(bot["environment"]) == set(news["environment"]) | bot_vars
assert not bot["environment"]["TELEGRAM_BOT_TOKEN"] and not bot["environment"]["TELEGRAM_OWNER_ID"]
assert all(not bot_vars.intersection(service.get("environment", {}))
           for name, service in services.items() if name != "bot")
archive = services["archive"]
assert archive["build"]["target"] == "archive"
assert archive["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
assert all(config["networks"][n]["internal"] for n in archive["networks"])
assert not any(k.startswith(("PRINT_", "CUPS_")) for k in archive["environment"])
archive_mounts = {v["target"]: v for v in archive["volumes"]}
assert set(archive_mounts) == {"/app/data/inbox", "/app/data/archive"}
assert archive_mounts["/app/data/inbox"]["read_only"]
assert not archive_mounts["/app/data/archive"].get("read_only", False)
assert all(not v["bind"].get("create_host_path", False) for v in archive_mounts.values())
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

docker compose --env-file /dev/null -f docker-compose.yml -f tests/compose.llm-writing.yml \
    --profile llm config --format json | python3 -c '
import json, sys
lab = json.load(sys.stdin)["services"]["llm"]
assert int(lab["mem_limit"]) == int(lab["memswap_limit"]) == 2560 * 2**20
assert lab["network_mode"] == "none" and lab["read_only"]
assert not lab.get("ports") and not lab.get("depends_on")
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
