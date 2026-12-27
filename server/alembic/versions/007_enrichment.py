"""Durable deterministic coverage, bounded enrichment work and chat deduplication."""

from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute("ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check")
    op.execute("""ALTER TABLE jobs
        ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('commentary','summary','match_summary')),
        ADD COLUMN fallback text,
        ADD COLUMN candidates jsonb,
        ADD COLUMN deadline timestamptz,
        ADD COLUMN priority smallint NOT NULL DEFAULT 0,
        ADD COLUMN lease uuid,
        ADD COLUMN finished timestamptz""")
    op.execute("""CREATE INDEX active_jobs ON jobs(priority DESC, due)
                   WHERE status IN ('pending','running') AND result IS NULL""")
    op.execute("""CREATE INDEX completed_jobs ON jobs(match,finished)
                   WHERE finished IS NOT NULL""")
    op.execute("ALTER TABLE chat ADD COLUMN request_id uuid")
    op.execute("CREATE UNIQUE INDEX chat_request ON chat(uid,request_id) WHERE request_id IS NOT NULL")
    op.execute("CREATE INDEX chat_recent ON chat(uid,created)")


def downgrade():
    # Never discard historical match summaries during rollback.
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM jobs WHERE kind='match_summary'
                OR fallback IS NOT NULL OR lease IS NOT NULL)
                OR EXISTS (SELECT FROM chat WHERE request_id IS NOT NULL)
                THEN RAISE EXCEPTION 'Cannot downgrade populated enrichment records';
                END IF; END $$""")
    op.execute("DROP INDEX chat_recent")
    op.execute("ALTER TABLE chat DROP COLUMN request_id")
    op.execute("DROP INDEX active_jobs")
    op.execute("""ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check, DROP COLUMN fallback,
                DROP COLUMN candidates, DROP COLUMN deadline, DROP COLUMN priority,
                DROP COLUMN lease, DROP COLUMN finished""")
    op.execute("ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('commentary','summary'))")
