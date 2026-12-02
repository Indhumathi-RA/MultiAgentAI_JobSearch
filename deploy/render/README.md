# Render API, Streamlit dashboard, and Neon database

This deployment keeps the Streamlit dashboard private and stores application
data in Neon PostgreSQL. Render hosts the API in a Docker container. It does
not run Ollama: the cloud API has job processing, public feeds, and AIA Workday
submission disabled. Ollama on your computer is not reachable by the Render
service.

The Render free web service sleeps after inactivity and has an ephemeral
filesystem. Neon is the persistent database. Expect cold starts, and do not
rely on the cloud API for scheduled job collection or matching.

## Before deploying

- Create a private GitHub repository for this project. The current workspace
  does not contain a Git repository; initialize it and push the source before
  connecting either platform.
- Keep the repository private and do not commit `.env`, `.streamlit/secrets.toml`,
  `.browser_profiles`, or `resumes/*.pdf`. The resume is personal data and is
  not required for this dashboard-only cloud profile.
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

1. Connect the private GitHub repository to Streamlit Community Cloud and
   deploy `dashboard/app.py` from the protected `main` branch.
2. Set the app to private and add only intended viewers.
3. In the app's **Settings → Secrets**, add the values from
   `.streamlit/secrets.toml.example`, replacing the API URL and token.

The dashboard sends API requests server-side, so the token stays in Streamlit
secrets. Streamlit Community Cloud supports one private app per account.

## CI/CD

The GitHub Actions workflow runs the test suite for pull requests and pushes
to `main`. After tests pass on a push to `main`, it deploys the Render API
through `RENDER_DEPLOY_HOOK_URL`. Streamlit Community Cloud redeploys when its
configured branch changes.

Protect `main` in GitHub and require the workflow's `test` job to pass before
merging. This ensures Community Cloud only receives reviewed, passing commits;
the Render deploy job also waits for tests.

## Cloud-profile limitations

- Jobs can be listed and manually ingested, but remain queued because matching
  and cover-letter generation are disabled. They will not appear in the
  approval queue or create applications automatically.
- Public job feeds and AIA Workday browser submission are disabled.
- For matching and cover-letter generation, run the existing local API and
  Ollama workflow on your computer. The hosted Render API cannot call
  `localhost` on your computer.
- Never make the API publicly usable without its bearer token. A private
  Streamlit app does not by itself protect the Render API.
