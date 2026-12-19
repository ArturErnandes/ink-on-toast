"""Add the news registry, source evidence and personal research queue."""

import sqlalchemy as sa
from alembic import op

revision = "0003_news_collection"
down_revision = "0002_edition_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "news_items",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("summary", sa.String(1600), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity"),
    )
    op.create_index("ix_news_items_received_at", "news_items", ["received_at"])
    op.create_table(
        "news_sources",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("priority", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("possible_gap", sa.Boolean(), nullable=True),
        sa.Column("last_error", sa.String(80), nullable=True),
        sa.Column("etag", sa.String(512), nullable=True),
        sa.Column("last_modified", sa.String(128), nullable=True),
        sa.CheckConstraint("priority BETWEEN 0 AND 100", name="source_priority"),
        sa.PrimaryKeyConstraint("key"),
        sa.UniqueConstraint("url"),
    )
    op.create_table(
        "news_topics",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "research_requests",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("request_key", sa.String(128), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "state IN ('unconfirmed', 'queued', 'ready', 'cancelled', 'published')",
            name="research_state",
        ),
        sa.CheckConstraint("length(trim(prompt)) > 0", name="research_has_prompt"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_key"),
    )
    op.create_index("ix_research_queue", "research_requests", ["state", "id"])
    op.create_table(
        "news_mentions",
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["news_items.id"],
        ),
        sa.ForeignKeyConstraint(
            ["source_key"],
            ["news_sources.key"],
        ),
        sa.PrimaryKeyConstraint("source_key", "item_id"),
    )
    op.create_index("ix_news_mentions_item_id", "news_mentions", ["item_id"])
    op.create_index("ix_news_mentions_published_at", "news_mentions", ["published_at"])
    op.create_table(
        "news_source_topics",
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column("topic_key", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_key"],
            ["news_sources.key"],
        ),
        sa.ForeignKeyConstraint(
            ["topic_key"],
            ["news_topics.key"],
        ),
        sa.PrimaryKeyConstraint("source_key", "topic_key"),
    )


def downgrade() -> None:
    op.drop_table("news_source_topics")
    op.drop_table("news_mentions")
    op.drop_table("research_requests")
    op.drop_table("news_topics")
    op.drop_table("news_sources")
    op.drop_table("news_items")
