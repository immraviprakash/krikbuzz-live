"""Local inspection only. Do not log private prompts or account data."""

import argparse
import asyncio

from app.db import engine, query
from app.domain.commentator import provenance


async def report(retry):
    async with engine.begin() as conn:
        if retry:
            await query(
                conn,
                "UPDATE jobs SET status='pending',attempts=0,due=now() WHERE status='failed' AND deadline>now() AND candidates IS NOT NULL AND NOT (candidates ?| array['local','granite'])",
            )
        statements = [
            """SELECT kind,status,count(*) AS jobs,sum(greatest(attempts-1,0)) AS retries,
              extract(epoch FROM now()-min(d.created))::int AS oldest_seconds
              FROM jobs JOIN deliveries d USING(match,seq) GROUP BY kind,status""",
            """SELECT provider,kind,outcome,count(*) calls,
               sum(coalesce(input_actual,input_max)) charged_input,
               sum(coalesce(output_actual,output_max)) charged_output,
               sum(coalesce(neuron_estimate,neuron_max))/1e6 estimated_neurons,
               avg(duration_ms)::int average_ms FROM ai_usage
               WHERE started>now()-interval '24 hours' GROUP BY provider,kind,outcome""",
            "SELECT provider,model,failures,reason,retry_at FROM ai_health",
            "SELECT * FROM quota ORDER BY hour DESC LIMIT 6",
            """WITH recent AS (SELECT seq,created,pg_column_size(event) AS bytes FROM deliveries
               WHERE match='demo' ORDER BY seq DESC LIMIT 120)
               SELECT round(avg(bytes)) AS jsonb_bytes, max(gap) AS worst_gap,
               count(*) FILTER (WHERE gap>interval '3 seconds') AS stalls FROM
               (SELECT bytes,created-lag(created) OVER(ORDER BY seq) AS gap FROM recent) x""",
            """SELECT pg_size_pretty(pg_total_relation_size('deliveries')) AS deliveries,
              pg_size_pretty(pg_total_relation_size('jobs')) AS jobs,
              (pg_total_relation_size('deliveries')+pg_total_relation_size('jobs')) /
              greatest((SELECT seq FROM matches WHERE id='demo'),1) AS bytes_per_delivery""",
        ]
        for sql in statements:
            for row in await query(conn, sql):
                record = dict(row)
                if record.get("kind") == "commentary" and "status" in record:
                    record["provenance"] = provenance(record["status"])
                print(record)
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--retry-failed", action="store_true")
    asyncio.run(report(parser.parse_args().retry_failed))
