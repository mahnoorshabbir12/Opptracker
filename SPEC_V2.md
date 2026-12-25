# OppTracker v2: build spec

Builds on tag **`v1.0.1`** (`3f8050f`). All rules from [SPEC.md](SPEC.md) still apply unless overridden below.

## 1. Goal
Add four capabilities to the single-user OppTracker demo while keeping it free-tier friendly, secure, and strictly opt-in:
1. **Search now button** (manual discovery trigger with 1-hour cooldown, shared daily budgets, and interrupted-run recovery)
2. **Email reminders** (to the student only, 7/3/1 days before deadline — or latest due offset if late/missed — for accepted & approved items, via Resend HTTP API with `Idempotency-Key`)
3. **Document uploads** (PDF only, max 2 MB, stored in Neon; drives readiness and flags only corrupt/password-protected or expired files — scanned PDFs with no text stay readable)
4. **Gmail reading** (separate forwarded-only inbox via IMAP + app password; sender allowlist, SSRF-guarded links, no attachments, record `Message-ID` only after success)

**Out of scope:** multiple users, sending email to anyone other than the student, auto-applying, Notion/Sheets.

---

## 2. Feature Specs

### Feature 1 — Search now button
- **Endpoints:** `POST /api/search-now` (requires auth cookie, returns `202 Accepted` with `{ run_id, status }`) and `GET /api/search-now/status` (requires auth cookie; returns active/latest run progress plus cooldown seconds remaining).
- **Reuses:** `execute_daily_run()`, `find_active_run()`, `RunLog`, and `BackgroundTasks`.
- **Trigger source:** `run_log.trigger` (`"scheduled"` | `"manual"`, default `"scheduled"`).
- **1-hour cooldown:** reject manual runs with `429 Too Many Requests` + `Retry-After` if the most recent `manual` run started less than 60 minutes ago.
- **Concurrency lock:** shares the exact same active-run lock (`409 Conflict` if any run — scheduled or manual — started within 30 minutes and is still running).
- **Interrupted run recovery (Render sleep):** if a `RunLog` has `finished_at IS NULL` and `now - started_at > 30 min`, `mark_stale_runs_interrupted(db)` marks `status = "interrupted"` and `finished_at = now` so the next run picks up remaining unseen URLs cleanly (known URLs already committed are skipped).
- **Shared daily budgets (persisted in Neon so restarts never reset them):**
  - **Tavily:** **8 searches per run**, **16 searches per UTC day** (`run_log.searches_used` summed for today).
    - *Verified 2026 Tavily free limit:* **1,000 credits/month** (1 credit per basic search). `16/day × 30 = 480 credits/month` (48% of free quota).
  - **Groq:** daily token usage persisted in `groq_usage` table (`usage_date` UTC PK, `tokens_used`), checked/incremented alongside the in-memory minute limiter so container restarts never reset the 200,000 tokens/day budget.
- **UI:** "Search now" button in Shortlist header showing polled progress (`running` → `found` / `added` / `errors`), disabled with countdown when on cooldown or while a run is active.

### Feature 2 — Email reminders (Resend HTTP API)
- **Provider:** **Resend HTTP API** (`POST https://api.resend.com/emails` via `httpx`).
  - *Verified 2026 free limits:* **100 emails/day**, **3,000 emails/month**, `429` at cap (no overages). `onboarding@resend.dev` requires no custom domain and restricts sending strictly to the Resend account email.
- **Opt-in consent:** `profile.email_reminders_enabled` (bool, default `false`) and `profile.reminder_email` (nullable str). Turning on `email_reminders_enabled` in Profile counts as approval to email `reminder_email` (must match `ALERT_EMAIL` env var).
- **Eligibility to email:**
  - `profile.email_reminders_enabled == True` and `reminder_email` matches `ALERT_EMAIL`
  - `opportunity.status == "accepted"` (skip `closed`, `skipped`, `new`, `needs_review`)
  - linked `action.state IN ("approved", "edited")`
  - `days_left >= 0` and at least one offset in `(7, 3, 1)` is due (`days_left <= offset`).
- **Late / missed run handling:** if a daily run was late or missed, send **only the latest due reminder offset** once (e.g., if `days_left == 2`, the due offsets are `[7, 3]`, so send `3` once instead of skipping or bursting both `7` and `3`).
- **Claim-before-send + Resend `Idempotency-Key` + retries:**
  - Insert `email_log` row with `status = "sending"` **before** calling Resend (protected by `UNIQUE (opportunity_id, reminder_days, deadline_date)`).
  - Pass deterministic `Idempotency-Key: opptracker/<opp_id>/<reminder_days>/<deadline_date>` (Resend stores keys for 24 hours).
  - Retry transient failures (`5xx`, `429`, network timeout) with backoff (up to 3 attempts); mark row `"sent"` with `provider_message_id` on success, or `"failed"` with `last_error` so a later run can retry cleanly.
