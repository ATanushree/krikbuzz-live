# 20-minute technical walkthrough guide

## 1. Architecture (2 minutes)
- React renders the match centre and consumes REST + WebSocket updates.
- FastAPI exposes the required contract; SQLAlchemy persists users, balls, predictions and chat.
- The simulator writes a delivery every three seconds. A ball is committed before it is broadcast.

## 2. Reconnect and missed balls (4 minutes)
- Every delivery receives an increasing `seq` for the match.
- The browser remembers the greatest sequence it has received.
- On reconnect it opens `/ws?matchId=demo&since=<lastSeq>`.
- The server registers the socket and replays all persisted balls with `seq > since` in ascending order while holding the hub lock. Live broadcasts wait until replay completes.
- The client de-duplicates by `seq`, so a delivery seen in both the initial REST load and replay is not shown twice.

## 3. Score calculation (3 minutes)
- Runs are summed from persisted delivery totals.
- Wickets are counted from wicket flags.
- Overs are calculated only from legal balls: `floor(legal/6).(legal%6)`.
- Run rate is total runs divided by legal overs.

## 4. Prediction locking and scoring (3 minutes)
- A unique database constraint prevents more than one prediction per user, match, innings and over.
- The API rejects a prediction once the requested over has started.
- At the end of an over, the simulator totals that over and awards 10 points for an exact bucket, 3 for an adjacent bucket and 0 otherwise.

## 5. AI guardrails (3 minutes)
- Commentary receives only the current ball's structured facts. It runs asynchronously after persistence and live fan-out, so an LLM delay cannot block the ball feed.
- Ask-the-match computes score, run rate, last ball and top batter from stored rows. The answer is not delegated to a generative model; unsupported questions receive an explicit refusal.
- Chat moderation uses a provider-backed classifier when `GROQ_API_KEY` is configured and returns HTTP 422 for blocked content. The local fallback is intentionally conservative and should be replaced with a production moderation service.

## 6. What breaks at 100,000 fans? (3 minutes)
- The in-process WebSocket set and a single API process become the first bottleneck.
- Run multiple stateless API instances behind a load balancer; use Redis Pub/Sub (or a durable stream) to fan out events across instances.
- Keep balls in PostgreSQL with indexes on `(match_id, seq)`; partition high-volume event tables by match/time if needed.
- Use a shared Redis rate limiter, connection limits, backpressure, and metrics. A CDN serves static frontend assets.
- For stronger delivery guarantees, use an outbox/event-stream design so a committed ball cannot be lost between database commit and publish.

## Honest implementation boundary
The supplied build is a single-instance evaluation demo. Redis multi-instance fan-out (G1), innings-end summary, push notifications, and offline PWA are not implemented. Stress-test with the evaluator's 50 clients and disclose the single-instance limitation rather than claiming 100k-fan scale.
