"""Legacy messages without a verified match stay unassigned."""

from alembic import op

revision = "010"
down_revision = "009"


def upgrade():
    op.execute("ALTER TABLE chat ADD COLUMN cycle bigint REFERENCES cycles(id)")
    op.create_index("chat_by_cycle", "chat", ["cycle", "id"])


def downgrade():
    op.drop_index("chat_by_cycle", table_name="chat")
    op.drop_column("chat", "cycle")
