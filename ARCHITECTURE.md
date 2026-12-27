# Krikbuzz Live architecture

[Setup and evaluator access](README.md) · [API contract](#api-contract) · [Data model](#data-model) · [Replay](#reconnection-and-gap-repair) · [AI processing](#ai-processing) · [Scaling proposal](#scaling-to-100000-viewers)

The central invariant is that **one committed delivery has one permanent sequence number**. The score, predictions and commentary all refer to that event. A fan can lose a connection, and a model can time out, without changing the result of a ball.

## Deployed system

```mermaid
flowchart LR
    UI["React and TypeScript browser"]
    subgraph Host["One Docker host"]
        Edge["Caddy"]
        subgraph App["One Uvicorn process"]
            API["FastAPI routes"]
            Hub["WebSocket hub"]
            Sim["Simulator task"]
            Jobs["Background AI workers"]
            Mail["Mail task"]
        end
        DB[("PostgreSQL 17")]
        Bus["Redis Pub/Sub"]
    end
    UI <-->|HTTPS REST| Edge
    UI <-->|WSS| Edge
    Edge <--> API
    Edge <--> Hub
    API <--> DB
    API -->|Chat events| Hub
    Sim -->|One transaction| DB
    Sim -->|After commit| Hub
    Hub <-->|Notifications| Bus
    DB -->|Replay and repair| Hub
    DB <--> Jobs
    Jobs -->|Validated updates| Hub
    API --> Mail
    Mail -->|STARTTLS| Gmail["Gmail SMTP"]
    API <-->|Review and questions| Models["Cloudflare and Gemini"]
    Jobs <-->|Commentary and highlights| Models
```

[Production Compose](compose.production.yaml) runs Caddy, the application, PostgreSQL and Redis. The migration service runs separately during deployment. Caddy serves the public TLS endpoint and proxies the API, socket and compiled web app. The simulator, hub and background tasks share the application process. Separate database pools isolate the simulator from ordinary requests. No transaction waits for an external model to complete.

Locally, [Compose](compose.yaml) can run without Redis, SMTP or inference. Groq is an optional adapter. The local CPU model is stopped in production. Web Push requires separate configuration. See [operations](docs/operations.md) for service startup, checks and recovery.

## Repository map

| Path | Responsibility |
| --- | --- |
| [server/](server/) | Python dependencies, Alembic and test configuration |
| [server/app/](server/app/) | `main.py` starts services and HTTP/WS routes. `db.py`, `simulator.py`, `realtime.py` and `bus.py` implement persistence and delivery. |
| [server/app/domain/](server/app/domain/) | Squads, adjudication, cricket state transitions, prediction scoring, factual answers and model validation |
| [server/alembic/](server/alembic/) | Ordered schema revisions, keys, indexes and upgrade constraints |
| [server/tests/](server/tests/) | Isolated API, concurrency, security, cricket and provider tests |
| [web/](web/) | Vite build, static assets, service worker and frontend tooling |
| [web/src/](web/src/) | `live.ts` reconciles events. `Match.tsx`, `Scorecard.tsx`, `Account.tsx`, `Picks.tsx`, `Career.tsx` and `Social.tsx` present the product. |
| [web/e2e/](web/e2e/) | Playwright navigation, authentication, offline, chat and match checks |
| [deploy/](deploy/) | Caddy configuration, protected environment templates, release packaging and backup tools |
| [scripts/](scripts/) | Local initialization, isolated contract checks, replay and load harnesses |
| [docs/](docs/) | Operator guide and application captures |

## API contract

The supported match ID is `demo`. Substitute it for `:id` and `<id>` below. Protected requests use `Authorization: Bearer <token>`. HTTP bodies are JSON. The server restricts browser origins. The [contract harness](scripts/contract_check.py) exercises the protocol on loopback with a disposable schema.

| Method and route | Request | Success and restrictions |
| --- | --- | --- |
| `GET /api/health` | None | `{"status":"ok"}` after a database read |
| `POST /api/auth/signup` | `email`, `password`, `name` | Immediate `{token,user}` with provisional fan status. Supplying `username` starts the separate verification flow. |
| `POST /api/auth/login` | `email`, `password` | `{token,user}`. The email field also accepts a username. Invalid credentials return 401. |
| `GET /api/matches` | None | Array of match snapshots including `id`, `lastSeq`, `cycle`, `totals` and prediction `window` |
| `GET /api/matches/:id/balls?since=<seq>` | Nonnegative cursor | `{"balls":[...]}` in ascending order, strictly after the cursor through a fixed upper bound |
| `WS /ws?matchId=<id>&since=<seq>` | Match and last applied sequence | JSON messages with `type: "ball"` and increasing integer `seq`. Optional `ready=1` requests an end-of-replay marker. |
| `POST /api/matches/:id/predictions` | `innings`, `over`, `bucket` (`0-5`, `6-10`, `11+`) | Fan token. Returns the pick, cycle and `status: "accepted"`. Invalid bucket returns 422. Closed or duplicate picks return 409. |
| `GET /api/matches/:id/leaderboard` | None | `{cycle,leaderboard}` with rank, fan, points, correct and total settled picks |
| `POST /api/matches/:id/chat` | `text` | Fan token. Returns the saved message. Abuse returns 422, excess attempts 429 and unavailable required review 503. |
| `POST /api/matches/:id/ask` | `question` | `answer` plus source, context and assistance metadata. Guests can ask. Unsupported requests receive a refusal. |
| `POST /api/matches/:id/simulate` | No fields required | Admin only. Returns `{"status":"running"}`. Missing credentials return 401, fans 403. The normal tick deadline applies. |

## Data model

The diagram follows the [migrations](server/alembic/versions). Edges represent foreign keys. The labels identify the referencing columns. Tables without edges use independent accounting keys.

```mermaid
erDiagram
    teams ||--o{ players : team
    teams ||--o{ innings : team
    matches ||--o{ cycles : match
    cycles ||--o{ innings : cycle
    matches ||--o{ deliveries : match
    innings ||--o{ deliveries : cycle_innings
    innings ||--o{ picks : cycle_innings
    users ||--o{ picks : uid
    users ||--o{ chat : uid
    matches ||--o{ chat : match
    cycles o|--o{ chat : cycle
    users o|--o{ email_challenges : uid
    deliveries ||--o{ jobs : match_seq
    users ||--o{ subscriptions : uid
    subscriptions ||--o{ alerts : subscription
    deliveries ||--o{ alerts : match_seq
    matches {
        text id PK
        bigint seq
        jsonb state
        timestamptz due
    }
    users {
        bigint id PK
        varchar email UK
        varchar username
        text digest
        integer version
    }
    ai_usage {
        bigint id PK
        text provider
        text model
        text outcome
    }
    ai_health {
        text provider PK
        text model PK
    }
    quota {
        timestamptz hour PK
        text kind PK
    }
    limits {
        text scope PK
    }
```

| Invariant | Enforcement |
| --- | --- |
| One replay cursor across fixtures | `matches.id = demo` identifies the permanent stream. `deliveries(match, seq)` is unique. Sequence numbers continue through innings and fixture changes. |
| One conversation and table of standings per fixture | `cycles` has a unique `(match, number)`. The API exposes this number. Chat and picks store the internal cycle ID. Pre-migration chat without a known cycle stays unassigned. |
| Stable innings and history | `innings(cycle, num)` stores the team and final card. Deliveries store the event. The mutable match state accelerates live reads. Career queries aggregate the authenticated user's retained picks across cycles. |
| One pick per fan per over | The primary key is `(cycle, innings, over_num, uid)`. A partial unique index also protects chat retries by `(uid, request_id)` when supplied. |
| Account and challenge identity | Stored email keys are unique. A unique lowercased username index permits legacy accounts without handles. Challenges use `(email, purpose)` and a unique attempt digest. |
| One shared job per delivery and task | `jobs(match, seq, kind)` ties fallback text, lease and result to the delivery. Usage rows track attempts and cost separately. There is no inferred user or delivery foreign key on `ai_usage`. |

Alembic upgrades to revision `010`. The chat migration added a nullable reference and index without guessing which historic fixture owned a message. Back up before upgrading. Application rollback requires a compatible schema and matching configuration. Some destructive downgrades are intentionally refused.

## Cricket simulation

1. [The simulator](server/app/simulator.py) locks the match row with `FOR UPDATE` and checks the database clock against `due`. Concurrent tick attempts see the updated deadline. A fan connecting never starts an independent simulation.
2. [Squads](server/app/domain/squads.py) supplies fixed XIs and a bowling rotation. A random toss winner and bat/bowl choice determine the order. [Outcome sampling](server/app/domain/decisions.py) weights possibilities using player ratings and match conditions.
3. [The scoring transition](server/app/domain/cricket.py) adjudicates that draw deterministically. Wides and no-balls produce their own events without consuming legal positions. It tracks bat runs, extras, free hits, valid dismissals, the dismissed end, strike changes and over completion. A legal over has six balls.
4. An innings ends at ten wickets, 120 legal balls or a successful chase. The target is the first total plus one. The result records wickets remaining, a run margin or a tie. The final delivery also stores the next toss. The next tick creates the new cycle and innings rows.
5. One transaction writes the next sequence, delivery, state, deadline, any settled picks, frozen card, jobs and eligible wicket alerts. Only after commit does the hub publish the ball and any rankings notification.

**Two clocks.** Production targets a 2.5-second interval. The browser uses [server timestamps](web/src/matchScenes.ts) to seek into an 11-second innings transition, an 11.5-second victory or a 17-second toss. Victory precedes the next toss. The full match view keeps the live score and predictions available while these presentations run. The server's optional extended pause mode is local only.

## Initial delivery

```mermaid
sequenceDiagram
    participant UI as Browser
    participant API as FastAPI
    participant Hub as WebSocket hub
    participant Sim as Simulator
    participant DB as PostgreSQL
    UI->>API: GET /api/matches/demo/snapshot
    API->>DB: Read current state and recent history
    DB-->>API: State through sequence N
    API-->>UI: Cards, recent balls, lastSeq N
    UI->>Hub: Connect with matchId demo and since N
    Hub->>DB: Register reader then read high-water mark
    Hub-->>UI: Catch up any intervening deliveries
    Sim->>DB: Lock match and check due time
    Sim->>Sim: Draw and score one delivery
    Sim->>DB: Persist delivery, snapshot, jobs and settlements
    DB-->>Sim: Commit
    Sim->>Hub: Publish ball with sequence and fallback
    Hub-->>UI: JSON ball event
    UI->>UI: Apply contiguous sequence and render
```

## Reconnection and gap repair

```mermaid
sequenceDiagram
    participant UI as Reconnecting browser
    participant Hub as Hub writer
    participant DB as PostgreSQL
    participant Pub as Live publisher
    UI->>Hub: Reconnect with last applied sequence S
    Hub->>Hub: Register bounded queue first
    Hub->>DB: Capture committed high-water mark H
    par Ordered replay
        DB-->>Hub: Pages of balls after S through H
        Hub-->>UI: Replay in ascending sequence
    and Concurrent arrivals
        Pub-->>Hub: Buffer new notifications
    end
    Hub-->>UI: Optional ready marker
    Hub->>Hub: Drop queued sequences already sent
    opt Next sequence skips a ball
        Hub->>DB: Fetch missing range
        DB-->>Hub: Ordered missing balls
        Hub-->>UI: Repair before later ball
    end
    Hub-->>UI: Drain queue and continue live
    UI->>UI: Ignore duplicates and advance contiguous cursor
```

[The hub](server/app/realtime.py) serializes once and enqueues without waiting for each socket. Each writer has a 128-message queue and a five-second send timeout. During replay an overflow replaces the queue and catches up again from storage. Live overflow or slow writes can close the connection with code 1013. An ahead-of-stream cursor is rejected.

[Redis](server/app/bus.py) relays notifications between processes and filters echoes. Pub/Sub has no durable replay. A database monitor checks the committed sequence and signals secondary data refreshes. [The browser](web/src/live.ts) independently buffers out-of-order balls, requests `/balls?since=` to repair gaps and refreshes its snapshot after long absences. Only a ball moves the cursor. A late commentary event updates its original sequence.

## Accounts and authorization

- **Verified registration.** [Verification](server/app/verification.py) stages a salted password hash and a purpose-bound challenge. SMTP runs after the response. Only a ready, unexpired challenge can activate an account. Proof checks use a keyed digest and a locked row. Five failed checks or five minutes invalidate the code. Resends replace the challenge.
- **Provisional participation.** Three-field signup stores an address-derived key under a separate namespace and generates a guest name and handle. It grants fan participation without proof of ownership. Verified signup locks the address, retires the provisional login and revokes its sessions. Credentials, sessions and history do not transfer.
- **Sessions.** [Authentication](server/app/auth.py) verifies Argon2id passwords and issues a 30-minute HS256 access JWT. Login can also issue a one-day HttpOnly, SameSite Strict restore cookie restricted to `/api/auth`, secure in production. The server checks type, signature, expiry, account version and stored role. Logout and password changes revoke sessions by incrementing the version. Recovery requires a separate single-use reset grant after email proof.
- **Boundaries.** Per-scope rate limits live in PostgreSQL. The server checks fan identity on writes and personal reads, rechecks sessions after delayed work and restricts simulation to admins. Caddy and the API enforce transport and origin boundaries. Production credentials live in protected server files outside the repository.

## Predictions and Fan Chat

[Predictions](server/app/picks.py) take a shared match lock and compare the submitted innings and over to the open window. The simulator needs an exclusive lock, so even a first-ball wide closes the pick before another request can slip in. Optional `cycle` protects stale clients. Complete overs score 10 for the correct bucket, 3 for an adjacent bucket and 0 otherwise. Outstanding picks become void when an innings ends. The live leaderboard ranks settled points, exact hits and user ID. Career and paginated history reads use the authenticated ID.

[Fan Chat](server/app/chat.py) admits five attempts per user per ten seconds. It pins the cycle before moderation and checks it again before insertion. Innings share one conversation. Rollover changes the cycle and the browser reloads the current history. The write reuses a matching request ID or recent duplicate text. A conflicting identifier or stale cycle returns 409. Only a fresh insert is broadcast. Retry an uncertain send with the same request ID and cycle.

## AI processing

```mermaid
flowchart TD
    Ball["Authoritative cricket facts"] --> Write["Persist ball, fallback and one shared job"]
    Write --> Score["Publish score immediately after commit"]
    Write --> Worker["Claim eligible job with a lease"]
    Worker --> Budget{"Within limits and deadline?"}
    Budget -->|Yes| Model["Granite or Gemini inference"]
    Budget -->|No| Keep["Retain factual fallback"]
    Model --> Check{"Valid response for this job?"}
    Model -->|Timeout| Keep
    Check -->|No| Keep
    Check -->|Yes| Save["Store under original sequence and lease"]
    Save --> Notify["Notify viewers of commentary or summary"]
```

| Path | Model input and validation | Failure behavior |
| --- | --- | --- |
| [Commentary](server/app/domain/granite.py) | Granite receives an event class, phrasing cue and constrained vocabulary. A full-line check rejects extra claims. The server binds identities, combined outcomes, decisions and milestones from the stored ball. | Two workers can overlap slow calls. Direct mode claims only a new head once, with no retry or backlog. A timeout leaves the engine line. |
| [Ask](server/app/analysis.py) | The engine resolves the question against a snapshot and any required delivery history. Eligible Gemini phrasing receives a focus and computed metrics. [Validation](server/app/domain/ask_phrasing.py) checks the metric, number and unit. | Return the computed answer, a no-data response or a refusal. Cached phrasing is rechecked. Groq is an optional alternative, subject to separate limits. |
| [Moderation](server/app/moderation.py) | Whole-message abuse checks run before recognized safe phrases. Ambiguous normalized text goes to Clef. Concurrent identical reviews can share a verdict. | Reject abuse with 422. If required review is inconclusive, return 503 without storing or publishing. |
| [Innings summaries](server/app/domain/intelligence.py) | A frozen card supplies batting, bowling and highest-over highlights. Gemini selects among verified candidate orders. The worker accepts only a valid option or exact candidate. | Keep a computed summary on failure. Full-match reporting can run locally. |

[Workers](server/app/ai.py) claim eligible rows under short locks, release connections during inference and check lease and deadline at settlement. [Quota accounting](server/app/ai_quota.py) serializes reservations before dispatch, reconciles reported tokens and retains a conservative charge for missing usage. Provider cooldowns, bounded concurrency and timeouts limit failure propagation. Cloudflare's UTC allocation leaves a 20% reserve and separates commentary from moderation. The application cannot observe unrelated account usage. No model has authority to update a score or settle a pick.

## Engineering trade-offs

| Decision | Rationale | Limitation |
| --- | --- | --- |
| React and TypeScript | Share typed match state across mobile views without full-page reloads. | Browser state must reconcile late events and snapshots. |
| Python and FastAPI | Keep scoring rules, typed HTTP validation and async sockets in one service. | CPU-heavy tasks can stall the event loop unless isolated. |
| PostgreSQL | Commit score, deadline and dependent records together. | History grows and a single writer needs monitoring. |
| WebSockets | Push once per delivery instead of polling from each phone. | Connections require backpressure, cursors and recovery. |
| Redis Pub/Sub | Distribute low-latency notifications without polling every client. | Subscribers can miss messages. PostgreSQL supplies replay. |
| Internal simulator | Keep a repeatable, always-available demo independent of a sports feed. | Fictional teams and a limited T20 ruleset. |
| Background AI | Protect score publication from provider latency. | Commentary can arrive after the next delivery. |
| Constrained reactions | Keep facts and numbers under server control. | Less variety than open-ended generation. |
| Cloudflare over continuous local Qwen | The production CPU pilot missed most commentary deadlines. | Provider quotas and network timeouts limit fresh coverage. |
| Single-host Docker | Keep deployment and recovery procedures small. | Maintenance interrupts service and one host can fail. |

## Scaling to 100,000 viewers

**Proposal only.** The current host runs one app process. Public evidence covers 50 viewers before Granite and five with Granite. The first suspect at larger scale is per-connection delivery work, including TLS, queues, file descriptors and bandwidth. At an illustrative 1 KB per ball, 100,000 viewers need about 100 MB per event, or 40 MB/s on average at 2.5 seconds per ball, before overhead. A one-second delivery target concentrates that traffic into a much shorter burst.

```mermaid
flowchart LR
    Fans["Mobile and desktop fans"] --> LB["WebSocket-aware load balancer"]
    LB --> Hubs["Multiple socket hubs"]
    LB --> APIs["Stateless API replicas"]
    Sim["Coordinated simulator"] --> Primary[("PostgreSQL primary")]
    APIs --> Primary
    Primary --> Reads[("Read replicas")]
    APIs --> Cache["Versioned public snapshots"]
    Cache --> Reads
    Primary --> AI["Shared AI workers"]
    Sim --> Redis["Redis event distribution"]
    APIs --> Redis
    AI --> Redis
    Redis --> Hubs
    Hubs -->|Gap repair| Reads
```

1. Partition connection load across hubs and limit per-client memory. Keep one logical simulator per match, with database locking and deadline checks on failover.
2. Cache public snapshots by match and sequence. Route history reads to replicas only when they have reached the requested cursor. Use the primary for gaps during replica lag and for picks, authorization and writes.
3. Add jittered reconnects, bounded replay pages and shared reads for common gaps. Budget chat fan-out separately so a burst cannot starve ball delivery.
4. Keep commentary work per ball. Bound fan-driven Ask and moderation independently, coalesce identical safe requests and preserve refusal and fallback behavior.
5. Increase distributed test load in stages. Measure worst-reader latency, missing sequences, event-loop lag, queue depth, network saturation, database wait and provider spend. Exercise hub loss and synchronized reconnects before claiming capacity.
