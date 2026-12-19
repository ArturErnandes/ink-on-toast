#!/bin/sh
# Disposable Pi / Docker check. --live contacts the public sources once.
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != "--live" ]; }; then
    echo "Usage: sh tests/check_news.sh [--live]" >&2
    exit 2
fi
unset COMPOSE_FILE COMPOSE_PROFILES
export POSTGRES_DB=news_check POSTGRES_USER=news_check POSTGRES_PASSWORD=temporary-only
project="ink-news-check-$(date +%s)-$$"

news_check() {
    docker compose --env-file /dev/null -f docker-compose.yml -f - -p "$project" "$@" <<'YAML'
services:
  postgres:
    volumes: !override
      - type: tmpfs
        target: /var/lib/postgresql/data
    restart: "no"
YAML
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
news_cli init --channel sample_one security 10 --channel sample_two tech 0 \
    --channel sample_three ai 0 --channel sample_four tech 0 --channel sample_five finance 0
news_cli init
[ "$(check_sql 'SELECT count(*) FROM news_sources')" = 39 ]
status=0
if [ "$#" -eq 1 ]; then
    since=$(python3 -c 'from datetime import datetime, timedelta, timezone
print((datetime.now(timezone.utc) - timedelta(days=1)).isoformat())')
    news_cli collect --since "$since" >/dev/null || status=$?
    news_cli list --since "$since" --by received --limit 3
    check_sql "SELECT 'sources=' || count(last_success_at)
        || ' failed=' || count(last_error)
        || ' items=' || (SELECT count(*) FROM news_items)
        || ' citations=' || (SELECT count(*) FROM news_mentions) FROM news_sources"
    [ "$(check_sql 'SELECT count(last_success_at) FROM news_sources')" = 34 ] || status=1
fi
[ "$(check_sql "SELECT count(last_attempt_at) FROM news_sources WHERE kind='telegram'")" = 0 ]
[ "$(check_sql 'SELECT (SELECT count(*) FROM editions) + (SELECT count(*) FROM print_jobs)')" = 0 ]
if [ "$status" != 0 ]; then
    echo "Incomplete collection. Check the source diagnostics above." >&2
    exit "$status"
fi
echo "NEWS OK"
