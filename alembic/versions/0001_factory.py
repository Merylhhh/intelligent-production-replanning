"""Schema initial PostgreSQL, fige independamment des futurs modeles applicatifs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def key():
    return sa.Column("id",sa.String(100),primary_key=True)


def payload():
    return sa.Column("payload",JSONB,nullable=False)


def created():
    return sa.Column("created_at",sa.DateTime(timezone=True),nullable=False)


def upgrade():
    op.create_table("machines",key(),payload())
    op.create_table("molds",key(),payload())
    op.create_table("products",key(),sa.Column("mold_id",sa.String(100),sa.ForeignKey("molds.id"),nullable=False),payload())
    op.create_table("orders",key(),sa.Column("product_id",sa.String(100),sa.ForeignKey("products.id"),nullable=False),payload())
    op.create_table("production_operations",key(),sa.Column("order_id",sa.String(100),sa.ForeignKey("orders.id"),nullable=False,unique=True),payload())
    op.create_table("schedules",key(),sa.Column("revision",sa.Integer,nullable=False),
                    sa.Column("metadata_payload",JSONB,nullable=False),sa.Column("applied_id",sa.String(100)),
                    sa.CheckConstraint("revision >= 0",name="ck_revision"))
    op.create_table("events",key(),sa.Column("type",sa.String(40),nullable=False),
                    sa.Column("status",sa.String(20),nullable=False),payload(),
                    sa.Column("analysis",JSONB,nullable=False),created(),
                    sa.CheckConstraint("status IN ('NEW','ANALYZED','RESOLVED')",name="ck_event_status"))
    op.create_table("schedule_versions",key(),
                    sa.Column("schedule_id",sa.String(100),sa.ForeignKey("schedules.id"),nullable=False),
                    sa.Column("parent_id",sa.String(100),sa.ForeignKey("schedule_versions.id")),
                    sa.Column("event_id",sa.String(100),sa.ForeignKey("events.id")),
                    sa.Column("basis_revision",sa.Integer,nullable=False),
                    sa.Column("state",sa.String(20),nullable=False),
                    sa.Column("plan",JSONB,nullable=False),sa.Column("configuration",JSONB,nullable=False),
                    sa.Column("data_snapshot",JSONB,nullable=False),
                    sa.Column("kpis",JSONB,nullable=False),created(),
                    sa.CheckConstraint("state IN ('PROPOSED','ACCEPTED','REJECTED','FAILED')",name="ck_version_state"))
    op.create_foreign_key("fk_applied_version","schedules","schedule_versions",["applied_id"],["id"])
    op.create_table("machine_history",key(),
                    sa.Column("machine_id",sa.String(100),sa.ForeignKey("machines.id"),nullable=False),
                    sa.Column("event_id",sa.String(100),sa.ForeignKey("events.id"),nullable=False),payload())
    op.create_table("planning_validations",key(),
                    sa.Column("version_id",sa.String(100),sa.ForeignKey("schedule_versions.id"),nullable=False),
                    sa.Column("decision",sa.String(20),nullable=False),sa.Column("comment",sa.Text,nullable=False),created(),
                    sa.CheckConstraint("decision IN ('ACCEPT','REJECT')",name="ck_decision"))
    op.create_table("monitoring_alerts",key(),sa.Column("event_id",sa.String(100),sa.ForeignKey("events.id")),payload())


def downgrade():
    for table in ("monitoring_alerts","planning_validations","machine_history"):
        op.drop_table(table)
    op.drop_constraint("fk_applied_version","schedules",type_="foreignkey")
    for table in ("schedule_versions","events","schedules","production_operations","orders","products","molds","machines"):
        op.drop_table(table)
