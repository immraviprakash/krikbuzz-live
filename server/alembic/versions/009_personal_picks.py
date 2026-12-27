"""Index personal prediction reads without changing any stored outcomes."""

from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.create_index("picks_by_fan", "picks", ["uid", "cycle", "innings", "over_num"])


def downgrade():
    op.drop_index("picks_by_fan", table_name="picks")
