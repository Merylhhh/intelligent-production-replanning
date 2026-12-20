"""Autoriser le flux MQTT Wokwi."""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_sensor_source", "sensor_readings", type_="check")
    op.create_check_constraint("ck_sensor_source", "sensor_readings",
                               "source IN ('SIMULATED','IMPORTED','WOKWI')")


def downgrade():
    op.execute("DELETE FROM sensor_readings WHERE source = 'WOKWI'")
    op.drop_constraint("ck_sensor_source", "sensor_readings", type_="check")
    op.create_check_constraint("ck_sensor_source", "sensor_readings",
                               "source IN ('SIMULATED','IMPORTED')")
