from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("""CREATE TABLE subscriptions(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      uid bigint NOT NULL REFERENCES users,endpoint text NOT NULL UNIQUE,keys jsonb NOT NULL)""")
    op.execute("""CREATE TABLE alerts(subscription bigint REFERENCES subscriptions ON DELETE CASCADE,
      match text,seq bigint,PRIMARY KEY(subscription,match,seq), FOREIGN KEY(match,seq) REFERENCES deliveries)""")


def downgrade():
    op.drop_table("alerts")
    op.drop_table("subscriptions")
