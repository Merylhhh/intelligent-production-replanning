"""Record superseded proposals and undo decisions."""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = depends_on = None


def constraints(extended):
    for table, name, column, values in [
        ("schedule_versions", "ck_version_state", "state", ("PROPOSED", "ACCEPTED", "REJECTED", "FAILED", "SUPERSEDED")),
        ("planning_validations", "ck_decision", "decision", ("ACCEPT", "REJECT", "UNDO")),
    ]:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN {values if extended else values[:-1]}")


def upgrade():
    constraints(True)


def downgrade():
    for query in ("SELECT 1 FROM schedule_versions WHERE state='SUPERSEDED' LIMIT 1",
                  "SELECT 1 FROM planning_validations WHERE decision='UNDO' LIMIT 1"):
        if op.get_bind().scalar(sa.text(query)):
            raise RuntimeError("Historique incompatible avec la révision 0004.")
    constraints(False)
