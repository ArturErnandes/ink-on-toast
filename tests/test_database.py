import os

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from common import database


def test_connection_preserves_special_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    monkeypatch.setenv("POSTGRES_DB", "issues")
    monkeypatch.setenv("POSTGRES_USER", "reader")
    monkeypatch.setenv("POSTGRES_PASSWORD", "a@b:/c%#?")

    url = database.database_url()

    assert (url.host, url.database, url.username) == ("postgres", "issues", "reader")
    assert url.password == "a@b:/c%#?"
    assert "a@b" not in str(url)


@pytest.mark.parametrize("password", [None, ""])
def test_requires_password(monkeypatch: pytest.MonkeyPatch, password: str | None) -> None:
    if password is None:
        monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("POSTGRES_PASSWORD", password)

    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        database.database_url()


@pytest.mark.skipif("POSTGRES_HOST" not in os.environ, reason="Requires a running PostgreSQL")
def test_configured_database_is_at_migration_head() -> None:
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    engine = create_engine(database.database_url())
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == os.environ["POSTGRES_DB"]
        assert connection.scalar(text("SELECT current_user")) == os.environ["POSTGRES_USER"]
        assert inspect(connection).has_table("alembic_version")
        applied = MigrationContext.configure(connection).get_current_heads()
        assert set(applied) == set(scripts.get_heads())
