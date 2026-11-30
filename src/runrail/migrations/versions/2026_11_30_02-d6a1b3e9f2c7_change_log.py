"""change log: who changed what, and who started a run

change_log holds one row per change to what RunRail is set up to do (see
runrail.changelog); workflow_runs.started_by names whoever started a run by
hand.
"""

import sqlalchemy as sa
from alembic import op

revision = "d6a1b3e9f2c7"
down_revision = "c5f9a2d8e1b6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "change_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("who", sa.String(length=128), nullable=False),
        sa.Column("token_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("thing_id", sa.Integer(), nullable=True),
        sa.Column("thing_name", sa.String(length=512), nullable=True),
        sa.Column("workflow_id", sa.Integer(), nullable=True),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    op.create_index(op.f("ix_change_log_at"), "change_log", ["at"])
    op.create_index(op.f("ix_change_log_workflow_id"), "change_log", ["workflow_id"])
    op.create_index("ix_change_log_kind_thing_id", "change_log", ["kind", "thing_id"])
    with op.batch_alter_table("workflow_runs") as batch:
        batch.add_column(sa.Column("started_by", sa.String(length=128), nullable=True))


def downgrade():
    with op.batch_alter_table("workflow_runs") as batch:
        batch.drop_column("started_by")
    op.drop_index("ix_change_log_kind_thing_id", table_name="change_log")
    op.drop_index(op.f("ix_change_log_workflow_id"), table_name="change_log")
    op.drop_index(op.f("ix_change_log_at"), table_name="change_log")
    op.drop_table("change_log")
