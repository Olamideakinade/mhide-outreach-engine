# Mhide Client Acquisition Engine

Autonomous, zero-cost-to-start international website client discovery, website auditing, email verification, and deliverability-safe outreach engine (no Apollo, no manual CSV uploads).

## Build Status

- [x] **Phase 1 — Foundation:** Project scaffold, safe config (`DRY_RUN=true`, `REVIEW_MODE=true`), SQLite WAL database schema, international city/niche presets, pluggable adapter interfaces, `/health` & `/presets` endpoints, foundation test suite.
- [x] **Phase 2 — Discovery:** OpenStreetMap Overpass adapter (with mirror failover & cache) + automatic OpenStreetMap Nominatim fallback (verified live), normalization, deduplication, suppression filtering, and campaign/discovery API routes.
- [x] **Phase 3 — Audit & Email:** Website qualification scanner (HTTPS/SSL, viewport, parked/404, copyright year, CTA/form, SEO, legacy builder, corporate chain name/domain filter, WAF `401/403/429` safety), Google PageSpeed Insights client, email crawler (`mailto:`, JSON-LD, obfuscated, same-domain contact links, `robots.txt`), junk filter, ranker, and cached DNS/MX verifier.
- [x] **Phase 4 — Copy Engine:** Grounded 3-step sequence builder (`template` zero-key default + optional `gemini`/`openai` REST adapters with auto-fallback), evidence checks for first-email findings and unsupported commercial claims, strict safety linter (blocks placeholders, spam triggers, links in Email 1, out-of-range length, missing opt-out), plus draft review/edit/approve/discard/regenerate API routes.
- [x] **Phase 5 — Gmail & Safety:** Gmail SMTP/IMAP adapter (`mhide.dev@gmail.com` App Password + custom-domain ready), timezone-aware morning windows, daily warm-up ramp (`15/day` default, `30/day` Gmail ceiling), atomic send claims (zero double-sends), reply/unsubscribe/hard-bounce watcher with quoted-line stripping, and 5% bounce-rate circuit breaker.
- [x] **Phase 6 — Dashboard & E2E:** Single-server web dashboard with staged background pipeline progress, Overview, Campaigns, Leads Explorer + Audit Drawer, Approval Queue with live lint & editing, Inbox & Replies, Settings & Safety, CSV backup export, and full E2E dry-run verification.
- [x] **Phase 7 — Autonomous Engine, Live % Loader & Upgraded UI:** Real-time background job progress tracker with radial `0%–100%` loading overlay (minimizable floating pill + per-lead progress), global instant search (`⌘K`), Autonomous Autopilot loop (poll inbox → replenish low campaigns → paced timezone send), Brave/Google CSE Search API adapter, DM/WhatsApp script & smart reply assistant, warm-up stage advisor, editable lead fields + auto re-audit, manual email add with instant MX verification, and campaign deletion.
- [x] **Phase 8 — Reliability, Identity Verification & Evidence Rebuild:**
  - Instant non-blocking `/healthz` probe (`render.yaml`) + cached `/health` (`?deep=1` for live DB table counts), Postgres `connect_timeout=5`, and mutex-protected threaded `POST /outreach/autopilot/run-now` so Render health checks never time out.
  - **Business Identity Verification** (`app/services/identity_verifier.py`): blocks regulatory/government domains, directories, foreign ccTLDs, closed businesses, and cross-business email leaks.
  - **Client Fit Queue** (`/opportunities/queue?bucket=CLIENT_FIT`): reuses the qualification engine and requires verified identity, a scored opportunity, and verified business email or WhatsApp contact; returns the evidence and score reasons in web and iOS leads views.
  - **Reply-to-client pipeline:** progresses qualified replies through interested, meeting, and proposal stages; each stage change schedules a timezone-aware next-action reminder, while marking a lead lost requires a reason shown in the timeline.
  - **Reply Triage:** unknown received replies can be rechecked with the existing deterministic classifier; bounce notices are not replyable or included in reply metrics. Rechecking never sends a reply and still applies suppression/sequence stops for detected opt-outs.
  - **Campaign Learning:** the dashboard reports reply and win observations by niche, country, website condition, and channel only after 10 distinct real contacts per segment; it is descriptive and never auto-changes targeting or sending.
  - **12-Status Website Auditing** (`app/services/scanner.py`): `WORKING`, `WORKING_WITH_REDIRECT`, `TEMPORARILY_UNAVAILABLE`, `BOT_PROTECTED`, `ACCESS_RESTRICTED`, `DNS_FAILURE`, `SSL_OR_TLS_ERROR`, `CONNECTION_TIMEOUT`, `CONFIRMED_OFFLINE`, `NO_WEBSITE_FOUND`, `IDENTITY_MISMATCH`, `UNKNOWN`.
  - **10-Status Honest Email Verification** (`app/services/email_finder.py`): `VERIFIED_PUBLIC_BUSINESS_EMAIL`, `VERIFIED_BUSINESS_DOMAIN`, `MX_AVAILABLE_UNCONFIRMED_MAILBOX`, `UNVERIFIED`, `INVALID_SYNTAX`, `DOMAIN_NOT_FOUND`, `ROLE_BASED_EMAIL`, `PERSONAL_EMAIL`, `CONFLICTING_EMAIL`, `NO_PUBLIC_EMAIL_FOUND` (MX never falsely proves mailbox existence).
  - **Recoverable Archive & Reset** (`app/services/archive_reset.py`, `POST /campaigns/archive-and-reset`, `GET /campaigns/archives`): saves full JSON backup + DB `ArchiveSnapshot`, clears stale campaigns/leads, preserves ALL sent outreach history, suppression list, credentials, and settings.
  - **11-Stage Resumable Pipeline** (`app/services/pipeline.py`, `POST /campaigns/{id}/run-resumable-pipeline`) & **Telegram Draft Approval HUD** (`app/services/telegram_notifier.py`).

