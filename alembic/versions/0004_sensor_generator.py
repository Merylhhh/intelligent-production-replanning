"""Ajouter la source de secours et sa vérité terrain."""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_sensor_source", "sensor_readings", type_="check")
    op.create_check_constraint("ck_sensor_source", "sensor_readings",
                               "source IN ('SIMULATED','IMPORTED','WOKWI','GENERATOR')")
    op.add_column("sensor_readings", sa.Column("fault_label", sa.String(length=20), nullable=True))
    op.add_column("sensor_readings", sa.Column("fault_id", sa.String(length=100), nullable=True))
    op.create_index("ix_sensor_readings_fault_id", "sensor_readings", ["fault_id"])


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM sensor_readings WHERE source='GENERATOR' LIMIT 1")).first():
        raise RuntimeError("Impossible de revenir en arrière : des mesures GENERATOR existent.")
    op.drop_index("ix_sensor_readings_fault_id", table_name="sensor_readings")
    op.drop_column("sensor_readings", "fault_id")
    op.drop_column("sensor_readings", "fault_label")
    op.drop_constraint("ck_sensor_source", "sensor_readings", type_="check")
    op.create_check_constraint("ck_sensor_source", "sensor_readings",
                               "source IN ('SIMULATED','IMPORTED','WOKWI')")
