"""Modele relationnel PostgreSQL. Les payloads JSONB portent les contrats versions."""
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import String, Integer, ForeignKey, CheckConstraint, DateTime, Text, UniqueConstraint, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def identifier() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class MachineRow(Base):
    __tablename__ = "machines"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB)


class MoldRow(Base):
    __tablename__ = "molds"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB)


class ProductRow(Base):
    __tablename__ = "products"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    mold_id: Mapped[str] = mapped_column(ForeignKey("molds.id"))
    payload: Mapped[dict] = mapped_column(JSONB)


class OrderRow(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    payload: Mapped[dict] = mapped_column(JSONB)


class OperationRow(Base):
    __tablename__ = "production_operations"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), unique=True)
    payload: Mapped[dict] = mapped_column(JSONB)


class ScheduleRow(Base):
    __tablename__ = "schedules"
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default="factory")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    metadata_payload: Mapped[dict] = mapped_column(JSONB)
    applied_id: Mapped[str | None] = mapped_column(ForeignKey(
        "schedule_versions.id", use_alter=True, name="fk_applied_version"), nullable=True)
    __table_args__ = (CheckConstraint("revision >= 0", name="ck_revision"),)


class EventRow(Base):
    __tablename__ = "events"
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="NEW")
    payload: Mapped[dict] = mapped_column(JSONB)
    analysis: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    __table_args__ = (Index("ix_visible_events", "id", postgresql_where=text("archived_at IS NULL")),
                      CheckConstraint("status IN ('NEW','ANALYZED','RESOLVED')",name="ck_event_status"),)


class VersionRow(Base):
    __tablename__ = "schedule_versions"
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    schedule_id: Mapped[str] = mapped_column(ForeignKey("schedules.id"), default="factory")
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("schedule_versions.id"), nullable=True)
    event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"), nullable=True)
    basis_revision: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20))
    plan: Mapped[dict] = mapped_column(JSONB)
    configuration: Mapped[dict] = mapped_column(JSONB)
    data_snapshot: Mapped[dict] = mapped_column(JSONB)
    kpis: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    __table_args__ = (CheckConstraint("state IN ('PROPOSED','ACCEPTED','REJECTED','FAILED','SUPERSEDED')",name="ck_version_state"),)


class MachineHistoryRow(Base):
    __tablename__ = "machine_history"
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    machine_id: Mapped[str] = mapped_column(ForeignKey("machines.id"))
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"))
    payload: Mapped[dict] = mapped_column(JSONB)


class ValidationRow(Base):
    __tablename__ = "planning_validations"
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    version_id: Mapped[str] = mapped_column(ForeignKey("schedule_versions.id"))
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    __table_args__ = (CheckConstraint("decision IN ('ACCEPT','REJECT','UNDO')",name="ck_decision"),)


class AlertRow(Base):
    __tablename__ = "monitoring_alerts"
    __table_args__ = (Index("ix_visible_monitoring_alerts", "id", postgresql_where=text("archived_at IS NULL")),)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"), nullable=True)
    reading_id: Mapped[str | None] = mapped_column(ForeignKey('sensor_readings.id'),nullable=True,index=True)
    dedup_key: Mapped[str | None] = mapped_column(String(250),unique=True,nullable=True)
    policy: Mapped[dict] = mapped_column(JSONB,default=dict,server_default='{}')
    payload: Mapped[dict] = mapped_column(JSONB)


class SensorReadingRow(Base):
    __tablename__ = 'sensor_readings'
    id: Mapped[str] = mapped_column(String(100),primary_key=True)
    machine_id: Mapped[str] = mapped_column(ForeignKey('machines.id'),index=True)
    source: Mapped[str] = mapped_column(String(20))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),index=True)
    planning_time: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB)
    analysis: Mapped[dict] = mapped_column(JSONB)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc))
    fault_label: Mapped[str | None] = mapped_column(String(20), nullable=True)
    fault_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    __table_args__ = (Index("ix_reading_arrival", "machine_id", "recorded_at"),
                      Index("ix_reading_recorded", "recorded_at"),
                      UniqueConstraint('machine_id','source','observed_at',name='uq_sensor_observation'),
                       CheckConstraint("source IN ('SIMULATED','IMPORTED','WOKWI','GENERATOR')",name='ck_sensor_source'),
                     CheckConstraint('planning_time >= 0',name='ck_sensor_time'))


class DetectorStateRow(Base):
    __tablename__ = 'sensor_detector_states'
    id: Mapped[str] = mapped_column(String(130),primary_key=True)
    machine_id: Mapped[str] = mapped_column(ForeignKey('machines.id'))
    source: Mapped[str] = mapped_column(String(20))
    last_reading_id: Mapped[str] = mapped_column(ForeignKey('sensor_readings.id'))
    last_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    config: Mapped[dict] = mapped_column(JSONB)
    state: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (UniqueConstraint('machine_id','source',name='uq_detector_stream'),)


class SimulationHistoryRow(Base):
    __tablename__ = "simulation_history"
    id: Mapped[str] = mapped_column(String(100), primary_key=True, default=identifier)
    kind: Mapped[str] = mapped_column(String(30))
    run_id: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    simulated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    payload: Mapped[dict] = mapped_column(JSONB)
