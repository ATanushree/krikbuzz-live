# Krikbuzz Live — Real-time Cricket Match Centre

A mobile-first cricket match centre built for the AccioJob India AI Open Round 2 brief.

## Stack
- React + Vite frontend
- FastAPI REST API + WebSocket hub
- PostgreSQL (SQLite fallback for quick local development)
- JWT bearer authentication, hashed passwords, fan/admin roles
- Persistent balls, predictions and chat
- Background demo ball simulator (one delivery every 3 seconds)

## Run locally (fastest)

### Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\\Scripts\\activate
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
API health: http://localhost:8000/api/health  
Swagger docs: http://localhost:8000/docs

### Frontend (new terminal)
```bash
cd frontend
npm install
npm run dev
```
Open http://localhost:5173. Frontend defaults to API http://localhost:8000. Override with `VITE_API_URL`.

## Run with Docker
```bash
cp backend/.env.example .env
# Set a long random JWT_SECRET in .env
docker compose up --build
```
Open http://localhost:8080. API docs at http://localhost:8000/docs.

## Required API contract
- `GET /api/health`
- `POST /api/auth/signup`, `POST /api/auth/login`
- `GET /api/matches`
- `GET /api/matches/{id}/balls?since={seq}`
- `WS /ws?matchId={id}&since={seq}`
- `POST /api/matches/{id}/predictions`
- `GET /api/matches/{id}/leaderboard`
- `POST /api/matches/{id}/chat`
- `POST /api/matches/{id}/ask`
- `POST /api/matches/{id}/simulate` (admin-only)

## Demo behavior
The `demo` match seeds an opening over and then runs continuously. Every persisted ball has a monotonically increasing sequence per match. The frontend requests balls on initial load and connects with the last seen sequence to catch up. Commentary is generated deterministically from ball facts and never blocks delivery persistence/broadcast.

## AI and safety notes
`Ask the match` computes facts from persisted deliveries and refuses unsupported questions. It does not let an LLM generate score numbers. Set `GROQ_API_KEY` to enable LLM-generated ball commentary (asynchronously after the ball is broadcast), Groq-based chat moderation, and optional phrasing support. Commentary prompts receive only the current delivery facts. Ask-the-match facts remain computed from the database; the LLM is never allowed to invent score numbers. Without a key, deterministic commentary and a conservative local moderation fallback keep the demo operational. Never commit API keys.

## Important production hardening before submission
1. Set a strong `JWT_SECRET`; configure exact frontend origin in `CORS_ORIGINS`.
2. Promote the first admin securely via a one-time database operation; public signup always creates `fan` users.
3. Use managed PostgreSQL and persistent storage. Do not use SQLite for multi-instance deployment.
4. Use Redis pub/sub and a shared rate-limit store before running multiple API instances.
5. For strict replay/live ordering under concurrent writes, use a per-match replay barrier or a durable event broker; the included single-instance demo is designed for the evaluation walkthrough and should be stress-tested.
6. Configure a real moderation provider and add automated tests for auth, score math, prediction locking/scoring, replay, and rate limits.

## AI usage disclosure (adapt honestly)
AI assistance was used to scaffold parts of the application, draft UI and API code, and prepare documentation. The developer reviewed and should be able to explain every submitted line, especially JWT auth, sequence/replay logic, prediction scoring, WebSocket fan-out, and grounded Q&A. Update this disclosure to match the tools actually used.

### Admin bootstrap
Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` before first startup to create an admin account. Public signup cannot self-assign admin. The simulator runs automatically; the admin-only simulate route reports its current status.
