from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("""CREATE TABLE chat(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        match text NOT NULL REFERENCES matches, uid bigint NOT NULL REFERENCES users,
        body varchar(360) NOT NULL, created timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("CREATE INDEX messages ON chat(match,id)")
    op.execute("""CREATE TABLE quota(hour timestamptz,kind text,requests int NOT NULL,tokens int NOT NULL,
        PRIMARY KEY(hour,kind))""")


def downgrade():
    op.drop_table("quota")
    op.drop_table("chat")
