# Jarvis

Your personal AI that gets things done. Tell Jarvis what you need in one sentence — it finds the right place, checks your calendar, phones the business to book, and adds it to your calendar, showing every step as it goes.

```
You:    Book me a haircut tomorrow afternoon

Jarvis: ✓ search_places    Throne Barbershop · ★ 4.8
        ✓ check_calendar   Free 12:00–17:00
        ✓ call_business    Booked for 2pm
        ✓ add_to_calendar  Haircut at Throne Barbershop, Sat 2pm
```

## Features

| | |
|---|---|
| **Planning** | An LLM turns the request into a plan of tool calls, using today's date and your saved preferences. |
| **Places search** | Google Places API (New), falling back to the legacy Places API. Includes phone numbers. |
| **Calendar** | Checks free/busy for the requested window and adds confirmed bookings. Uses your own Google Calendar if you signed in with Google, otherwise an optional shared service-account calendar. |
| **Phone calls** | Twilio calls the business, speaks (ElevenLabs or Polly), listens and books. The calendar step waits until the call confirms a time. Live transcript in the dashboard. |
| **Inbound calls** | Call your Twilio number and talk to Jarvis; it recognises you by your saved phone number. |
| **Memory** | Name, location, preferred time, phone and anything else you add — used in every request. |
| **Approval** | Every real call shows an approval card first — nothing is dialled without your tap. |
| **Fallbacks** | If a place is full or doesn't answer, Jarvis calls the next search result (up to 3 calls). |
| **Reservations** | "Table for 4 Friday at 7pm" — party size and notes are passed on the call. |
| **Questions** | "Call the pharmacy and ask if they're open Sunday" — Jarvis reports the answer. |
| **Upcoming** | Everything Jarvis booked, with Reschedule and Cancel (both done by calling the business). |
| **Repeat bookings** | "Every 4 weeks" — a daily job prepares the next booking for your approval. |
| **Reminders** | Free Google Calendar reminders (pop-up 1h before, email the day before) and browser notifications. |
| **Voice input** | Speak commands using the browser's built-in speech recognition. |
| **History** | Every task is stored with its plan, the output of each step and a summary of each call. |

Anything without credentials runs in **simulated mode** with clearly labelled sample results, so the whole app works locally with only an OpenAI key.

## Quick start

```bash
git clone https://github.com/Parsa-Meshkini/Jarvis.git
cd Jarvis
cp .env.example .env          # add OPENAI_API_KEY and SECRET_KEY at minimum
docker compose up --build -d
```

Open http://localhost:3000. The API is on http://localhost:8000 (interactive docs at `/docs`).

`docker compose up` starts Postgres, Redis, the API, the background worker, the frontend and ngrok.

### Phone calls

1. Fill in the Twilio variables and `NGROK_AUTHTOKEN` in `.env`.
2. Set `TEST_BUSINESS_PHONE` to **your own number** while testing — every call then goes to you instead of the business.
3. Point your Twilio number's voice webhook at ngrok (for inbound calls):
   ```bash
   python scripts/update_twilio_webhook.py
   ```
4. Only set `ALLOW_REAL_BUSINESS_CALLS=true` (and clear `TEST_BUSINESS_PHONE`) when you really want Jarvis to phone businesses.

All Twilio webhooks verify the `X-Twilio-Signature` header.

### Google sign-in and calendar

Create an OAuth client in Google Cloud Console, enable the Calendar API, and set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REDIRECT_URI` (it must match the console exactly). Users who sign in with Google get their own primary calendar used for availability and bookings.

## Running without Docker

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
docker compose up -d postgres redis                    # or your own instances

python run.py                                          # API on :8000
arq app.workers.agent_worker.WorkerSettings            # worker (optional — without it tasks run in the API process)
cd frontend && npm install && npm run dev              # frontend on :3000
```

## Tests

```bash
docker compose up -d postgres redis
docker compose exec postgres psql -U jarvis -c "CREATE DATABASE jarvis_test"   # once
pytest                                # against Postgres + Redis
JARVIS_TEST_LITE=1 pytest             # SQLite, no Redis (exercises the fallbacks)
```

External services are never called by the tests; OpenAI, Google and Twilio are mocked at the HTTP/client boundary.

## API

| Method | Path | |
|---|---|---|
| POST | `/auth/register`, `/auth/login` | Email + password |
| GET | `/auth/me` | Current user |
| GET | `/auth/google` | Google sign-in |
| POST | `/command` | Queue a task (`{"user_input": "..."}`) → `202 {task_id}` |
| GET | `/tasks`, `/tasks/{id}` | Task history with plan steps and outputs |
| DELETE | `/tasks/{id}` | Delete a task |
| GET/POST | `/memory` | Read / save a preference |
| DELETE | `/memory/{key}` | Remove a preference |
| GET | `/integrations` | Which integrations are live vs simulated |
| POST | `/tasks/{id}/approve`, `/tasks/{id}/decline` | Answer an approval card |
| GET | `/bookings` | Upcoming bookings |
| POST | `/bookings/{id}/cancel`, `/bookings/{id}/reschedule` | Change a booking (via a call) |
| GET | `/voice/calls`, `/voice/calls/{id}` | Calls, live transcripts and summaries |
| GET | `/health` | Database and Redis status |

## Project layout

```
app/
  agents/      planner (LLM → plan), executor (runs steps), memory, prompts
  api/         auth, tasks + memory routes, Twilio voice webhooks
  core/        settings, logging, Redis client, public-URL discovery
  models/      SQLAlchemy models
  services/    auth, LLM client, task runner, call state
  tools/       search_places, check/add calendar, call_business, date/time parsing
  workers/     ARQ worker
frontend/      React + Vite + Tailwind
tests/         pytest suite
scripts/       Twilio helpers
```

## Configuration

See [`.env.example`](.env.example) for every variable with comments. Never commit `.env` or service-account key files.

## License

MIT
