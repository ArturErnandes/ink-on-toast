"""Offline model trial. There is deliberately no download fallback in this command."""

import argparse
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path

from common.logger import setup_logging

from .models import SUITES, catalogue
from .trial import VERSION, exclusive, run

log = logging.getLogger("llm")


def _name(value: str) -> str:
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", value):
        raise argparse.ArgumentTypeError("Use up to 48 lowercase letters, digits, - or _.")
    return value


def main(
    argv: list[str] | None = None,
    *,
    weights: Path = Path("data/llm/models"),
    results: Path = Path("data/llm/results"),
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("stage", choices=["probe", "run"])
    parser.add_argument("--threads", type=int, choices=[3, 4], default=3)
    parser.add_argument("--context", type=int, choices=[2048, 4096], default=2048)
    parser.add_argument("--suite", choices=SUITES, default="classic")
    parser.add_argument("--model", help="Limit the run to one model in the selected suite")
    parser.add_argument("--name", type=_name, help="Separate series of measurements")
    parser.add_argument("--baseline", type=_name, help="Reuse a compatible earlier comparison")
    args = parser.parse_args(argv)
    keys = [m.key for m in catalogue(args.suite)]
    if args.model is not None and args.model not in keys:
        parser.error(f"Choose a model in {args.suite}: {', '.join(keys)}")
    if args.suite != "classic" and (args.threads, args.context) != (3, 2048):
        parser.error("Writing trials use 3 threads and a 2048-token context.")
    if args.suite in ("editorial", "factcheck"):
        prefix = f"{args.suite}-"
        args.name = args.name or f"{prefix}01"
        if not args.name.startswith(prefix) or args.name == args.baseline:
            parser.error(f"Choose a separate --name starting with {prefix}.")
        if args.suite == "factcheck" and not (args.baseline or "").startswith("editorial-"):
            parser.error("Fact checking requires --baseline editorial-01 or another editorial run.")
    elif args.baseline or (args.name or "").startswith(("editorial-", "factcheck-")):
        parser.error("Use --suite editorial or factcheck for paired trials.")
    setup_logging(stderr_only=True)
    prefix = "writing-" if args.suite == "writing" else ""
    name = args.name or f"{prefix}t{args.threads}-c{args.context}"
    start = time.monotonic()
    handler = None
    root = logging.getLogger()
    try:
        results.mkdir(parents=True, exist_ok=True)
        with exclusive(results):
            handler = logging.FileHandler(results / "progress.log", encoding="utf-8")
            handler.setFormatter(root.handlers[0].formatter)
            root.addHandler(handler)
            log.info(
                "%s · %s · llama.cpp %s · %d threads · context %d · %s · %s",
                args.stage,
                name,
                VERSION,
                args.threads,
                args.context,
                args.model or (keys[0] if len(keys) == 1 else "all models"),
                args.suite,
            )
            failures = run(
                args.stage,
                weights,
                results / name,
                threads=args.threads,
                context=args.context,
                only=args.model,
                suite=args.suite,
                baseline=args.baseline,
            )
            log.info("Report · data/llm/results/%s/report.md", name)
            if failures:
                log.warning(
                    "LLM %s completed · %d invalid answers · see diagnostics", args.stage, failures
                )
                return 2
            log.info("LLM %s OK · %.1f min", args.stage.upper(), (time.monotonic() - start) / 60)
            return 0
    except KeyboardInterrupt:
        log.warning("Interrupted. Repeat the same command to continue.")
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        log.error("%s", exc)
        return 1
    finally:
        if handler is not None:
            root.removeHandler(handler)
            handler.close()


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
