from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("""CREATE TABLE picks(cycle bigint,innings smallint,
        over_num smallint CHECK(over_num BETWEEN 1 AND 20),uid bigint REFERENCES users,
        bucket text NOT NULL CHECK(bucket IN ('0-5','6-10','11+')),
        actual int CHECK(actual>=0),points smallint CHECK(points IN (0,3,10)),
        status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','settled','void')),
        created timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(cycle,innings,over_num,uid),
        FOREIGN KEY(cycle,innings) REFERENCES innings)""")


def downgrade():
    op.drop_table("picks")
