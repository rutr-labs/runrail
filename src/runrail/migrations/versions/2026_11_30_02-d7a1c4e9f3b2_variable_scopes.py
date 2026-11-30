"""where a variable is available, project variables, and what a run received

variables gains where it is available (everything, or chosen projects,
workflows and services), the project it belongs to when it is a project's own
variable, and when something last received it. Every existing row stays
available to everything.

A name used to be unique across the table. A project may now have its own
value for a name that also exists globally, so the rule becomes "unique among
the global ones, and unique within a project": two indexes in place of the
one constraint.

task_runs.received_json and service_sessions.received_json hold the names
(never the values) of the variables and secrets a task or service was started
with.
"""

import sqlalchemy as sa
from alembic import op

revision = "d7a1c4e9f3b2"
down_revision = "c5f9a2d8e1b6"
branch_labels = None
depends_on = None


def _new_columns() -> list[sa.Column]:
    return [
        sa.Column("project_id", sa.Integer, nullable=True),
        sa.Column("everything", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("places_json", sa.JSON, nullable=True),
        sa.Column("last_received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_received_run_id", sa.Integer, nullable=True),
    ]


def upgrade():
    if op.get_bind().dialect.name == "sqlite":
        # The old UNIQUE on name has no name of its own in SQLite, so the
        # table is rebuilt without it rather than altered.
        op.create_table(
            "variables_new",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("secret", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("value", sa.Text, nullable=False),
            sa.Column("key_id", sa.String(length=32), nullable=True),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            *_new_columns(),
            sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE",
                                    name="fk_variables_project_id"),
        )
        op.execute(
            "INSERT INTO variables_new (id, name, secret, value, key_id, description, "
            "created_at, updated_at, everything) "
            "SELECT id, name, secret, value, key_id, description, created_at, updated_at, 1 "
            "FROM variables")
        op.drop_table("variables")
        op.rename_table("variables_new", "variables")
    else:
        op.execute("ALTER TABLE variables DROP CONSTRAINT IF EXISTS variables_name_key")
        for column in _new_columns():
            op.add_column("variables", column)
        op.create_foreign_key("fk_variables_project_id", "variables", "projects",
                              ["project_id"], ["id"], ondelete="CASCADE")
    op.create_index("uq_variables_global_name", "variables", ["name"], unique=True,
                    sqlite_where=sa.text("project_id IS NULL"),
                    postgresql_where=sa.text("project_id IS NULL"))
    op.create_index("uq_variables_project_name", "variables", ["project_id", "name"], unique=True)
    with op.batch_alter_table("task_runs") as batch:
        batch.add_column(sa.Column("received_json", sa.JSON, nullable=True))
    with op.batch_alter_table("service_sessions") as batch:
        batch.add_column(sa.Column("received_json", sa.JSON, nullable=True))


def downgrade():
    with op.batch_alter_table("service_sessions") as batch:
        batch.drop_column("received_json")
    with op.batch_alter_table("task_runs") as batch:
        batch.drop_column("received_json")
    # Project variables have no place in the older table, and their names may
    # repeat a global one.
    op.execute("DELETE FROM variables WHERE project_id IS NOT NULL")
    op.drop_index("uq_variables_project_name", table_name="variables")
    op.drop_index("uq_variables_global_name", table_name="variables")
    with op.batch_alter_table("variables") as batch:
        batch.drop_constraint("fk_variables_project_id", type_="foreignkey")
        for name in ("last_received_run_id", "last_received_at", "places_json", "everything",
                     "project_id"):
            batch.drop_column(name)
        batch.create_unique_constraint("variables_name_key", ["name"])
