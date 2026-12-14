# Vercel public dashboard and Neon database

This profile uses Vercel Hobby for the FastAPI API and public, read-only job
listings, plus Neon Free for PostgreSQL. It does not host Ollama. Job matching,
cover-letter generation and the in-process feed scheduler stay disabled in
the hosted API. Application submission is always manual. Optional hourly feed collection
uses GitHub Actions and writes new listings to Neon.

The public page at `/` queries only job listing summary columns. It does not
expose descriptions, cover letters, approvals, or application tracking. All
`/api/*` endpoints remain protected by a bearer token.

## Database and API configuration

1. Keep the GitHub repository private unless you intend to publish the source.
   Never commit `.env`, `.streamlit/secrets.toml`, `.browser_profiles`, or
   `resumes/*.pdf`.
2. Create a separate, empty Neon project on its Free plan. Do not reuse a
   database containing personal application history. Use the pooled connection
   string and require TLS with `sslmode=require`.
3. Generate an API token locally:

   ```bash
   openssl rand -hex 32
   ```

   Keep it private. Add it directly to the provider settings; do not paste it
   into chat or source code.
4. Import the GitHub repository into Vercel and deploy the `main` branch.
   `pyproject.toml` points the Python runtime to `api.main:app`; `vercel.json`
   installs only `requirements-api.txt` for the function.
5. In Vercel **Project Settings → Environment Variables**, set these for
   Production and Preview:

   ```text
   APP_ENV=production
   DATABASE_URL=<Neon pooled connection string>
   API_ACCESS_TOKEN=<generated token>
   JOB_PROCESSING_ENABLED=false
   PUBLIC_SOURCES_ENABLED=false
   PUBLIC_READ_ONLY=true
   HIDE_JOB_TABLE_COLUMNS=true
   ```

   Keep the default Hobby function region. Do not enable paid add-ons or
   upgrades. The Hobby plan has usage limits; requests pause when free limits
   are reached. If Vercel requests payment-card verification, stop and do not
   add a card.
6. Deploy and copy the HTTPS project URL. The public page is available at `/`;
   `/health` is public for platform health checks; all `/api/*` routes require
   `Authorization: Bearer <API_ACCESS_TOKEN>`.

## Limits

- The hosted profile does not run Ollama, job matching, cover-letter
  generation, or the in-process scheduler. Applications are submitted manually.
- The public dashboard is read-only. Listings can be added through an
  authorized API client or by enabling the optional GitHub Actions workflow.
- Vercel functions are serverless; database initialization happens on cold
  starts. Neon Free may also scale to zero.
- Vercel deploys from GitHub when the configured branch updates. The GitHub
  Actions workflow runs tests; it does not store or transmit provider secrets.

## Hourly public-feed collection

Vercel Hobby Cron only supports one run per day, so this project uses GitHub
Actions for hourly collection. GitHub scheduled runs can be delayed during busy
periods; they are not an exact real-time guarantee. The collector reads the
configured public feeds and career boards, filters for Hong Kong listings, and
writes directly to Neon. Matching and cover-letter generation remain disabled.

1. In GitHub, open **Settings → Secrets and variables → Actions** and add a
   repository secret named `NEON_DATABASE_URL`. Use the same TLS-enabled Neon
   PostgreSQL connection string as Vercel. Never paste it into chat or commit
   it.
2. Merge the workflow to the repository's default branch. It runs at minute 17
   of each UTC hour and can also be started manually from the **Actions** tab.
3. Check the workflow run logs for per-source collection results. New listings
   appear on the Vercel page because it reads the same Neon database.

Runs use the GitHub Actions minutes available to your account, require the
secret to be present, and may be delayed by GitHub's scheduler.

## One-time copy of local job listings

To copy local listings into Neon while keeping the local database separate:

1. Add the Neon PostgreSQL connection string to `NEON_DATABASE_URL` in the
   local, git-ignored `.env` file. Keep `DATABASE_URL` pointed at local
   PostgreSQL. Do not paste the Neon connection string into chat or commit it.
2. Preview the local record count with
   `.venv/bin/python -m scripts.copy_jobs_to_neon`.
3. Run
   `.venv/bin/python -m scripts.copy_jobs_to_neon --execute`
   to copy the listings. Re-running is safe; existing listings are skipped.

The copy includes listing fields only. It excludes resume drafts, cover letters,
application and approval records, match scores, and processing errors; copied
jobs have their status reset to `queued`. This is a one-time copy, not ongoing
synchronization.
