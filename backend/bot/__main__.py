"""Run the private Telegram bot or check database compatibility without Telegram."""

import argparse
import os
import re
import signal
from datetime import UTC, datetime
from threading import Event

from sqlalchemy import Engine, create_engine, delete, select
from sqlalchemy.exc import SQLAlchemyError

from common.archived_edition import Edition
from common.database import database_url
from common.logger import get_logger
from common.news import ResearchRequest, Source, SourceTopic, Topic
from common.print_job import PrintJob
from common.telegram import Cursor, Dialog, Material, MaterialKey

from .api import ApiError, TelegramApi
from .polling import connect

log = get_logger("bot")
type Settings = tuple[int, str, bool]


def settings() -> Settings:
    owner = os.getenv("TELEGRAM_OWNER_ID", "")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    custom = os.getenv("TELEGRAM_CUSTOM_EMOJI", "1")
    if not re.fullmatch(r"[1-9][0-9]{0,15}", owner) or int(owner) >= 2**52:
        raise ValueError("Set TELEGRAM_OWNER_ID to a positive numeric user ID.")
    if not re.fullmatch(r"[1-9][0-9]{0,18}:[A-Za-z0-9_-]{20,128}", token):
        raise ValueError("Set TELEGRAM_BOT_TOKEN in the local .env file.")
    if custom not in {"0", "1"}:
        raise ValueError("TELEGRAM_CUSTOM_EMOJI must be 0 or 1.")
    return int(owner), token, custom == "1"


def check(db: Engine) -> None:
    with db.connect() as conn:
        for model in (
            Cursor,
            Dialog,
            Material,
            MaterialKey,
            Topic,
            Source,
            SourceTopic,
            ResearchRequest,
            Edition,
            PrintJob,
        ):
            conn.execute(select(model).limit(0))


def serve(db: Engine, config: Settings, stopped: Event) -> int:
    owner, token, custom = config
    api = TelegramApi(token)
    runner = None
    delay = 1
    while not stopped.is_set():
        retry_after = 0
        try:
            if runner is None:
                # Expiration does not depend on getMe or a working Internet connection.
                with db.begin() as conn:
                    conn.execute(delete(Dialog).where(Dialog.expires_at <= datetime.now(UTC)))
                runner = connect(db, api, owner, custom=custom)
                runner.wait = stopped.wait
                log.info("Telegram polling started.")
            runner.poll()
            delay = 1
            continue
        except ApiError as exc:
            if exc.code in (401, 403, 404, 409):
                log.error("Polling stopped (%d). Check token, webhook and other pollers.", exc.code)
                return 1
            retry_after = exc.retry_after
            log.warning("Telegram unavailable (%d). Retrying.", exc.code)
        except SQLAlchemyError:
            log.warning("Database unavailable. Retrying the unconfirmed update.")
        stopped.wait(max(delay, retry_after))
        delay = min(30, delay * 2)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bot", description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="Check local settings and schema only")
    args = parser.parse_args(argv)
    config = None
    if not args.check or os.getenv("TELEGRAM_OWNER_ID") or os.getenv("TELEGRAM_BOT_TOKEN"):
        try:
            config = settings()
        except ValueError as exc:
            log.error("%s", exc)
            return 2
    try:
        db = create_engine(
            database_url(),
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"connect_timeout": 8},
        )
    except (KeyError, RuntimeError, SQLAlchemyError):
        log.error("Check PostgreSQL settings.")
        return 2
    try:
        check(db)
        if args.check:
            log.info("Bot offline check passed. No Telegram requests.")
            return 0
        assert config is not None
        stopped = Event()
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        signal.signal(signal.SIGINT, lambda *_: stopped.set())
        return serve(db, config, stopped)
    except SQLAlchemyError:
        log.error("Check the database connection and run migrations.")
        return 1
    except Exception as exc:
        # Never log tracebacks containing personal text, upstream payloads or database URLs.
        log.error("Bot stopped (%s).", type(exc).__name__)
        return 1
    finally:
        db.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
