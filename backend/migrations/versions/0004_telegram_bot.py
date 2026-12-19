"""Store owner materials, resumable Telegram dialogs and the polling cursor."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0004_telegram_bot"
down_revision = "0003_news_collection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bot_materials",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("url", sa.Text()),
        sa.Column("comment", sa.Text()),
        sa.Column("priority", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("removed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("kind IN ('post', 'link', 'idea')", name="material_kind"),
        sa.CheckConstraint("body <> '' OR url IS NOT NULL", name="material_content"),
    )
    op.create_table(
        "bot_material_keys",
        sa.Column("identity", sa.String(64), primary_key=True),
        sa.Column(
            "material_id",
            sa.BigInteger(),
            sa.ForeignKey("bot_materials.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    op.create_table(
        "bot_cursors",
        sa.Column("bot_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("offset", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "bot_dialogs",
        sa.Column("token", sa.String(24), primary_key=True),
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("actions", ARRAY(sa.Text()), nullable=False),
        sa.Column("prompt", sa.Text()),
        sa.Column("draft", sa.Text()),
        sa.Column("origin_id", sa.BigInteger()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_bot_dialogs_expires_at", "bot_dialogs", ["expires_at"])


def downgrade() -> None:
    op.drop_table("bot_dialogs")
    op.drop_table("bot_cursors")
    op.drop_table("bot_material_keys")
    op.drop_table("bot_materials")
