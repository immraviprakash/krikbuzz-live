"""The live campaign caps must outlast restarts, retries and daily resets."""

import pytest

from app import ai_quota as quota
from app.db import engine, query


@pytest.mark.asyncio
async def test_acceptance_attempts_include_failures_and_all_gemini_workloads():
    async with engine.begin() as conn:
        assert (
            (await query(conn, "SELECT current_schema() AS s"))
            .one()
            .s.startswith("test_")
        )
        # Shadow the disposable test ledger for this transaction only.
        await query(
            conn,
            """CREATE TEMP TABLE ai_usage(
            provider text, kind text, started timestamptz, outcome text,
            validation boolean) ON COMMIT DROP""",
        )

        async def add(name, kind, n, date="2026-12-23 01:00:00+00"):
            await query(
                conn,
                """INSERT INTO ai_usage
                SELECT :p,:k,CAST(:stamp AS text)::timestamptz,
                CASE WHEN i%2=0 THEN 'ok' ELSE 'uncertain' END,i=1
                FROM generate_series(1,CAST(:n AS integer)) AS i""",
                p=name,
                k=kind,
                n=n,
                stamp=date,
            )

        await add("gemini", "ask", 4, "2026-12-22 19:10:43+00")
        await add("gemini", "summary", 1)
        await add("gemini", "ask", 1)
        await quota._campaign_limit(conn, "gemini", "match_summary")
        await add("gemini", "match_summary", 1)
        for kind in ("summary", "ask", "match_summary"):
            with pytest.raises(quota.Unavailable, match="campaign_limit"):
                await quota._campaign_limit(conn, "gemini", kind)
        for provider, kind, limit in (
            ("cloudflare", "commentary", 15),
            ("cloudflare", "moderation", 12),
            ("groq", "ask", 10),
        ):
            await add(provider, kind, limit - 1)
            await quota._campaign_limit(conn, provider, kind)
            # An unclassified historical attempt also consumes aggregate capacity.
            await add("other" if provider == "groq" else provider, kind, 1)
            with pytest.raises(quota.Unavailable, match="campaign_limit"):
                await quota._campaign_limit(conn, provider, kind)


@pytest.mark.asyncio
async def test_acceptance_cannot_start_a_separate_ledger(monkeypatch):
    monkeypatch.setenv("AI_LIVE_VALIDATION_ENABLED", "1")
    cap = quota.Limits(8, 80, 6400, 6400, 160000, 1, 2, 20, 4096)
    for validation in (True, False):
        with pytest.raises(quota.Unavailable, match="campaign_ledger"):
            await quota.reserve(
                "groq", quota.config.GROQ, "ask", 50, 10, cap, validation
            )


@pytest.mark.asyncio
async def test_rehearsal_stop_is_persistent_and_feature_specific(monkeypatch):
    async with engine.begin() as conn:
        assert (
            (await query(conn, "SELECT current_schema() AS s"))
            .one()
            .s.startswith("test_")
        )
        await query(
            conn,
            "CREATE TEMP TABLE ai_usage (started timestamptz default now(),kind text,validation boolean) ON COMMIT DROP",
        )
        monkeypatch.setattr(quota.config, "rehearsal_until", 4000000000)
        with pytest.raises(quota.Unavailable):
            await quota._rehearsal_limit(conn, "ask")
        await query(
            conn,
            "INSERT INTO ai_usage(kind,validation) SELECT 'ask',true FROM generate_series(1,4)",
        )
        await quota._rehearsal_limit(conn, "ask")
        await query(conn, "INSERT INTO ai_usage(kind,validation) VALUES ('ask',false)")
        with pytest.raises(quota.Unavailable):
            await quota._rehearsal_limit(conn, "ask")
        await quota._rehearsal_limit(conn, "summary")
        with pytest.raises(quota.Unavailable):
            await quota._rehearsal_limit(conn, "match_summary")
        monkeypatch.setattr(quota.config, "rehearsal_until", 1)
        with pytest.raises(quota.Unavailable):
            await quota._rehearsal_limit(conn, "summary")
