# Render API, Streamlit dashboard, and Neon database

This deployment stores data in Neon PostgreSQL and hosts the API on Render.
It does not run Ollama: job processing and public feeds are disabled.
Applications are submitted manually. Ollama on your computer is not reachable by Render.
The Streamlit dashboard can be private or public. Public mode must use
`PUBLIC_READ_ONLY=true`; it shows job listing summaries only and hides
application tracking, cover letters, and all controls that modify data.

The Render free web service sleeps after inactivity and has an ephemeral
filesystem. Neon is the persistent database. Expect cold starts, and do not
rely on the cloud API for scheduled job collection or matching.
Render may require payment-card verification before creating a service. For a
no-card setup, use the Vercel profile in [../vercel/README.md](../vercel/README.md)
instead.

## Before deploying

- Keep the GitHub repository private unless you intend to publish the source.
- Keep the repository private and do not commit `.env`, `.streamlit/secrets.toml`,
  `.browser_profiles`, or `resumes/*.pdf`. The resume is personal data and is
  not required for this dashboard-only cloud profile.
- Before making the dashboard public, use a fresh, empty Neon database and
  verify that it contains no private job descriptions or other sensitive data.
  Public visitors can see every job listing summary stored in that database.
- Create a Neon project and database. Copy its **pooled** connection string and
  require TLS (`sslmode=require`).
- Create a random API token locally:

  ```bash
  openssl rand -hex 32
  ```

  Use the same token in Render and Streamlit Community Cloud. Never put it in
  source code or commit it to GitHub.

## Deploy the Render API

1. In Render, create a Blueprint from the private GitHub repository and select
   the root `render.yaml`. The service is configured as a free Docker web
   service with automatic deploys turned off.
2. Set the Blueprint's `DATABASE_URL` to Neon's pooled connection string and
   `API_ACCESS_TOKEN` to the generated token. `APP_ENV=production` makes the
   API refuse to start if the token is missing.
3. Wait for the first successful deploy and copy the service URL, for example
   `https://ai-job-agent-api.onrender.com`.
4. In the Render service's settings, create a deploy hook. Add its URL as the
   GitHub Actions repository secret `RENDER_DEPLOY_HOOK_URL`.

The API requires `Authorization: Bearer <token>` on every `/api/*` endpoint.
Only `/health` is public for Render's health check. Keep the Render service
URL on HTTPS.

## Deploy the Streamlit dashboard

1. Connect the GitHub repository to Streamlit Community Cloud and deploy
   `dashboard/app.py` from the `main` branch.
2. For a public app, set `PUBLIC_READ_ONLY = true` in the app's secrets before
   sharing the URL. For a private app, restrict viewers to the intended
   allow-list; set `PUBLIC_READ_ONLY = false` only when the full dashboard is
   intended for those viewers.
3. In the app's **Settings → Secrets**, add the values from
   `.streamlit/secrets.toml.example`, replacing the API URL and token.

The dashboard sends API requests server-side, so the token stays in Streamlit
secrets. Public mode does not request approval or application endpoints, and
does not render job descriptions, cover letters, or application data.

## CI/CD

The GitHub Actions workflow runs the test suite for pull requests and pushes
to `main`. After tests pass on a push to `main`, it deploys the Render API
through `RENDER_DEPLOY_HOOK_URL`. Streamlit Community Cloud redeploys when its
configured branch changes.

Protect `main` in GitHub and require the workflow's `test` job to pass before
merging. This ensures Community Cloud only receives reviewed, passing commits;
the Render deploy job also waits for tests.

## Cloud-profile limitations

- Jobs can be listed and manually ingested in private mode, but remain queued because matching
  and cover-letter generation are disabled. They will not appear in the
  approval queue or create applications automatically.
- In public read-only mode, only listing summaries are shown; ingestion,
  approvals, cover-letter editing, and application tracking are unavailable.
- Public job feeds are disabled; all applications are submitted manually.
- For matching and cover-letter generation, run the existing local API and
  Ollama workflow on your computer. The hosted Render API cannot call
  `localhost` on your computer.
- Never make the API publicly usable without its bearer token. A private
  Streamlit app does not by itself protect the Render API.
