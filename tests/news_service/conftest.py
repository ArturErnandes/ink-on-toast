import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from common import archived_edition, news  # noqa: F401 - register fixture tables
from common.database import Base, database_url


@pytest.fixture
def isolated() -> Iterator[tuple[Engine, str]]:
    if "POSTGRES_HOST" not in os.environ:
        pytest.skip("Requires PostgreSQL")
    schema = f"news_test_{uuid4().hex}"
    engine = create_engine(
        database_url(), execution_options={"schema_translate_map": {None: schema}}
    )
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        yield engine, schema
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def db(isolated: tuple[Engine, str]) -> Engine:
    engine, _ = isolated
    Base.metadata.create_all(engine)
    return engine
