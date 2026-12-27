# OppTracker Deployment Checklist

Deployment is postponed until local development and smoke tests are complete.
Work through these steps in order when you are ready to go live on Render + Neon + GitHub Actions.

## 1. Accounts & Keys Needed (save locally in `.env` for smoke tests first)

- [ ] **Neon Postgres (free tier):** create project, copy the **direct (non-pooler)** connection string (hostname **without** `-pooler`, e.g. `postgresql://USER:PASS@ep-xxx.neon.tech/neondb?sslmode=require`) into `DATABASE_URL` (`config.py` auto-normalizes it to `postgresql+psycopg://`).
  - *Why direct instead of pooler:* Alembic DDL migrations and LangGraph `PostgresSaver` benefit from direct Postgres connections (no PgBouncer transaction-pooler quirks with prepared statements).
  - *Do not use Render Postgres (expires after 30 days).*
- [ ] **Groq API (free tier):** create key at `https://console.groq.com/keys`, set `GROQ_API_KEY` and confirm `GROQ_MODEL=openai/gpt-oss-120b` rate limits in the Groq console.
- [ ] **Tavily Search API (free credits):** create key, set `TAVILY_API_KEY`.
- [ ] **Google Cloud Service Account & Calendar:**
  1. Enable the Google Calendar API in Google Cloud Console.
  2. Create a Service Account and download its JSON key (never commit it).
  3. Create a calendar named **`OppTracker`** in Google Calendar.
  4. Share `OppTracker` with the service account email (**Make changes to events**).
  5. Turn on default notifications on the `OppTracker` calendar (do not rely on per-event overrides).
  6. Set `GOOGLE_SERVICE_ACCOUNT_JSON` (full JSON string) and `CALENDAR_ID` (from calendar settings).
- [ ] **Owner account:** choose `OWNER_EMAIL` and a unique `OWNER_PASSWORD` of at least 8 characters. Public signup is disabled; the owner provisions accounts from the app.
- [ ] **Optional demo account:** set `DEMO_PASSWORD` to enable the isolated demo account. Leave blank to disable it.
- [ ] **App secrets:** generate strong random values for:
  - `SESSION_SECRET`
  - `CRON_SECRET`

## 2. Database Migrations on Neon

Run from repo root once `.env` has `DATABASE_URL`:

```bash
alembic -c backend/alembic.ini upgrade head
```

## 3. Deploy Web Service on Render (Free Plan)

- [ ] Push repository to GitHub (make sure `.env` and any service-account `.json` are NOT committed).
- [ ] Create Render Blueprint from [render.yaml](render.yaml) (uses `plan: free`, `PYTHON_VERSION: 3.12.7`, `COOKIE_SECURE: "true"`, `ENVIRONMENT: production`).
- [ ] Add the `sync: false` values from `render.yaml`: `DATABASE_URL`, `GROQ_API_KEY`, `TAVILY_API_KEY`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `CALENDAR_ID`, `OWNER_EMAIL`, `OWNER_PASSWORD`, `DEMO_PASSWORD`, `SESSION_SECRET`, `CRON_SECRET`, `RESEND_API_KEY`, `ALERT_EMAIL`, `IMAP_EMAIL`, `IMAP_APP_PASSWORD`, and `IMAP_ALLOWED_SENDERS`.
- [ ] Keep `IMAP_ENABLED=false` until the dedicated forwarded-only inbox and sender allowlist are ready.
- [ ] Confirm deploy runs the Alembic migration and account bootstrap before Uvicorn, and `/api/health` returns `{"data":{"status":"ok","database":"ok"}}`.
- [ ] Confirm the live URL shows the **Sign in** screen, rejects wrong passwords, and the owner can provision a second account.

## 4. Verify Client IP Header Behind Render's Proxy

- [ ] Send a failed login attempt to the live Render URL (including one with a fake `X-Forwarded-For: 1.2.3.4` header).
- [ ] Check Render logs for the warning line from `app.routes.auth`:
  `Failed login attempt client_ip=... cf_connecting_ip=... x_forwarded_for=...`
- [ ] Confirm `client_ip` equals `cf_connecting_ip` (your real IP) and **not** the fake `X-Forwarded-For` IP.
- [ ] Confirm the failed-login warning uses Render's trusted client IP header and ignores a forged `X-Forwarded-For` value.

## 5. GitHub Actions Daily Run

- [ ] Add GitHub repository secrets:
  - `RENDER_URL` (e.g. `https://opptracker.onrender.com`)
  - `CRON_SECRET` (exact same value as Render)
- [ ] Trigger `.github/workflows/daily.yml` manually via **Actions → Daily OppTracker Run → Run workflow**.
- [ ] Confirm it wakes Render, starts `POST /internal/daily`, polls `GET /internal/daily/status` every minute until finished, and adds real listings.
- [ ] Confirm cron schedule `0 2 * * *` (07:00 Pakistan time) is enabled.

## 6. v2 Setup (Email Reminders & Dedicated Gmail Inbox)

- [ ] **Resend HTTP API (free tier: 100 emails/day, 3,000/month):**
  1. Create a free account at `https://resend.com` and generate an API key (`RESEND_API_KEY`).
  2. Set `RESEND_FROM=onboarding@resend.dev` (no custom domain required — restricts delivery to your own signup email).
  3. Set `ALERT_EMAIL` to the exact email address used for your Resend account.
  4. Verify the owner address in OppTracker → **Profile**, then enable **Email reminders** to grant opt-in consent.
- [ ] **Dedicated Forwarded-Only Gmail Inbox (IMAP + App Password):**
  1. Create a **separate** Gmail address exclusively for forwarded opportunity emails (never your personal inbox).
  2. Enable 2-Step Verification on that dedicated account and generate a 16-character **App Password**.
  3. Set `IMAP_ENABLED=true`, `IMAP_EMAIL`, `IMAP_APP_PASSWORD`, and `IMAP_ALLOWED_SENDERS` (comma-separated list of your own addresses allowed to forward mail). Keep `IMAP_ENABLED=false` until the dedicated inbox is ready.
- [ ] Run migrations on Neon: `alembic -c backend/alembic.ini upgrade head` (`0002` through `0007`).
- [ ] Confirm uploaded documents drive missing, unreadable, and expired readiness flags and are never sent to Groq.
- [ ] Send one test reminder to the verified student address; confirm disabled consent sends nothing.
- [ ] Forward one allowlisted opportunity email into the dedicated inbox; confirm other senders and attachments are ignored.

## 7. Final Verification

- [ ] Approve one pending action → confirm 4 all-day events created once in `OppTracker` (7, 3, 1 days before + deadline).
- [ ] Reject one pending action → confirm 0 events created and rejection saved.
- [ ] Verify no secrets appear in git history or client bundle.
- [ ] Review 20 real listings by hand; record source, eligibility, deadline, and whether the item is still open.
