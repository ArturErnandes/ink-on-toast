import os
import subprocess
import sys

from sqlalchemy import Engine, inspect, text


def test_upgrade_keeps_existing_editions_and_prints(isolated: tuple[Engine, str]) -> None:
    db, schema = isolated

    def migrate(action: str, target: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", action, target],
            env={**os.environ, "PGOPTIONS": f"-c search_path={schema}"},
            check=True,
            capture_output=True,
            text=True,
        )

    migrate("upgrade", "0002_edition_archive")
    before = set(inspect(db).get_table_names(schema=schema))
    assert {"editions", "print_jobs"} <= before
    with db.begin() as conn:
        conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        conn.execute(
            text(
                "INSERT INTO editions (number, date, format, period_start, period_end, "
                "start_offset_minutes, end_offset_minutes, source_sha256, state) "
                "VALUES (9, CURRENT_DATE, 'weekly', now() - interval '1 day', now(), "
                "0, 0, repeat('a', 64), 'building')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO print_jobs "
                "(issue_number, pdf_sha256, printer, token, state, release_pending) "
                "VALUES (9, repeat('b', 64), 'offline-test', gen_random_uuid(), 'held', false)"
            )
        )
    migrate("upgrade", "head")
    tables = set(inspect(db).get_table_names(schema=schema))
    assert {
        "news_sources",
        "news_topics",
        "news_items",
        "news_mentions",
        "research_requests",
    } <= tables - before
    assert before <= tables
    with db.connect() as conn:
        assert conn.scalar(text(f"SELECT number FROM {schema}.editions")) == 9
        assert conn.scalar(text(f"SELECT state FROM {schema}.print_jobs")) == "held"
        assert conn.scalar(text(f"SELECT count(*) FROM {schema}.news_sources")) == 0
        assert conn.scalar(text(f"SELECT count(*) FROM {schema}.news_topics")) == 0
    migrate("downgrade", "0002_edition_archive")
    assert set(inspect(db).get_table_names(schema=schema)) == before
    with db.connect() as conn:
        assert conn.scalar(text(f"SELECT number FROM {schema}.editions")) == 9
