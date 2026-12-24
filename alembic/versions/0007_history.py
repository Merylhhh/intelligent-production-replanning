"""Persist simulation runs, trace entries and order receipts."""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = depends_on = None


def upgrade():
    op.create_table("simulation_history",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("run_id", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("simulated_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("payload", JSONB(), nullable=False))


def downgrade():
    op.drop_table("simulation_history")
