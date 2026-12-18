"""The upgrade extends, but never rewrites, the delivery ledger."""

import os

import pytest
from sqlalchemy import create_engine, inspect

from common.database import database_url


@pytest.mark.skipif("POSTGRES_HOST" not in os.environ, reason="Requires PostgreSQL")
def test_archive_schema_is_migrated() -> None:
    engine = create_engine(database_url())
    try:
        schema = inspect(engine)
        assert {"editions", "edition_events", "print_jobs"} <= set(schema.get_table_names())
        assert schema.get_pk_constraint("editions")["constrained_columns"] == ["number"]
        assert schema.get_pk_constraint("print_jobs")["constrained_columns"] == ["issue_number"]
        assert schema.get_foreign_keys("edition_events")[0]["referred_table"] == "editions"
        assert schema.get_foreign_keys("editions")[0]["constrained_columns"] == ["corrects"]
    finally:
        engine.dispose()
