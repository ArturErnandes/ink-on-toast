"""Idempotent owner requests, separate from forwarded content and reader preferences."""

from datetime import UTC

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from common.news import ResearchRequest

from . import NewsError, transaction

type Receipt = dict[str, str | int]


def _receipt(row: ResearchRequest) -> Receipt:
    return {
        "id": row.id,
        "state": row.state,
        "created_at": row.created_at.astimezone(UTC).isoformat(),
    }


def submit(db: Engine | Session, key: str, prompt: str, *, confirm_first: bool = False) -> Receipt:
    """Use the immutable delivery ID, never the prompt, as an idempotency key."""
    prompt = prompt.strip()
    if (
        not key.strip()
        or len(key) > 128
        or not prompt
        or len(prompt) > 12000
        or "\x00" in key + prompt
    ):
        raise NewsError("Invalid request key or prompt.")
    with transaction(db) as session:
        session.execute(
            insert(ResearchRequest)
            .values(
                request_key=key, prompt=prompt, state="unconfirmed" if confirm_first else "queued"
            )
            .on_conflict_do_nothing(index_elements=[ResearchRequest.request_key])
        )
        row = session.scalars(
            select(ResearchRequest).where(ResearchRequest.request_key == key)
        ).one()
        if row.prompt != prompt:
            raise NewsError("That request key was already used for another prompt.")
        return _receipt(row)


def _change(db: Engine | Session, request_id: int, action: str) -> Receipt:
    with transaction(db) as session:
        row = session.get(ResearchRequest, request_id, with_for_update=True)
        if row is None:
            raise NewsError("Unknown research request.")
        if action == "confirm" and row.state in ("unconfirmed", "queued"):
            row.state = "queued"
        elif action == "cancel" and row.state != "published":
            row.state = "cancelled"
        else:
            raise NewsError("This request cannot change state.")
        return _receipt(row)


def confirm(db: Engine, request_id: int) -> Receipt:
    return _change(db, request_id, "confirm")


def cancel(db: Engine | Session, request_id: int) -> Receipt:
    return _change(db, request_id, "cancel")


def requests(db: Engine, limit: int) -> list[Receipt]:
    with Session(db) as session:
        query = select(ResearchRequest).order_by(ResearchRequest.id.desc()).limit(limit)
        return [_receipt(row) for row in session.scalars(query)]


def next_request(db: Engine, *, ready: bool = False) -> Receipt | None:
    """Peek at one request. Selection never consumes that request or publishes it."""
    state = "ready" if ready else "queued"
    query = select(ResearchRequest).where(ResearchRequest.state == state)
    with Session(db) as session:
        first = session.scalar(query.order_by(ResearchRequest.id).limit(1))
        return _receipt(first) if first else None


def details(db: Engine, request_id: int) -> Receipt:
    with Session(db) as session:
        row = session.get(ResearchRequest, request_id)
        if row is None:
            raise NewsError("Unknown research request.")
        return {**_receipt(row), "prompt": row.prompt}