- **Env vars:** `RESEND_API_KEY`, `RESEND_FROM` (`onboarding@resend.dev`), `ALERT_EMAIL`.

### Feature 3 — Document uploads (PDF only, stored in Neon)
- **Storage:** `document` table (`id`, `doc_type`, `filename`, `content_type`, `size_bytes`, `issued_date`, `content BYTEA`, `is_readable`, `read_error`, `created_at`, `updated_at`).
- **Validation & security (all routes require login):**
  - PDF only: verify `.pdf` extension / `application/pdf` AND `%PDF-` magic header bytes.
  - **Server-enforced 2 MB limit** (`MAX_DOCUMENT_BYTES = 2 * 1024 * 1024`; reject larger with `413 Payload Too Large` before saving).
  - **Readability rule:** parse locally with `pypdf.PdfReader`. **A scanned PDF with 0 extracted text is still readable (`is_readable = True`).** Flag `is_readable = False` **only** when the PDF is corrupt (parse error / 0 pages) or password-protected (`reader.is_encrypted == True`).
  - **Privacy:** never send document bytes or extracted text to Groq.
- **Readiness integration:** uses uploaded `document` rows instead of `profile.documents_ready`. Flags missing, corrupt/password-protected, and expired documents (e.g. a reference letter older than 12 months when a listing specifies a max age).
- **UI:** Documents manager inside **Profile** (upload, replace, delete, download, doc type, issue date, unreadable/expired badges).

### Feature 4 — Gmail reading (dedicated forwarded-only inbox)
- **Safety boundary:** reads **only** a dedicated Gmail address that the student forwards opportunity emails to, using `imaplib.IMAP4_SSL("imap.gmail.com", 993)` + a Google App Password.
- **Sender allowlist:** process **only** messages whose `From` address matches `IMAP_ALLOWED_SENDERS` (comma-separated env var of the student's own addresses). Ignore all other senders.
- **Untrusted data & no attachments:** never open, save, or decode attachments. Extract plain-text body (or stripped HTML fallback). Wrap inside `<PAGE_DATA>` prompt-injection boundary.
- **SSRF guard on links:** any URL extracted from an email passes through `validate_public_url()` before fetching/saving; blocked URLs are rejected/logged.
- **Commit `Message-ID` only after success:** insert into `processed_email` (`UNIQUE (message_id)`) **only after** processing finishes cleanly (so transient errors allow retry next run).
- **Pipeline reuse:** extraction → `evaluate_opportunity()` → `deduplicate_opportunities()`. Unclear or missing deadline → `status = "needs_review"`.
- **Env vars:** `IMAP_HOST`, `IMAP_PORT`, `IMAP_EMAIL`, `IMAP_APP_PASSWORD`, `IMAP_FOLDER`, `IMAP_ALLOWED_SENDERS`.

---

## 3. Database Migrations (Separate Number Per Feature)
- `0002_search_now_and_quotas.py` — `run_log.trigger`, `run_log.searches_used`, `run_log.status`; `groq_usage` table
- `0003_email_reminders.py` — `profile.email_reminders_enabled`, `profile.reminder_email`; `email_log` table with `UNIQUE (opportunity_id, reminder_days, deadline_date)` and `status` (`sending`/`sent`/`failed`)
- `0004_documents.py` — `document` table (`content BYTEA`, `size_bytes <= 2097152`, `is_readable`, `read_error`)
- `0005_processed_email.py` — `processed_email` table (`UNIQUE (message_id)`)

---

## 4. Build Order
1. Feature 1: Search now button + `0002` migration + tests + Neon migrate + live smoke test + commit
2. Feature 2: Email reminders (Resend) + `0003` migration + tests + Neon migrate + live smoke test (if key set) + commit
3. Feature 3: Document uploads (PDF in Neon) + `0004` migration + tests + Neon migrate + live smoke test + commit
4. Feature 4: Gmail reading (IMAP) + `0005` migration + tests + Neon migrate + live smoke test (if creds set) + commit
5. Final: full pytest + `npm run build` + `.env.example` & `DEPLOY.md` + tag **`v2.0`**
