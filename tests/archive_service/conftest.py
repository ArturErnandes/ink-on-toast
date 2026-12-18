import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text

from common.database import Base, database_url


@pytest.fixture
def manuscript(tmp_path: Path) -> Path:
    sample = Path(__file__).resolve().parents[2] / "examples/003"
    root = tmp_path / "input"
    shutil.copytree(sample / "art", root / "art")
    doc = json.loads((sample / "issue.json").read_bytes())
    del doc["number"]
    path = root / "incoming.json"
    path.write_text(json.dumps(doc, ensure_ascii=False))
    return path


@pytest.fixture
def db() -> Iterator[Engine]:
    if "POSTGRES_HOST" not in os.environ:
        pytest.skip("Requires PostgreSQL")
    # Multiple connections must see committed transitions without ever reading
    # or changing real editions, deliveries or the public history sequence.
    schema = f"archive_test_{uuid4().hex}"
    engine = create_engine(
        database_url(), execution_options={"schema_translate_map": {None: schema}}
    )
    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            Base.metadata.create_all(conn)
        try:
            yield engine
        finally:
            with engine.begin() as conn:
                Base.metadata.drop_all(conn)
                conn.execute(text(f"DROP SCHEMA {schema}"))
    finally:
        engine.dispose()