## Quick Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

> **Important:** Leave `DRY_RUN=true` and `REVIEW_MODE=true` while setting up and testing. Never commit `.env` or your Gmail App Password.

## Launch the Dashboard

```bash
.venv/bin/uvicorn app.main:app --reload
```

Then open **`http://127.0.0.1:8000`** in your browser.
API docs are also available at `http://127.0.0.1:8000/docs`.

## Gmail Setup (When Ready to Send Real Emails)

1. Enable **2-Step Verification** on `mhide.dev@gmail.com`.
2. Generate a **16-character App Password** in Google Account → Security → App Passwords.
3. Paste it into `SMTP_PASSWORD` in `.env` (never in code).
4. In **Settings & Safety**, click **Test SMTP & IMAP**, then **Send Test Email to Self**.
5. Start safely at **10–15 emails/day** (default cap is `15/day`, clamped at `30/day` for `@gmail.com`). When you land Client #1, switch to a custom domain simply by updating `SENDER_EMAIL`, `SMTP_HOST`, `IMAP_HOST`, and `SMTP_PASSWORD` in `.env`.

## Cloud Operation and PC Sync

The Render PostgreSQL database is the source of truth while the PC is offline. The desktop app uses `data/outreach.db`, pulls the latest cloud snapshot before reporting ready, then pulls and pushes changes approximately once per minute while running. `start.sh` selects this local SQLite mirror by default; an explicitly exported `DATABASE_URL` still takes precedence.

The cloud Autopilot is separate from the desktop copy. Keep the PC Autopilot disabled while cloud sending is enabled to avoid two schedulers sending from separate database copies. The GitHub Actions workflow wakes Render every 10 minutes and runs the Gmail SMTP/IMAP tick, which is required because Render Free blocks outbound SMTP. GitHub scheduled workflows are best-effort and are not a strict uptime guarantee.

For cloud email sending, configure these repository Actions secrets directly in GitHub (never commit them or paste them into chat):

- `DASHBOARD_PASSWORD` — the Render dashboard password, used to trigger cloud Autopilot.
- `DATABASE_URL` — the same shared PostgreSQL URL used by Render.
- `SMTP_PASSWORD` — the Gmail App Password used by the GitHub SMTP runner.

The workflow reports warnings when the email-runner secrets are missing. A successful Render health ping alone does not mean email sending is enabled.

## Run Tests

```bash
.venv/bin/pytest -v
```
