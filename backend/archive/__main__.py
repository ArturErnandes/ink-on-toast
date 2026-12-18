"""Archive verified issues locally. No command sends a job to the printer."""

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from common.database import database_url
from common.logger import get_logger, setup_logging

from . import catalog
from .files import ArchiveError
from .service import Archive


def _number(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("Expected a positive issue number")
    return number


def _limit(value: str) -> int:
    if not 1 <= int(value) <= 100:
        raise argparse.ArgumentTypeError("Expected a limit between 1 and 100")
    return int(value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive",
        description=__doc__,
        epilog=(
            "Place the JSON and its local images in data/inbox. Omit number for automatic "
            "assignment. A supplied number must match. Use next for the regular period "
            "start. Corrections keep the original period and receive a new number."
        ),
    )
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("next", help="Preview the next regular number and period start")
    listing = commands.add_parser("list", help="List newest editions first")
    listing.add_argument("--limit", type=_limit, default=20)
    listing.add_argument("--before", type=_number, metavar="NUMBER")
    commands.add_parser("show", help="Show history and matching delivery").add_argument(
        "number", type=_number
    )
    commands.add_parser(
        "pdf", help="Write the original PDF to stdout (use -T and redirect)"
    ).add_argument("number", type=_number)
    publish = commands.add_parser("publish", help="Archive a regular issue, assigning its number")
    publish.add_argument("issue", type=Path, help="Local JSON, e.g. data/inbox/issue.json")
    retry = commands.add_parser("retry", help="Resume a number, optionally amending a draft")
    retry.add_argument("number", type=_number)
    retry.add_argument("issue", nargs="?", type=Path)
    correct = commands.add_parser("correct", help="Publish a correction with a new number")
    correct.add_argument("number", type=_number, help="Ready issue to correct")
    correct.add_argument("issue", type=Path)
    return parser


def _run(archive: Archive, args: argparse.Namespace) -> object:
    if args.action == "next":
        slot = archive.next_issue()
        return {
            "number": slot.number,
            "period_start": slot.start.isoformat() if slot.start is not None else None,
            "reserved": slot.reserved,
        }
    if args.action == "list":
        return catalog.recent(archive.db, args.limit, args.before)
    if args.action == "show":
        return catalog.details(archive.db, args.number)
    if args.action == "pdf":
        if sys.stdout.isatty():
            raise ArchiveError("Redirect PDF output to a file and run Compose with -T.")
        return archive.release(args.number).pdf
    if args.action == "retry":
        edition = archive.retry(args.number, args.issue)
    else:
        corrects = args.number if args.action == "correct" else None
        edition = archive.publish(args.issue, corrects=corrects)
    return catalog.details(archive.db, edition.number)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    setup_logging(stderr_only=True)
    logger = get_logger("archive")
    try:
        engine = create_engine(database_url(), connect_args={"connect_timeout": 5})
        try:
            result = _run(Archive(engine, Path("data/archive")), args)
            if isinstance(result, bytes):
                sys.stdout.buffer.write(result)
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        finally:
            engine.dispose()
    except ArchiveError as exc:
        logger.error("%s", exc)
    except OSError:
        logger.error("Check archive storage, file permissions and available space.")
    except (KeyError, RuntimeError, SQLAlchemyError):
        logger.error("Check the archive database settings, connection and migrations.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
