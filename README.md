<p align="center">
  <img src="frontend/public/banner.png" alt="Jarvis, the assistant that picks up the phone for you" width="720">
</p>

# Jarvis

[![CI](https://github.com/Parsa-Meshkini/Jarvis/actions/workflows/ci.yml/badge.svg)](https://github.com/Parsa-Meshkini/Jarvis/actions/workflows/ci.yml)

**An AI assistant that makes phone calls for you.** Tell Jarvis what you need in one sentence, it finds the right place, checks your calendar, calls the business, talks to a real person, and books it. You approve every call and can listen in live.

> Work in progress, this README covers the current state of the project and will be replaced by a final one.

```
You:     Book me a haircut tomorrow afternoon

Jarvis:  ✓ Search places     High Altitude Barbershop · ★ 5.0
         ✓ Check calendar    You're free 12pm–5pm
         ☎ Okay to call?     [Call now]  [Don't call]
         ✓ Call to book      "Perfect, you're booked for 3pm. See you then!"
         ✓ Add to calendar   Haircut at High Altitude Barbershop, Sun 3pm  (reminder 1h before)
```

## What it can do

**Make calls on your behalf**
- **Book** appointments, haircuts, dentists, anything with a phone number.
- **Reserve** tables, "table for 4 Friday at 7pm, somewhere Italian".
- **Get quotes**, calls up to 3 different places with the same question and shows a comparison table with the cheapest marked; book any of them in one tap.
- **Ask a question**, "call the pharmacy and ask if they're open Sunday".
- **Reschedule or cancel** anything it booked, by calling the business back.
- **Repeat bookings**, "every 4 weeks"; Jarvis prepares the next one and asks you first.

**Talk like a person**, the conversation is written by the model from the whole call, so Jarvis reacts, corrects itself when misunderstood, and checks what it heard ("Sorry, did you say 3pm?"). Hard rules stay in code: it only uses facts you gave it, sticks to your time window, never books without a confirmed time, and ends the call when someone says goodbye. If a place can't help, it tries the next one.

**Stay in control**
- An **approval card** before every real call, nothing is dialled without your tap.
- A **live transcript** of every call, plus a short summary afterwards.
- **Test mode**: while `TEST_BUSINESS_PHONE` is set, every call rings *your* phone instead of the business.

**Answer your phone**, give out your Twilio number and Jarvis screens it: anyone who isn't you hears that it's an AI assistant, gets asked who's calling and why, and leaves a message. Calls are tagged (appointment, delivery, business, personal, likely spam), spam gets a polite goodbye, and the Calls tab shows the caller, reason and message. Numbers you allow are put straight through to your phone, blocked numbers are rejected.

**Fit your day**, checks your Google Calendar before booking, adds confirmed bookings with free reminders, remembers your name, area and preferred times, and lets you pick Jarvis's voice. Type or speak commands.

## How it works

```mermaid
flowchart LR
    A[Your request] --> B[Planner<br/>OpenAI]
    B --> C[Search<br/>Google Places]
    C --> D[Check calendar<br/>Google Calendar]
    D --> E{Approve call?}
    E -- yes --> F[Phone call<br/>Twilio + ElevenLabs]
    F --> G[Add to calendar<br/>+ Upcoming]
    E -- no --> H[Skipped]
```

The API plans and queues each request; a background worker runs the steps. During a call, Twilio sends each thing the business says to a webhook, Jarvis decides the reply, and the dashboard follows along live.

## Quick start

Requires Docker.

```bash
git clone https://github.com/Parsa-Meshkini/Jarvis.git
cd Jarvis
cp .env.example .env        # then fill in your keys (see below)
docker compose up --build -d
```

Open **http://localhost:3000**. The API is at http://localhost:8000 (interactive docs at `/docs`).

`docker compose up` starts Postgres, Redis, the API, the background worker, the frontend and an ngrok tunnel (so Twilio can reach your machine).

### Keys

Only an OpenAI key is required. Anything else that's missing runs in **simulated mode** with clearly labelled sample results.

| Feature | Variables | Where to get it |
|---|---|---|
| **Planning** (required) | `OPENAI_API_KEY` | platform.openai.com |
| Real place search | `GOOGLE_MAPS_API_KEY`, enable *Places API (New)* | Google Cloud Console |
| Google sign-in + your calendar | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, enable the Calendar API; add `http://localhost:8000/auth/google/callback` as a redirect URI | Google Cloud Console |
| Phone calls | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `NGROK_AUTHTOKEN` | console.twilio.com, dashboard.ngrok.com |
| Natural voice (optional) | `ELEVENLABS_API_KEY` | elevenlabs.io |
| Sessions | `SECRET_KEY`, any long random string | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |

Every variable is described in [`.env.example`](.env.example). Never commit `.env` or Google service-account key files.

### Making real calls safely

1. Set `TEST_BUSINESS_PHONE` to **your own number**, every call goes to you, and you play the business.
2. **Twilio trial accounts** can only call verified numbers, and play a short trial message first, **press any key** after it, or Jarvis never gets to speak.
3. Only when you really want Jarvis to phone businesses: clear `TEST_BUSINESS_PHONE` and set `ALLOW_REAL_BUSINESS_CALLS=true`.
4. For inbound calls (calling Jarvis yourself), point your Twilio number at the tunnel: `python scripts/update_twilio_webhook.py`.

All Twilio webhooks verify Twilio's request signature.

### Call screening

Calls to your Twilio number from your own saved phone (Memory, *Phone*) reach Jarvis as your assistant. Every other caller is screened for the number's **owner**: the account whose email is `SCREENING_OWNER_EMAIL`, or the first account created when that's blank (the usual single-user setup). Screened calls, their transcript and the message show in the owner's Calls tab for 30 days. Set `CALL_SCREENING=false` to turn it off.

Screening costs the inbound minutes of each call (they're usually under a minute; `MAX_SCREEN_TURNS` caps the conversation). Blocked numbers are rejected before answering, which Twilio doesn't bill. Allowed numbers are forwarded to your phone, which adds an outbound leg per minute.

### Costs

Everything runs on free tiers except the calls themselves.

| Service | Cost |
|---|---|
| OpenAI (`gpt-4o-mini`) | A fraction of a cent per request or call |
| Google Places / Calendar | Free tier covers personal use |
| Twilio | Pay per minute (trial credit covers testing); calls from your Twilio number |
| ElevenLabs | Free plan: 10,000 characters a month (~15–20 calls). Then Jarvis switches to Twilio's standard voice automatically |
| Reminders, voice input, notifications | Free (Google Calendar reminders, the browser's own speech recognition and notifications) |

## Development

Run without Docker:

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
docker compose up -d postgres redis

python run.py                                   # API on :8000
arq app.workers.agent_worker.WorkerSettings     # worker (optional, without it, tasks run in the API process)
cd frontend && npm install && npm run dev       # dashboard on :3000
```

Tests (no external service is ever called, OpenAI, Google and Twilio are mocked):

```bash
docker compose up -d postgres redis
docker compose exec postgres psql -U jarvis -c "CREATE DATABASE jarvis_test"   # once
pytest                         # against Postgres + Redis
JARVIS_TEST_LITE=1 pytest      # SQLite and no Redis, to exercise the fallbacks
```

If the dashboard shows a blank page after editing frontend code, restart the dev server: `docker compose restart frontend`.

## Project layout

```
app/
  agents/      planner (request → plan), executor (runs steps, pauses for approval), memory, prompts
  api/         auth, tasks / memory / bookings / voices routes, Twilio webhooks
  core/        settings, logging, Redis client, public-URL discovery
  models/      users, tasks, steps, bookings, preferences
  services/    task runner, call conversation (call_flow), call state, bookings, voices, LLM client
  tools/       search, calendar, calling (book / ask / quote / reschedule / cancel), date & time parsing
  workers/     background worker + daily repeat-booking job
frontend/      React + Vite + Tailwind dashboard; public/brand has the logo and its alternatives
tests/         pytest suite
scripts/       Twilio helpers
```

## API

| Method | Path | |
|---|---|---|
| POST | `/auth/register`, `/auth/login` | Email + password |
| GET | `/auth/google`, `/auth/me` | Google sign-in, current user |
| POST | `/command` | Run a request (`{"user_input": "..."}`) → `202 {task_id}` |
| GET / DELETE | `/tasks`, `/tasks/{id}` | History with every step's output |
| POST | `/tasks/{id}/approve`, `/tasks/{id}/decline` | Answer an approval card |
| POST | `/tasks/{id}/quotes/{i}/book` | Book with a quoted business |
| GET / POST / DELETE | `/memory`, `/memory/{key}` | Saved preferences |
| GET | `/bookings` | Upcoming bookings |
| POST | `/bookings/{id}/cancel`, `/bookings/{id}/reschedule` | Change a booking (via a call) |
| GET / PUT | `/voices`, `/voices/selected` | Jarvis's call voice |
| GET | `/voice/calls`, `/voice/calls/{id}` | Calls, live transcripts and summaries |
| GET / POST / DELETE | `/screening`, `/screening/rules`, `/screening/rules/{id}` | Call screening allow and block list |
| GET | `/integrations`, `/health` | What's configured; database and Redis status |

## Known limitations

- Calls are made one at a time; long hold queues and phone menus ("press 1 for…") aren't handled yet.
- Speech recognition on calls can mishear, Jarvis checks unclear answers, but always review the transcript.
- The name "JARVIS" belongs to Marvel. Fine for a personal project; a public launch would need its own name.

## License

MIT
