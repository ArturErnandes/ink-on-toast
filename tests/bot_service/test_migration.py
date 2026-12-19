import os
import subprocess
import sys

from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import Session

from common.news import ResearchRequest, Topic
from news import registry, research


def test_upgrade_from_news_and_downgrade_preserve_the_registry(
    isolated: tuple[Engine, str],
) -> None:
    db, schema = isolated

    def migrate(action: str, revision: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", action, revision],
            check=True,
            capture_output=True,
            env={**os.environ, "PGOPTIONS": f"-c search_path={schema}"},
        )

    migrate("upgrade", "0003_news_collection")
    before = set(inspect(db).get_table_names(schema=schema))
    registry.add_topic(db, "robots", "Роботы")
    research.submit(db, "existing", "Работа датчика")
    migrate("upgrade", "head")
    tables = set(inspect(db).get_table_names(schema=schema))
    assert before < tables
    assert {"bot_materials", "bot_dialogs", "bot_cursors"} <= tables - before
    from common.telegram import Dialog, Material

    with Session(db) as session:
        assert session.scalar(select(Dialog)) is None
        assert session.scalar(select(Material)) is None
        assert session.scalars(select(Topic)).one().key == "robots"
    migrate("downgrade", "0003_news_collection")
    assert set(inspect(db).get_table_names(schema=schema)) == before
    with Session(db) as session:
        assert session.scalars(select(ResearchRequest)).one().request_key == "existing"
        assert session.scalars(select(Topic)).one().key == "robots"
