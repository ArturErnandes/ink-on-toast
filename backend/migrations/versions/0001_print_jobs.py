"""Reserve each edition once and track its CUPS job independently of layout."""

import sqlalchemy as sa
from alembic import op

revision = "0001_print_jobs"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "print_jobs",
        sa.Column("issue_number", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("pdf_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("printer", sa.String(127), nullable=False),
        sa.Column("token", sa.Uuid(), nullable=False),
        sa.Column("cups_job_id", sa.Integer()),
        sa.Column(
            "state",
            sa.Enum(
                "submitting",
                "unknown",
                "pending",
                "held",
                "processing",
                "stopped",
                "canceled",
                "aborted",
                "completed",
                "completed_with_warnings",
                "completed_with_errors",
                name="print_state",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("release_pending", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("issue_number > 0", name="positive_issue"),
        sa.CheckConstraint("cups_job_id > 0", name="positive_job"),
        sa.CheckConstraint("NOT release_pending OR cups_job_id IS NOT NULL", name="known_job"),
    )


def downgrade() -> None:
    op.drop_table("print_jobs")
