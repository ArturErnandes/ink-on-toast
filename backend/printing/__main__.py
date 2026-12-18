"""Check a published issue offline by default. Only --submit can change the queue."""

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from common.database import database_url
from common.logger import get_logger
from common.print_job import PrintJob, State

from .delivery import DeliveryError, status, submit
from .release import ReleaseError, load_release
from .spool import CupsQueue, QueueError


def _report(job: PrintJob) -> int:
    logger = get_logger("printing")
    success = job.state in (State.PENDING, State.PROCESSING, State.COMPLETED)
    log = logger.info if success else logger.warning
    log(
        "Issue %03d: CUPS job %s, state %s.",
        job.issue_number,
        job.cups_job_id or "unknown",
        job.state.value,
    )
    if job.state in (State.HELD, State.UNKNOWN):
        logger.warning("Check the existing job in CUPS. No automatic retry.")
    return 0 if success else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="printing", description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path, nargs="?", help="Published layout folder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--submit", action="store_true", help="Submit once with PRINT_ENABLED=1")
    mode.add_argument("--status", type=int, metavar="NUMBER", help="Reconcile an existing job")
    mode.add_argument("--printer-status", action="store_true", help="Check the CUPS queue only")
    args = parser.parse_args(argv)
    if args.status is not None and args.status <= 0:
        parser.error("Expected a positive issue number")
    if args.printer_status or args.status is not None:
        if args.folder is not None:
            parser.error("Status commands do not take a folder")
    elif args.folder is None:
        parser.error("Provide a layout folder to check or submit")

    logger = get_logger("printing")
    if args.submit and os.getenv("PRINT_ENABLED") != "1":
        logger.error("Submission disabled. Both PRINT_ENABLED=1 and --submit are required.")
        return 1
    try:
        issue = load_release(args.folder) if args.folder is not None else None
    except ReleaseError as exc:
        logger.error("%s", exc)
        return 1
    except (OSError, ValueError):
        logger.error("Could not read the PDF or parse report.json.")
        return 1
    if issue is not None and not args.submit:
        logger.info("Issue %03d: %d pages, A4, dry run. No job sent.", issue.number, issue.pages)
        return 0

    try:
        queue = CupsQueue.connect()
        if args.printer_status:
            queue.check()
            logger.info("Queue %s is accepting jobs.", queue.name)
            return 0
        engine = create_engine(database_url(), connect_args={"connect_timeout": 5})
        try:
            if issue is None:
                return _report(status(engine, args.status, queue))
            return _report(submit(engine, issue, queue))
        finally:
            engine.dispose()
    except (QueueError, DeliveryError) as exc:
        logger.error("%s", exc)
    except (KeyError, RuntimeError, SQLAlchemyError):
        logger.error("Check the print database settings, connection and migrations.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
