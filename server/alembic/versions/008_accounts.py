"""Optional legacy handles and short-lived registration and recovery proofs."""

from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute("""ALTER TABLE users
        ADD COLUMN username varchar(20) CHECK(username ~ '^[A-Za-z0-9_]{3,20}$'),
        ADD COLUMN verified_at timestamptz""")
    op.execute("CREATE UNIQUE INDEX users_username_ci ON users (lower(username))")
    op.execute("""CREATE TABLE email_challenges (
        email varchar(254) NOT NULL,
        purpose text NOT NULL CHECK (purpose IN ('signup','reset')),
        attempt bytea UNIQUE NOT NULL,
        proof bytea,
        failures smallint NOT NULL DEFAULT 0 CHECK (failures BETWEEN 0 AND 5),
        expires timestamptz NOT NULL,
        ready boolean NOT NULL DEFAULT false,
        name varchar(48), username varchar(20), digest text,
        uid bigint REFERENCES users ON DELETE CASCADE,
        version integer,
        PRIMARY KEY(email,purpose),
        CHECK (purpose='reset' OR (proof IS NOT NULL AND digest IS NOT NULL AND username IS NOT NULL AND name IS NOT NULL))
    )""")
    op.execute("CREATE INDEX challenge_expiry ON email_challenges(expires)")


def downgrade():
    # Roll the application back against 008. Dropping claimed handles loses data.
    raise RuntimeError("Retain revision 008 when rolling back the application.")
