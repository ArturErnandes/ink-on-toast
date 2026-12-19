#!/bin/sh
# Raspberry Pi smoke test. No .env, no credentials and no Chromium image.
set -eu
cd "$(dirname "$0")/.."
unset COMPOSE_FILE COMPOSE_PROFILES TELEGRAM_BOT_TOKEN TELEGRAM_OWNER_ID TELEGRAM_CUSTOM_EMOJI
export POSTGRES_DB=bot_check POSTGRES_USER=bot_check POSTGRES_PASSWORD=temporary-only
project="ink-bot-check-$(date +%s)-$$"

bot_check() {
    docker compose --env-file /dev/null -p "$project" --profile telegram \
        -f docker-compose.yml -f tests/compose.news-check.yml -f tests/compose.bot-check.yml "$@"
}

# Refuse to run if an override would expose the host database or an external network.
bot_check config --format json | python3 -c '
import json, sys
cfg = json.load(sys.stdin)
services = cfg["services"]
mounts = services["postgres"]["volumes"]
if (len(mounts) != 1 or mounts[0]["type"] != "tmpfs"
        or mounts[0]["target"] != "/var/lib/postgresql/data"
        or any(not n.get("internal") for n in cfg["networks"].values())
        or any(services[name].get("volumes") for name in ("bot", "bot-checks", "migrate"))
        or services["bot"]["environment"].get("TELEGRAM_BOT_TOKEN")):
    sys.exit("Expected a disposable database, internal networks and no token")
'
existing=$(bot_check ps -aq)
[ -z "$existing" ] || exit 1
trap 'bot_check down --rmi local' EXIT
bot_check --progress plain build bot bot-checks migrate
bot_check up -d --wait postgres
bot_check run --rm --no-deps -T migrate
bot_check run --rm --no-deps -T bot --check
bot_check run --rm --no-deps -T bot-checks
echo "BOT OK"
