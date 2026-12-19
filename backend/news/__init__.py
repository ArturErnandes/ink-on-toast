"""Collect editorial candidates locally. No publication or delivery side effects."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine
from sqlalchemy.orm import Session


class NewsError(Exception):
    """A safe diagnostic for the operator. Never include personal text or credentials."""


@contextmanager
def transaction(db: Engine | Session) -> Iterator[Session]:
    """Join the caller's transaction when recording a Telegram update."""
    if isinstance(db, Session):
        yield db
        db.flush()
    else:
        with Session(db) as session, session.begin():
            yield session
