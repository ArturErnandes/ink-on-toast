"""Manage local news sources and run one collection. Never print or contact Telegram."""

import argparse
import json
import logging
import sys
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError

from common.database import database_url
from common.logger import setup_logging

from . import NewsError, registry, research, web
from .collect import Report, collect
from .items import list_items
from .registry_input import read_registry

log = logging.getLogger("news")


def _date(value: str) -> datetime:
    try:
        when = datetime.fromisoformat(value)
        if when.utcoffset() is not None:
            return when.astimezone(UTC)
    except (ValueError, OverflowError):
        pass
    raise argparse.ArgumentTypeError("Include time and offset, e.g. 2026-12-18T10:00:00+03:00")


def _limit(value: str) -> int:
    if not 1 <= int(value) <= 500:
        raise argparse.ArgumentTypeError("Expected 1 to 500.")
    return int(value)


def _editable(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("key")
    parser.add_argument("--name")
    toggle = parser.add_mutually_exclusive_group()
    toggle.add_argument("--enable", action="store_true", dest="enabled")
    toggle.add_argument("--disable", action="store_false", dest="enabled")
    parser.set_defaults(enabled=None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="news", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser("init", help="Add only supplied records and preserve existing edits")
    seed.add_argument(
        "--stdin", action="store_true", help="Read topics, sources and channels as JSON from stdin"
    )
    seed.add_argument(
        "--channel",
        action="append",
        nargs=3,
        default=[],
        metavar=("USERNAME", "TOPIC", "PRIORITY"),
        help="Register only. Repeat once per channel.",
    )
    topics = commands.add_parser("topic", help="Manage interests").add_subparsers(
        dest="action", required=True
    )
    topics.add_parser("list")
    new_topic = topics.add_parser("add")
    new_topic.add_argument("key")
    new_topic.add_argument("name")
    _editable(topics.add_parser("set"))
    sources = commands.add_parser(
        "source", help="Manage sources and inspect checkpoints"
    ).add_subparsers(dest="action", required=True)
    sources.add_parser("list").add_argument("--key")
    new = sources.add_parser("add-feed", help="Add a public HTTPS RSS or Atom feed")
    new.add_argument("key")
    new.add_argument("name")
    new.add_argument("url")
    new.add_argument("topics", nargs="+")
    channel = sources.add_parser(
        "add-channel", help="Register a public username without connecting"
    )
    channel.add_argument("username")
    channel.add_argument("topic")
    channel.add_argument("--priority", type=int, default=0)
    edit = sources.add_parser("set")
    _editable(edit)
    edit.add_argument("--url", help="Replace RSS/Atom endpoint and reset its checkpoint")
    edit.add_argument("--topics", nargs="+", help="Replace the topic list")
    edit.add_argument("--priority", type=int, help="0 to 100, higher first")
    scan = commands.add_parser("collect", help="Read enabled sources once and report possible gaps")
    scan.add_argument(
        "--since",
        type=_date,
        help="Explicit start. Required before the first edition and first scan.",
    )
    scan.add_argument(
        "--source", action="append", default=[], metavar="KEY", help="Repeat to restrict this run"
    )
    listing = commands.add_parser("list", help="List saved articles and all their citations")
    listing.add_argument("--since", type=_date, help="Inclusive lower bound")
    listing.add_argument("--until", type=_date, help="Exclusive upper bound")
    listing.add_argument("--source", metavar="KEY", help="Items cited by this source")
    listing.add_argument("--topic", metavar="KEY", help="Filter by current source topics")
    listing.add_argument(
        "--by",
        choices=("published", "received"),
        default="published",
        help="Earliest publication (first receipt if unknown) or first receipt",
    )
    listing.add_argument("--limit", type=_limit, default=50)
    listing.add_argument("--offset", type=int, default=0)
    requests = commands.add_parser(
        "research", help="Local requests only. No external search."
    ).add_subparsers(dest="action", required=True)
    for command, desc in (
        ("add", "Queue an explicit request"),
        ("suggest", "Wait for confirmation"),
    ):
        add = requests.add_parser(command, help=desc + ". Read prompt from stdin.")
        add.add_argument("--key", help="Stable delivery ID for retries (default: new request)")
    for action in ("confirm", "cancel", "show"):
        requests.add_parser(action).add_argument("id", type=int)
    requests.add_parser("list").add_argument("--limit", type=_limit, default=50)
    requests.add_parser("next", help="Peek without consuming a request").add_argument(
        "--ready", action="store_true"
    )
    return parser


def _progress(report: Report) -> None:
    if report["status"] == "skipped" or report["error"] == "missing_since":
        return
    log.info(
        "%s %s, added %d, citations %d%s",
        report["key"],
        report["error"] or report["status"],
        report["added"],
        report["mentions"],
        ", possible gap" if report["possible_gap"] else "",
    )


def _requests(db: Engine, args: argparse.Namespace) -> object:
    if args.action in ("add", "suggest"):
        if sys.stdin.isatty():
            print("Enter a request and press Ctrl-D:", file=sys.stderr)
        return research.submit(
            db,
            args.key or str(uuid4()),
            sys.stdin.read(12002),
            confirm_first=args.action == "suggest",
        )
    if args.action == "next":
        return research.next_request(db, ready=args.ready)
    if args.action == "list":
        return research.requests(db, args.limit)
    if args.action == "confirm":
        return research.confirm(db, args.id)
    if args.action == "cancel":
        return research.cancel(db, args.id)
    return research.details(db, args.id)


def _run(db: Engine, args: argparse.Namespace) -> object:
    if args.command == "init":
        topics: dict[str, str] = {}
        sources: list[registry.SourceSpec] = []
        if args.stdin:
            if sys.stdin.isatty():
                raise NewsError("Redirect a registry JSON file to stdin.")
            topics, sources = read_registry(sys.stdin)
        try:
            sources.extend(
                registry.channel(user, topic, int(priority))
                for user, topic, priority in args.channel
            )
        except ValueError as exc:
            raise NewsError("Expected a numeric channel priority.") from exc
        count = registry.initialize(db, sources, topics=topics)
        return {"added": count, "total": len(registry.sources(db))}
    if args.command == "topic":
        if args.action == "add":
            registry.add_topic(db, args.key, args.name)
        elif args.action == "set":
            registry.edit_topic(db, args.key, name=args.name, enabled=args.enabled)
        return registry.topics(db)
    if args.command == "source":
        if args.action == "add-feed":
            registry.add_feed(db, args.key, args.name, args.url, args.topics)
        elif args.action == "add-channel":
            spec = registry.channel(args.username, args.topic, args.priority)
            registry.add_source(db, spec)
            return registry.sources(db, spec.key)
        elif args.action == "set":
            registry.edit_source(
                db,
                args.key,
                name=args.name,
                enabled=args.enabled,
                priority=args.priority,
                topics=args.topics,
                url=args.url,
            )
        return registry.sources(db, args.key)
    if args.command == "list":
        return list_items(
            db,
            since=args.since,
            until=args.until,
            by=args.by,
            source=args.source,
            topic=args.topic,
            limit=args.limit,
            offset=args.offset,
        )
    return _requests(db, args)


def main(argv: list[str] | None = None, *, db: Engine | None = None) -> int:
    args = _parser().parse_args(argv)
    setup_logging(stderr_only=True)
    managed = db is None
    try:
        if db is None:
            try:
                db = create_engine(database_url(), hide_parameters=True)
            except (KeyError, RuntimeError) as exc:
                raise NewsError("Configure PostgreSQL before using news.") from exc
        status = 0
        result: object
        if args.command == "collect":
            reports = collect(
                db, since=args.since, keys=args.source, fetch=web.fetch, progress=_progress
            )
            result = reports
            status = int(any(row["status"] == "failed" for row in reports))
        else:
            result = _run(db, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return status
    except NewsError as error:
        log.error("%s", error)
    except SQLAlchemyError:
        log.error("Check the database connection and migrations.")
    finally:
        if managed and db is not None:
            db.dispose()
    return 1


if __name__ == "__main__":
    sys.exit(main())
