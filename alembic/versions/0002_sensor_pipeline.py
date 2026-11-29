"""Mesures, etat EWMA et trace de politique ; aucune suppression de donnees existantes."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('sensor_readings',
        sa.Column('id',sa.String(100),primary_key=True),
        sa.Column('machine_id',sa.String(100),sa.ForeignKey('machines.id'),nullable=False),
        sa.Column('source',sa.String(20),nullable=False),
        sa.Column('observed_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('planning_time',sa.Integer,nullable=False),
        sa.Column('payload',JSONB,nullable=False),sa.Column('analysis',JSONB,nullable=False),
        sa.Column('recorded_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('machine_id','source','observed_at',name='uq_sensor_observation'),
        sa.CheckConstraint("source IN ('SIMULATED','IMPORTED')",name='ck_sensor_source'),
        sa.CheckConstraint('planning_time >= 0',name='ck_sensor_time'))
    op.create_index('ix_sensor_readings_machine_id','sensor_readings',['machine_id'])
    op.create_index('ix_sensor_readings_observed_at','sensor_readings',['observed_at'])
    op.create_table('sensor_detector_states',
        sa.Column('id',sa.String(130),primary_key=True),
        sa.Column('machine_id',sa.String(100),sa.ForeignKey('machines.id'),nullable=False),
        sa.Column('source',sa.String(20),nullable=False),
        sa.Column('last_reading_id',sa.String(100),sa.ForeignKey('sensor_readings.id'),nullable=False),
        sa.Column('last_timestamp',sa.DateTime(timezone=True),nullable=False),
        sa.Column('config',JSONB,nullable=False),sa.Column('state',JSONB,nullable=False),
        sa.UniqueConstraint('machine_id','source',name='uq_detector_stream'))
    op.add_column('monitoring_alerts',sa.Column('reading_id',sa.String(100)))
    op.add_column('monitoring_alerts',sa.Column('dedup_key',sa.String(250)))
    op.add_column('monitoring_alerts',sa.Column('policy',JSONB,nullable=False,server_default=sa.text("'{}'::jsonb")))
    op.create_foreign_key('fk_alert_reading','monitoring_alerts','sensor_readings',['reading_id'],['id'])
    op.create_unique_constraint('uq_alert_dedup_key','monitoring_alerts',['dedup_key'])
    op.create_index('ix_monitoring_alerts_reading_id','monitoring_alerts',['reading_id'])


def downgrade():
    op.drop_index('ix_monitoring_alerts_reading_id',table_name='monitoring_alerts')
    op.drop_constraint('uq_alert_dedup_key','monitoring_alerts',type_='unique')
    op.drop_constraint('fk_alert_reading','monitoring_alerts',type_='foreignkey')
    for name in ('policy','dedup_key','reading_id'):
        op.drop_column('monitoring_alerts',name)
    op.drop_table('sensor_detector_states')
    op.drop_table('sensor_readings')
