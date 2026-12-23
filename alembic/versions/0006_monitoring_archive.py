"""Separate physical recovery, decision status and archive visibility."""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = depends_on = None


def upgrade():
    for table in ("events", "monitoring_alerts"):
        op.add_column(table, sa.Column("archived_at", sa.DateTime(timezone=True)))
        op.create_index("ix_visible_" + table, table, ["id"], postgresql_where=sa.text("archived_at IS NULL"))
    op.add_column("events", sa.Column("closed_at", sa.DateTime(timezone=True)))
    op.create_index("ix_reading_arrival", "sensor_readings", ["machine_id", "recorded_at"])
    op.create_index("ix_reading_recorded", "sensor_readings", ["recorded_at"])


def downgrade():
    op.drop_index("ix_reading_recorded", table_name="sensor_readings")
    op.drop_index("ix_reading_arrival", table_name="sensor_readings")
    op.drop_column("events", "closed_at")
    for table in ("events", "monitoring_alerts"):
        op.drop_index("ix_visible_" + table, table_name=table)
        op.drop_column(table, "archived_at")
