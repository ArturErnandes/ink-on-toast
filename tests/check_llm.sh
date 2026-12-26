#!/bin/sh
# Run as the Pi owner. Only Docker may require sudo. Never source the project .env.
set -eu
umask 077
cd "$(dirname "$0")/.."
unset COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES TELEGRAM_BOT_TOKEN TELEGRAM_OWNER_ID
unset POSTGRES_PASSWORD PRINT_ENABLED CUPS_SERVER
mode=${1:-help}
if [ "$#" -gt 0 ]; then shift; fi

hardware() {
    if command -v vcgencmd >/dev/null 2>&1; then
        vcgencmd measure_temp || true
        vcgencmd get_throttled || true
    fi
}

case "$mode" in
    status)
        hardware
        tail -n 15 data/llm/results/progress.log
        exit ;;
    prepare|check|probe|run|start) ;;
    *)
        echo 'Usage: sh tests/check_llm.sh prepare|check|probe|run|start|status'
        echo 'Use --suite writing on prepare and run for the second comparison.'
        echo 'Use --suite editorial for the third. Add --baseline writing-01 on probe/run/start to reuse 18 answers.'
        echo 'Use --suite factcheck --baseline editorial-01 for the fourth. Check validates all 24 controls offline.'
        echo 'Classic models: qwen25|vikhr|qwen35. Writing: qwen35|ruadapt4|qwen35_4b.'
        echo 'Trial options: --model KEY --threads 3|4 --context 2048|4096 --name ID'
        [ "$mode" = help ] && exit 0
        exit 1 ;;
esac

if [ "$(id -u)" = 0 ]; then
    echo 'Run as the project owner without sudo. Docker privileges are requested separately.' >&2
    exit 1
fi

for dir in data data/llm data/llm/models data/llm/results; do
    if [ -L "$dir" ]; then
        echo "Refusing a symlink for $dir" >&2
        exit 1
    fi
    mkdir -p "$dir"
done

elevate=
if ! docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
    elevate=sudo
fi
# Choose the container ceiling before sudo. Keep the classic trial at 2400 MiB.
suite=classic
previous=
for option in "$@"; do
    if [ "$previous" = --suite ]; then
        suite=$option
    elif [ "${option#--suite=}" != "$option" ]; then
        suite=${option#--suite=}
    fi
    previous=$option
done
compose_llm() {
    if [ "$suite" = writing ] || [ "$suite" = editorial ] || [ "$suite" = factcheck ]; then
        set -- -f tests/compose.llm-writing.yml "$@"
    fi
    $elevate docker compose --env-file /dev/null -p ink-llm-lab -f docker-compose.yml "$@"
}
offline() {
    compose_llm run --rm --no-deps -T --pull never --user "$(id -u):$(id -g)" "$@"
}
case "$mode" in
    prepare|check)
        df -h .
        hardware
        compose_llm --progress plain build llm
        offline --entrypoint python3 llm -c '
import argparse, os, pathlib, subprocess
from local_llm.report import TASKS
from local_llm.writing import TASKS as writing
from local_llm.editorial import TASKS as editorial
from local_llm.factcheck import TASKS as factcheck
from local_llm.comparison import check_control, compare
from local_llm.comparison_report import check_templates
check_templates()
assert os.getuid() != 0 and len(TASKS) == 37
assert len(writing) == 18 and all(t.story and not t.cards for t in writing)
assert len(editorial) == 24 and editorial[:18] == writing and callable(compare)
assert len(factcheck) == 32 and factcheck[:24] == editorial
active = {p.parent.name for p in pathlib.Path("/sys/class/net").glob("*/flags")
          if int(p.read_text(), 16) & 1}
assert active == {"lo"}, "Unexpected active network interface"
assert not any(key.startswith(("POSTGRES_", "TELEGRAM_", "CUPS_")) for key in os.environ)
assert not any(pathlib.Path(p).exists() for p in ("/app/.env","/run/cups/cups.sock","/var/run/docker.sock"))
assert not os.access("data/llm/models",os.W_OK) and os.access("data/llm/results",os.W_OK)
subprocess.run(["/app/llama-server","--version"],check=True)
options = argparse.ArgumentParser(allow_abbrev=False)
options.add_argument("--suite")
options.add_argument("--baseline")
args, _ = options.parse_known_args()
if args.suite == "factcheck" and args.baseline:
    try:
        drafts, errors = check_control(pathlib.Path("data/llm/results"), args.baseline)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(f"CONTROL OK · {args.baseline} · {drafts} drafts · {errors} historical errors")
print("LLM CHECK OK")' "$@"
        if [ "$mode" = prepare ]; then
            PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/backend" python3 -m local_llm.models "$@"
            echo 'LLM PREPARED'
        fi ;;
    probe|run)
        hardware
        trap hardware EXIT
        offline --name ink-llm-trial llm "$mode" "$@" ;;
    start)
        hardware
        offline --detach --name ink-llm-trial llm run "$@"
        echo 'Started. Check with sh tests/check_llm.sh status'
        echo 'Follow with tail -f data/llm/results/progress.log' ;;
esac
