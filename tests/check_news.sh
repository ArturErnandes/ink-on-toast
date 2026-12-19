#!/bin/sh
# Disposable Pi / Docker check. Only --live with a supplied registry contacts sources.
set -eu
if [ "$#" -ne 0 ]; then
    if [ "$#" -ne 2 ] || [ "$1" != "--live" ] || [ ! -f "$2" ] || [ ! -s "$2" ]; then
        echo "Usage: sh tests/check_news.sh [--live path/to/private-registry.json]" >&2
        exit 2
    fi
    # Resolve relative paths before switching directories. No file is mounted into Docker.
    exec 3<"$2"
fi
cd "$(dirname "$0")/.."
unset COMPOSE_FILE COMPOSE_PROFILES
export POSTGRES_DB=news_check POSTGRES_USER=news_check POSTGRES_PASSWORD=temporary-only
project="ink-news-check-$(date +%s)-$$"

news_check() {
    docker compose --env-file /dev/null -f docker-compose.yml -f tests/compose.news-check.yml \
        -p "$project" "$@"
}

news_cli() {
    news_check run --rm --no-deps -T news "$@"
}

check_sql() {
    news_check exec -T postgres psql -XAt -v ON_ERROR_STOP=1 -U news_check -d news_check -c "$1"
}

# Abort before startup if Compose did not replace the host data mount.
news_check --profile tools config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
mounts = services["postgres"]["volumes"]
if (len(mounts) != 1 or mounts[0]["type"] != "tmpfs"
        or mounts[0]["target"] != "/var/lib/postgresql/data"
        or any(services[name].get("volumes") for name in ("news", "migrate"))):
    sys.exit("Expected a disposable database and no host mounts")
'
existing=$(news_check ps -aq)
[ -z "$existing" ] || exit 1
trap 'news_check --profile tools down --rmi local' EXIT
news_check --progress plain build news migrate
news_check up -d --wait postgres
news_check run --rm --no-deps -T migrate
news_cli init
[ "$(check_sql 'SELECT (SELECT count(*) FROM news_topics) + (SELECT count(*) FROM news_sources)')" = 0 ]
status=0
if [ "$#" -eq 0 ]; then
    news_cli topic add sample Sample >/dev/null
    news_cli source add-feed demo Demo https://lab.example/rss sample >/dev/null
    news_cli source add-channel sample_channel sample >/dev/null
    news_cli init
    [ "$(check_sql 'SELECT count(*) FROM news_sources')" = 2 ]
else
    news_cli init --stdin <&3
    exec 3<&-
    expected=$(check_sql "SELECT count(*) FROM news_sources WHERE kind <> 'telegram'")
    if [ "$expected" -eq 0 ]; then
        echo "Live check requires at least one web source." >&2
        exit 2
    fi
    since=$(python3 -c 'from datetime import datetime, timedelta, timezone
print((datetime.now(timezone.utc) - timedelta(days=1)).isoformat())')
    news_cli collect --since "$since" >/dev/null || status=$?
    news_cli list --since "$since" --by received --limit 3
    check_sql "SELECT 'sources=' || count(last_success_at)
        || ' failed=' || count(last_error)
        || ' items=' || (SELECT count(*) FROM news_items)
        || ' citations=' || (SELECT count(*) FROM news_mentions) FROM news_sources"
    [ "$(check_sql 'SELECT count(last_success_at) FROM news_sources')" = "$expected" ] || status=1
fi
[ "$(check_sql "SELECT count(last_attempt_at) FROM news_sources WHERE kind='telegram'")" = 0 ]
[ "$(check_sql 'SELECT (SELECT count(*) FROM editions) + (SELECT count(*) FROM print_jobs)')" = 0 ]
if [ "$status" != 0 ]; then
    echo "Incomplete collection. Check the source diagnostics above." >&2
    exit "$status"
fi
echo "NEWS OK"
