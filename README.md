# OppTracker

OppTracker helps university students track internships, scholarships, research programmes, and funded exchanges. It discovers listings, checks them against a student profile, tracks document readiness, and proposes deadline actions for approval. It never applies or sends applications.

## What it includes

- Owner-provisioned student and demo accounts with isolated profiles, listings, approvals, documents, and run history.
- Daily search and an authenticated **Search now** action with cooldowns and shared daily budgets.
- Structured listing extraction, eligibility review, deterministic scoring, and deadline corrections.
- PDF uploads stored in Postgres. Scanned PDFs remain usable; corrupt, protected, and expired files are flagged. PDF content is never sent to the language model.
- Approval-gated Google Calendar events and opt-in deadline reminders through Resend.
- Optional forwarded-only Gmail reading through IMAP. It stays disabled unless `IMAP_ENABLED=true` and an allowed-sender list is configured.
- Saved opportunities, application-stage tracking, private notes, and CSV shortlist export.
- A persistent preparation timer for accepted opportunities, plus prefilled Gmail compose drafts that the student reviews and sends themselves.
- Due-soon source refreshes during daily follow-up; listings within seven days are re-fetched and re-extracted at most once per 20 hours.
- Ambiguous eligibility notes are checked with Groq using only degree, semester, CGPA, and nationality. If the model or token budget is unavailable, the item remains marked for student review.

## Discovery workflow

Search runs use a LangGraph coordinator with seven specialist nodes: opportunity scanner, eligibility filter, priority scoring, document readiness, decision, action, and follow-up/learning. The coordinator routes each extracted listing through those nodes, then refreshes existing opportunities and reminders. The scanner owns Tavily search and Groq extraction; the later nodes apply the rule-based checks and write eligible results to the database.

Calendar approval is a separate LangGraph interrupt/resume workflow. The action node does not create calendar events during discovery: a student first accepts an opportunity, reviews the proposed events, and then approves them.

The tracker exports CSV for spreadsheet import. Direct Sheets/Notion synchronization and phone push notifications are not configured; they need additional provider credentials or a push delivery service. Email deadline reminders continue through Resend when configured and enabled.

## Local setup

1. Copy `.env.example` to `.env` and set a local database URL plus the account and API settings you plan to use. Keep `.env` out of Git.
2. Install Python dependencies from `backend/requirements.txt` and `backend/requirements-dev.txt`.
3. Install and build the frontend:

   ```powershell
   cd frontend
   npm ci
   npm run build
   cd ..
   ```

4. Apply database migrations and initialize the owner/demo accounts:

   ```powershell
   alembic -c backend/alembic.ini upgrade head
   $env:PYTHONPATH = "backend"
   python -m app.cli bootstrap
   ```

5. Start the app from the repository root:

   ```powershell
   uvicorn app.main:app --app-dir backend --reload
   ```

   The app runs at `http://127.0.0.1:8000`. Sign in with `OWNER_EMAIL` and `OWNER_PASSWORD`. Public signup is disabled; provision student accounts from the owner’s **Accounts** tab.

## Configuration

See [.env.example](.env.example) for all variables. Core services use `DATABASE_URL`, `GROQ_API_KEY`, `TAVILY_API_KEY`, Google Calendar credentials, and the owner/session/cron settings. Resend reminders need `RESEND_API_KEY`, `RESEND_FROM`, and `ALERT_EMAIL`. Gmail reading additionally needs a separate forwarded-only Gmail inbox, an app password, and `IMAP_ALLOWED_SENDERS`.

Calendar event creation requires a calendar assigned to the account and shared with the Google service account. Keep `IMAP_ENABLED=false` until the dedicated inbox is ready.

## Checks

Run backend tests from `backend/` and the frontend production build from `frontend/`:

```powershell
cd backend
pytest -q
cd ..\frontend
npm run build
```

For the deployment and live-service checklist, see [DEPLOY.md](DEPLOY.md). The automated daily workflow runs at 02:00 UTC and polls Render while a run is active.
