from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute("""CREATE TABLE users(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        email varchar(254) UNIQUE NOT NULL, name varchar(48) NOT NULL, digest text NOT NULL,
        role text NOT NULL DEFAULT 'fan' CHECK(role IN ('fan','admin')),
        version int NOT NULL DEFAULT 0, created timestamptz NOT NULL DEFAULT now())""")
    op.execute(
        """CREATE TABLE limits(scope text PRIMARY KEY, hits timestamptz[] NOT NULL)"""
    )


def downgrade():
    op.drop_table("limits")
    op.drop_table("users")
