from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from common.archived_edition import Edition, EditionEvent  # noqa: F401 - register archive tables
from common.database import Base, database_url
from common.logger import setup_logging
from common.news import Item, Mention, ResearchRequest, Source, SourceTopic, Topic  # noqa: F401
from common.print_job import PrintJob  # noqa: F401 - register the table with Base.metadata
from common.telegram import Cursor, Dialog, Material, MaterialKey  # noqa: F401

setup_logging(stderr_only=True)

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
