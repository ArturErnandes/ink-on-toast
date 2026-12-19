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

from .models import MODELS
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["probe", "run"])
    parser.add_argument("--threads", type=int, choices=[3, 4], default=3)
    parser.add_argument("--context", type=int, choices=[2048, 4096], default=2048)
    parser.add_argument("--model", choices=[m.key for m in MODELS])
    parser.add_argument("--name", type=_name, help="Separate series of measurements")
    args = parser.parse_args(argv)
    setup_logging(stderr_only=True)
    name = args.name or f"t{args.threads}-c{args.context}"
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
                "%s · %s · llama.cpp %s · %d threads · context %d · %s",
                args.stage,
                name,
                VERSION,
                args.threads,
                args.context,
                args.model or "all models",
            )
            failures = run(
                args.stage,
                weights,
                results / name,
                threads=args.threads,
                context=args.context,
                only=args.model,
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
