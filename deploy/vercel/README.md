# Vercel public dashboard and Neon database

This profile uses Vercel Hobby for the FastAPI API and public, read-only job
listings, plus Neon Free for PostgreSQL. It does not host Ollama. Job matching,
cover-letter generation, scheduled feeds, and AIA Workday submission stay
disabled in the hosted API.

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
   AIA_SUBMISSION_ENABLED=false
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
  generation, scheduled collection, or application submission.
- The public dashboard is read-only and may be empty until listings are added
  through an authorized API client.
- Vercel functions are serverless; database initialization happens on cold
  starts. Neon Free may also scale to zero.
- Vercel deploys from GitHub when the configured branch updates. The GitHub
  Actions workflow runs tests; it does not store or transmit provider secrets.
