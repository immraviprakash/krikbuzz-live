# Krikbuzz Live

A mobile-first T20 match centre built with React, TypeScript, FastAPI and PostgreSQL. Follow Mumbai Waves and Bengaluru Bulls ball by ball, predict the next over and ask questions about the match. A shared simulation keeps running while fans reconnect or commentary arrives.

[Run locally](#run-locally) · [Architecture](#how-a-delivery-reaches-the-screen) · [AI and grounding](#what-ai-actually-does) · [Verification](#verification) · [Cloud deployment](docs/operations.md)

![Mumbai Waves hit a four during the powerplay](docs/four.png)

## Explore the match

Open **Match** in two tabs. Follow the current over and inspect a delivery, including any extras or dismissal. Compare **Scorecard** with the live total. Ask “Who is the top scorer?” and check the answer against the batting card. Reconnect one tab after a few balls and watch it catch up.

**Predictions**, **Rankings** and **Fan Chat** share the match clock. Sign in to submit picks, post or view your career. A new match starts a fresh conversation and standings. An innings change keeps both. The public score remains available without an account.

<details>
<summary>Mobile scorecard and match result</summary>

<img src="docs/mobile.png" width="280" alt="Day mode on a narrow screen with delivery positions and over history">

![Bengaluru Bulls win by seven wickets in a completed simulation](docs/victory.png)

</details>

## Run locally

### Docker Compose

Start with a fresh project copy, Python 3.13 and Docker with Compose. Leave ports 5432 and 8000 available. Run these commands from the project root in PowerShell.

```powershell
py -3.13 scripts/init_env.py
docker compose up --build -d app
```

Open [the local match](http://127.0.0.1:8000) or check [API health](http://127.0.0.1:8000/api/health). Stop with `docker compose stop` to retain the database volume.

On Linux or macOS use `python3.13 scripts/init_env.py`. If the Windows launcher is unavailable, substitute the path to Python 3.13. The helper creates an ignored `.env` with random local database and signing secrets and refuses to overwrite it. Compose starts PostgreSQL 17, runs Alembic and starts one Uvicorn worker. Startup seeds the match once.

The default setup runs the simulation, replay, rule-based commentary and factual questions without external accounts. **Email and external inference are disabled.** Website OTP signup and password recovery require working mail. Three-field provisional signup works without mail. The browser tests use an isolated test inbox for synthetic addresses.

### Native development

For an alternative to the app container use Node 24, Python 3.13 and a dedicated PostgreSQL 17 database. The example uses Compose for the database only. Start in a fresh directory.

```powershell
py -3.13 -m venv .venv
$py = (Resolve-Path .venv\Scripts\python.exe).Path
& $py -m pip install -r server/requirements.lock
& $py scripts/init_env.py
docker compose up -d --wait db
npm.cmd --prefix web ci
npm.cmd --prefix web run build
Set-Location server
& $py -m alembic upgrade head
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log --ws-max-size 8192
```

With an existing database, set `DATABASE_URL` to its asyncpg URL and skip the database container. For hot reload run `npm.cmd --prefix web run dev` in a second terminal from the root. Vite on port 5173 proxies the API and socket. The service worker runs in the compiled build.

### Configuration

See [local defaults](.env.example). Restart local processes or recreate app containers after changing their environment.

| Group | Settings |
| --- | --- |
| Required | `POSTGRES_PASSWORD` for local Compose, `DATABASE_URL` for native use and a stable random `JWT_SECRET`. The setup helper provides all three. |
| Network | `APP_ENV`, `ORIGINS` and `SECURE_COOKIE` control host checks, accepted browser origins and secure cookies. Production requires HTTPS. `REDIS_URL` is optional locally. |
| Clock | `DELIVERY_INTERVAL_SECONDS=2.5` and `BROADCAST_TIMING=competition` keep the simulation running through presentations. See [match timing](#match-timing). |
| Mail | Choose one `MAIL_TRANSPORT` and configure the matching [SMTP settings](deploy/mail.env.example). Use separate test credentials. |
| AI | The [AI template](deploy/ai.env.example) documents routes, request and token budgets, concurrency and provider caps. Keep `AI_ENABLED=0` for offline development. |
| Browser | Voice recognition depends on the browser and may use its external service. Wicket push requires consent, `PUSH_ENABLED` and VAPID configuration. Production push is off. |

## How a delivery reaches the screen

```mermaid
flowchart LR
  Browser[React and TypeScript] <-->|HTTPS and WSS| Edge[Caddy]
  Edge <--> App[FastAPI and Uvicorn]
  Tick[Simulator] -->|One transaction| DB[(PostgreSQL)]
  App <--> DB
  Tick -->|After commit| Hub[WebSocket hub]
  Hub --> App
  Hub <--> Bus[Redis pub/sub]
  DB <--> Jobs[Bounded AI workers]
  Jobs <--> Providers[Optional providers]
  Jobs --> Hub
```

- [server/app/domain](server/app/domain) contains the cricket rules, team sheets, scoring and factual language. [simulator.py](server/app/simulator.py) locks the match row and checks its database deadline. One transaction records the delivery, state, settlements, job eligibility and any next toss. A separate one-connection simulator pool avoids waiting behind the nine application connections.
- [PostgreSQL](server/alembic/versions) gives the clock, predictions and session revocation a common transaction boundary. Match `demo` has numbered cycles, innings and an increasing delivery sequence. Completed innings are frozen. Picks reference the cycle and account. Chat references the cycle. Job leases, rate limits and provider usage survive restarts. Alembic upgrades an initialized database to the current head, `010`.
- [The socket hub](server/app/realtime.py) registers a bounded queue before reading the high-water mark, replays indexed chunks, then drains new events. Each client has its own writer. Redis accelerates cross-process notifications. A database monitor repairs gaps when notifications fail. The production deployment runs a single app process.
- [web/src/live.ts](web/src/live.ts) applies only contiguous events, ignores duplicates and requests missing rows. After a long absence it refreshes the snapshot. React renders the score, with synchronized CSS presentation and reduced-motion support. Offline reload shows a labelled saved public score. Vite builds the SPA. [scripts](scripts) contains setup and verification tools.

### Match timing

In production, the simulator schedules a delivery every 2.5 seconds. On the full match view, the [presentation clock](web/src/matchScenes.ts) uses server timestamps to show a **17-second toss**, **11-second innings transition** and **11.5-second victory**. At rollover the victory precedes the next toss. The [presentation panel](web/src/Broadcast.tsx) sits below the live score. Reconnecting viewers join the current stage. Deliveries and prediction deadlines continue independently.

For local review, `BROADCAST_TIMING=extended` also pauses the server between stages. Production ignores that pause setting. Previously scheduled deadlines persist.

### Public contract

`GET /api/health` returns `{"status":"ok"}`. `GET /api/matches` lists matches. Under `/api/matches/demo`, `GET /snapshot` returns the current cards, clock, cycle, recent balls and cursor. `GET /recent?before=N` pages backwards up to 36 rows. `GET /balls?since=N` streams a JSON object containing ascending balls through a captured upper bound. Start with a recent cursor for a quick check.

Connect to `/ws?matchId=demo&since=N&ready=1` on the same host. Only a `ball` advances the cursor. The optional `ready` marker ends replay. `committedAt` is the database clock sampled **inside** the scoring transaction, so measured delay includes the remaining transaction work. Other events notify the browser of chat, rankings and enrichment changes.

### Cricket and predictions

The toss fixes the batting order and playing XIs. Each innings lasts at most 120 legal balls or ten wickets. Wides and no-balls have their own delivery positions and do not advance the legal count. The engine accounts for free hits, byes, leg byes, run-outs and combined awards. Chasing stops when the target is reached. Ties stand. The simulation does not implement DLS, DRS or Super Overs.

`POST /predictions` under the match base takes `innings`, `over`, `bucket` and optionally `cycle`. The first physical delivery locks the over, even a wide. A shared row lock and a unique key prevent late and duplicate picks. Ranges are **0–5**, **6–10** and **11+**. Exact, adjacent and distant picks earn 10, 3 and 0 points. Unfinished or unplayed terminal overs void pending picks. Rankings sort settled points, exact hits and user ID. Private `/career` and `/history` derive lifetime totals, streaks and match history from that fan's records.

### Accounts and chat

All clients use `POST /api/auth/signup`. With `email`, `password` (8–128 characters) and `name`, it returns `{token,user}` immediately. The provisional fan has `email_verified: false`, a generated guest username and a random public label. Use `Authorization: Bearer <token>` for predictions, moderated chat and personal history. This identity cannot claim a permanent handle, set alerts, reset by email or gain admin access. An address-derived lookup allows login but grants no ownership.

Supplying a username requests [verified registration](server/app/verification.py), as on the website. This returns an attempt handle. Submit `attempt` and `code` to `POST /api/auth/signup/verify`. Codes expire after five minutes or five failed checks. Verification creates a separate identity with fresh credentials and revokes any matching provisional sessions. Guest history stays under the old ID. Recovery verification grants a separate one-use password reset.

`POST /api/auth/login` takes `email` (address or username) and `password` and returns `{token,user}`. There is no default admin. Under the match base, only an admin can call `POST /simulate` and the deadline still applies. `GET /leaderboard` returns the standings. `POST /ask` takes `question` and returns `answer`, source and provenance.

[Authentication](server/app/auth.py) uses Argon2id, a 30-minute in-memory bearer token and a one-day HttpOnly SameSite Strict restore cookie scoped to `/api/auth`. Logout and password reset revoke old sessions through account versioning. The server derives the account from the token. Public rankings and approved messages include display names. Never post secrets in chat.

`POST /chat` accepts `text` and optional `cycle` and `requestId`. Five attempts per user per ten seconds are allowed. The sixth returns 429. Blocked content returns 422. Unavailable review returns 503. `GET /chat` returns up to 40 messages for the active cycle, with a backwards cursor.

## What AI actually does

The scoring engine owns the facts. [Workers](server/app/ai.py) share one stored job per event and task across viewers. A bounded provider call cannot edit runs, dismissals, predictions or rankings. Check the delivery field `commentStatus` and the Ask response fields `mode` and `assistance` for provenance.

| Feature | Provider evidence and limits |
| --- | --- |
| Commentary | Cloudflare Granite generates a short, constrained reaction. The engine supplies names, scoring, decisions and milestones. The score and a factual line are available immediately. A validated reaction can update that delivery later. |
| Ask the Match | The server computes facts from one snapshot and declines unsupported queries. Gemini Flash Lite passed a controlled probe. Groq GPT-OSS-20B previously served a verified request. Gemini is the current route. Optional phrases must match computed metrics. |
| Innings summaries | Gemini Flash Lite selects from verified highlights. Seventeen accepted selections matched their frozen candidates and batting, bowling and highest-over highlights in an earlier production sample. Quota or timeout can leave deterministic text. Full-match summaries are local. |
| Chat | Local rules accept recognized cricket phrases and reject obvious abuse. Cloudflare Clef handled real reviews. Ambiguous content stays unpublished if review fails. |

[Quota controls](server/app/ai_quota.py) reserve capacity before dispatch and account for failures, timeouts and rolling limits. The reserve is at least 20%. No automatic provider switching is required. Never use a fresh ledger to evade a limit. Keep provider and mail secrets outside source, browser configuration and build archives.

### Live commentary

The [Granite adapter](server/app/domain/granite.py) sends the delivery class and an event-specific vocabulary. It checks the entire response before binding facts. Two asynchronous workers can overlap slow responses. Only a new head sequence with zero attempts can be claimed. A late result updates its original sequence by lease. Scores never wait for the provider. There is no retry, cache or historical generation on this route.

For a confirmed free account with both commentary and moderation on Cloudflare, direct generation requires all-ball mode and explicit opt-in. `GRANITE_AFTER_SEQ=0` disables this path. A positive sequence permits only the following 50 deliveries. `-1` permits ongoing generation. The live hourly commentary pool allows 1,500 calls and 150,000 tokens separately from the summary pool. Daily shared limits after reserve are 36,800 calls, 3.2 million tokens and 8,000 Neurons (7,200 commentary, 800 moderation). The ledger charges unknown usage at the full reservation. Other users of the same Cloudflare account can consume capacity outside this ledger.

**Production observation.** Across 86 attempted deliveries, 81 received fresh AI commentary (94.2%) and five retained factual fallbacks after provider timeouts. There were zero grounding rejections and zero duplicate attempts. In the initial 50-delivery window, accepted lines reached storage in a median of 944 ms and a P95 of 2.09 s. Latency is measured separately from score delivery.

The ledger reconciled 4,359 input and 506 output tokens across the 81 successful calls. Including full timeout reservations, the 86 attempts cost an estimated 16.61 Neurons. At 34,560 deliveries per day that projects to **about 6,675 Neurons/day**. Full-day sustainability remains unverified. A higher timeout rate can exhaust the commentary allocation.

Run `python -m app.metrics` from `server` for stored job counts. Commentary results distinguish `AI_FRESH`, `AI_BATCHED`, `AI_CACHED` and `DETERMINISTIC`. Pending rows still display the factual fallback. Public `commentStatus` uses `ai` for accepted single or batch results and `cached` for reuse.

<details>
<summary>Optional local CPU commentary setup</summary>

This separate route is off in production. [The CPU worker](server/app/cpu_calls.py) uses Qwen with an [event-specific grammar](server/app/domain/reaction.py), a 2.25 s request limit and a 2.4 s job deadline. Only validated expressions from the same innings can be reused. It never calls a cloud provider or drains history.

For native development with Linux x64 Docker, place the [b13721 CPU archive](https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-ubuntu-x64.tar.gz) in an otherwise empty `.local/llama` directory as `llama.tar.gz`. The [image build](deploy/commentary.Dockerfile) verifies its digest. Save the [Qwen2.5 0.5B Instruct Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF) as `.local/qwen.gguf`. Verify SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`. Keep both artifacts outside release archives.

```sh
docker build -t krikbuzz-commentary:b13721 -f deploy/commentary.Dockerfile .local/llama
docker run -d --name krikbuzz-cpu -p 127.0.0.1:18544:8080 --cpus 0.65 --memory 768m --memory-swap 768m --pids-limit 64 --read-only --cap-drop ALL --security-opt no-new-privileges --mount "type=bind,src=$PWD/.local/qwen.gguf,dst=/model.gguf,readonly" krikbuzz-commentary:b13721
```

Wait for `http://127.0.0.1:18544/health` to return OK. For an isolated local API, set `AI_ENABLED=1`, `AI_FREE_ONLY_CONFIRMED=0`, `AI_COMMENTARY_PROVIDER=local`, `AI_COMMENTARY_MODE=all`, `LOCAL_COMMENTARY_HOST=loopback` and restart the native server. Restore local defaults and remove the test container with `docker rm -f krikbuzz-cpu` after testing. The [optional Compose override](deploy/compose.commentary.yaml) expects an absolute `COMMENTARY_GGUF` path, a prebuilt image and a separate internal network. It is excluded from the default launch.

Local Docker Desktop accepted 40/40 scripted events at 0.5 CPU, averaging 1.41 s per event. An integrated sample with a 0.65 CPU cap delivered 22 fresh lines for 22 events to 12 viewers. Peak model container use was 601 MiB. These local timings do not establish performance on a cloud instance.

</details>

## Optional features

Open **Scorecard** online first. The service worker caches the public shell and static resources. Local storage holds the last public scorecard, labelled offline when disconnected. Reconnect to recover missed events or refresh the snapshot after a long absence. Private API responses stay outside Cache Storage.

Voice input uses browser speech recognition where supported. Consent precedes capture and the transcript can be edited before sending. Browser recognition may use a remote service. Test coverage uses mocked speech. Wicket Web Push requires a configured VAPID keypair, a supported browser and opt-in. It is disabled on the reviewed host.

## Verification

From the project root with native dependencies installed and a dedicated local database, run the following. Tests create disposable schemas. Browser tests require Chrome and a built frontend.

```powershell
$py = (Resolve-Path .venv\Scripts\python.exe).Path
npm.cmd --prefix web test
npm.cmd --prefix web run build
& $py scripts/contract_check.py
& $py scripts/browser.py --grep 'mobile reset'
Set-Location server
& $py -m pytest -q
& $py -m app.db audit
```

The audit replays recorded outcomes against the score projection. Use it away from peak traffic on large datasets.

| Measurement | Observed result |
| --- | --- |
| Isolated Docker deployment, 2.5 s cadence | 50 protocol clients for 902.86 s. All 18,050 deliveries agreed across clients. No missing, duplicate or reordered events across innings and rollover. External providers disabled. |
| Receive intervals | Normal readers peaked at 2.740 s. The deliberately paused reader accounted for all 13 intervals above 3 s out of 18,000. Normal timestamp-to-receipt p95 was 19.45 ms on loopback. |
| Public WSS before Granite | 50 viewers on one remote host received all 2,700 expected score messages, in order and without duplicates or drops. Estimated delay p50/p95/p99/max was 37/103/140/371 ms, with about 22 ms timing uncertainty. Both reconnects replayed two missed deliveries before live events. |
| Public WSS with Granite | Five viewers received all 60 expected score messages across 12 deliveries, in order and without duplicates or drops. Maximum estimated delay was 97 ms with an 83 ms clock sensitivity margin. Commentary could arrive out of order and was matched by sequence. This was a smaller regression check. |
| Earlier public network | Two Chrome samples of 48 and 28 events showed 13 of 74 intervals above 3 s. Maximum 4.668 s. No sequence loss. A paired 20-event proxy sample peaked at 14.12 ms from database timestamp to proxy client. Remote subsecond arrival is not guaranteed. |
| Failure isolation | Two local application processes shared events and an isolated PostgreSQL schema through Redis. A reader continued after the simulation owner exited. Three events arrived while local Redis was stopped in a separate check. Reconnect replayed 144 events across a result. Mobile checks used browser emulation. |

## Deployment and recovery

[Production Compose](compose.production.yaml) supports a single cloud host running Caddy, FastAPI, Redis and PostgreSQL. Caddy terminates HTTPS and proxies WebSockets. The deployment script pauses writes, creates a checksummed database backup and runs migrations. Retain the previous image and matching protected settings for rollback. See the [operator guide](docs/operations.md).

### Known limitations

- The deployment and configuration restart produced maintenance gaps of 11.527 s and 4.586 s. A single host remains a point of failure. Keep encrypted backups off-host and rehearse restoration.
- Network delays vary. The 50-viewer results predate continuous Granite generation. The smaller post-activation check cannot establish performance at the earlier load.
- Model wording is deliberately constrained. Timeouts and quota limits can leave factual commentary in place. Voice support varies by browser and push depends on configuration.

**Development disclosure.** Codex assisted with implementation, debugging, tests and documentation. Model-generated runtime content has separate grounding and quota controls described above.

