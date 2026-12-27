from alembic import op

revision = "001"
down_revision = None


def upgrade():
    for statement in """
    CREATE TABLE teams(id smallint PRIMARY KEY, name text UNIQUE NOT NULL);
    CREATE TABLE players(team smallint REFERENCES teams, position smallint CHECK(position BETWEEN 1 AND 11),
      name text NOT NULL, PRIMARY KEY(team,position));
    CREATE TABLE matches(id text PRIMARY KEY, seq bigint NOT NULL DEFAULT 0 CHECK(seq>=0),
      state jsonb NOT NULL, due timestamptz NOT NULL DEFAULT now());
    CREATE TABLE cycles(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      match text NOT NULL REFERENCES matches, number int NOT NULL CHECK(number>0),
      result text, started timestamptz NOT NULL DEFAULT now(), UNIQUE(match,number));
    CREATE TABLE innings(cycle bigint REFERENCES cycles, num smallint CHECK(num IN (1,2)),
      team smallint NOT NULL REFERENCES teams, final jsonb, PRIMARY KEY(cycle,num));
    CREATE TABLE deliveries(match text REFERENCES matches, seq bigint CHECK(seq>0),
      cycle bigint NOT NULL, innings smallint NOT NULL, event jsonb NOT NULL, created timestamptz NOT NULL,
      PRIMARY KEY(match,seq), FOREIGN KEY(cycle,innings) REFERENCES innings);
    CREATE INDEX by_innings ON deliveries(cycle,innings,seq);
    CREATE TABLE jobs(match text,seq bigint,kind text CHECK(kind IN ('commentary','summary')),
      status text NOT NULL DEFAULT 'pending',due timestamptz NOT NULL DEFAULT now(),
      attempts int NOT NULL DEFAULT 0,result text,PRIMARY KEY(match,seq,kind),
      FOREIGN KEY(match,seq) REFERENCES deliveries);
    CREATE INDEX queue ON jobs(status,due) WHERE result IS NULL
    """.split(";"):
        op.execute(statement)


def downgrade():
    for name in (
        "jobs",
        "deliveries",
        "innings",
        "cycles",
        "matches",
        "players",
        "teams",
    ):
        op.drop_table(name)
