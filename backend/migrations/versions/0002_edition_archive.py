"""Track reserved numbers, corrections and publication history independently of printing."""

import sqlalchemy as sa
from alembic import op

revision = "0002_edition_archive"
down_revision = "0001_print_jobs"
branch_labels = None
depends_on = None


def _state() -> sa.Enum:
    return sa.Enum(
        "building",
        "failed",
        "staged",
        "ready",
        name="publication_state",
        native_enum=False,
        create_constraint=True,
    )


def upgrade() -> None:
    op.create_table(
        "editions",
        sa.Column("number", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("format", sa.String(16), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("start_offset_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("end_offset_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("corrects", sa.BigInteger(), sa.ForeignKey("editions.number")),
        sa.Column("source_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("state", _state(), nullable=False),
        sa.Column("pdf_sha256", sa.String(64), unique=True),
        sa.Column("pages", sa.Integer()),
        sa.CheckConstraint("number > 0", name="positive_number"),
        sa.CheckConstraint("corrects < number", name="corrects_earlier"),
        sa.CheckConstraint("period_start < period_end", name="ordered_period"),
        sa.CheckConstraint(
            "(state IN ('building', 'failed') AND pdf_sha256 IS NULL AND pages IS NULL) OR "
            "(state IN ('staged', 'ready') AND pdf_sha256 IS NOT NULL AND pages IS NOT NULL "
            "AND pages BETWEEN 1 AND 3)",
            name="verified_pages",
        ),
    )
    op.create_index(
        "uq_regular_period_start",
        "editions",
        ["period_start"],
        unique=True,
        postgresql_where=sa.text("corrects IS NULL"),
    )
    op.create_table(
        "edition_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "edition_number", sa.BigInteger(), sa.ForeignKey("editions.number"), nullable=False
        ),
        sa.Column("state", _state(), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_edition_events_edition_number", "edition_events", ["edition_number"])


def downgrade() -> None:
    op.drop_table("edition_events")
    op.drop_table("editions")
