from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    # Append-only attribution, except for one terminal state transition per reservation.
    # No request bodies, credentials, raw errors or end-user identifiers.
    op.execute("""CREATE TABLE ai_usage(
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        provider text NOT NULL, model text NOT NULL, kind text NOT NULL,
        pool text NOT NULL, validation boolean NOT NULL,
        started timestamptz NOT NULL DEFAULT clock_timestamp(), expires timestamptz NOT NULL,
        input_max int NOT NULL, output_max int NOT NULL, neuron_max bigint NOT NULL,
        input_actual int, output_actual int, neuron_estimate bigint,
        outcome text NOT NULL DEFAULT 'reserved', duration_ms integer)""")
    op.execute("CREATE INDEX ai_budget ON ai_usage(provider, started)")
    op.execute("CREATE INDEX ai_pool ON ai_usage(pool, started)")
    op.execute("CREATE INDEX ai_leases ON ai_usage(expires) WHERE outcome='reserved'")
    op.execute("""CREATE TABLE ai_health(
        provider text NOT NULL, model text NOT NULL,
        failures int NOT NULL DEFAULT 0, reason text, retry_at timestamptz,
        PRIMARY KEY(provider, model))""")


def downgrade():
    op.drop_table("ai_health")
    op.drop_table("ai_usage")
