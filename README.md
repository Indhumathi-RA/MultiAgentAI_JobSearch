# Multi AI Job Agent

The project collects Hong Kong jobs, stores them in PostgreSQL, matches them against a resume, generates tailored cover letters, queues matches for human approval, and tracks application progress in a local FastAPI service and Streamlit dashboard.

## Setup

1. Activate the virtual environment and install dependencies:

   ```bash
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Use `.env.example` as a reference for required settings. If `.env` already exists, add missing values without replacing your existing database credentials. Set the path to your resume.
3. To enable Telegram notifications, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`. Do not commit `.env` or share bot tokens.
4. Ensure Ollama is running and the configured model (default `llama3.1:8b`) is available:

   ```bash
   ollama list
   ```

5. Install Chromium for the local AIA Workday application flow:

   ```bash
   python -m playwright install chromium
   ```

6. Initialize the PostgreSQL schema and start the API:

   ```bash
   python init_db.py
   python main.py
   ```

   The API binds to localhost on port 8000. Open `http://127.0.0.1:8000/docs` for the interactive REST API.
7. In another terminal, start the dashboard:

   ```bash
   source .venv/bin/activate
   streamlit run dashboard/app.py
   ```

## Azure VM deployment

A private-by-default Azure VM deployment is provided in [deploy/azure](deploy/azure/README.md).
It runs the API, dashboard, PostgreSQL, and Ollama with Docker Compose. The
dashboard is available through an SSH tunnel; do not expose the API or dashboard
ports publicly.

## Free Vercel deployment

Deployment instructions for a public read-only Vercel dashboard and Neon
PostgreSQL are in
[deploy/vercel/README.md](deploy/vercel/README.md). This profile uses free
service tiers and does not host Ollama; matching, cover-letter generation,
the Vercel-hosted feed scheduler, and AIA Workday submission remain disabled.
Optional hourly public-feed collection through GitHub Actions is documented in
[deploy/vercel/README.md](deploy/vercel/README.md). The previous Render setup is
documented in [deploy/render/README.md](deploy/render/README.md).

## Public job feeds

Public collection is enabled by default with `PUBLIC_SOURCES_ENABLED=true`. When the API starts, the scheduler fetches:

- Arbeitnow and Remote OK start shortly after API startup, then run every 30 minutes by default (or the higher configured `POLL_INTERVAL_MINUTES`).
- Jobicy runs no more frequently than once per hour (or the higher configured `POLL_INTERVAL_MINUTES`), including after API restarts, as required by its public API guidance.
- Configured RSS/Atom feeds and public Greenhouse/Lever career boards run shortly after startup and at the hourly interval.
- AIA and HKEX are monitored through their public Workday career APIs; Bank of China (Hong Kong) uses its official PageUp board; Hong Kong Jockey Club listings are collected from its public IT, Charities, and Racing boards; Hong Kong Government vacancies are read from the Civil Service Bureau public vacancies table. HSBC, Hang Seng Bank, PCCW, MTR Corporation, and Cathay Pacific career pages are checked for public `JobPosting` JSON-LD.

`JOB_REGION` defaults to `Hong Kong`. Public listings without an explicit location in that region are skipped. `MATCH_THRESHOLD` defaults to `0.4` for the embedding cosine scores; increase it for stricter matching or lower it to review more candidates. Existing scored Hong Kong jobs are reconsidered when the threshold is lowered. For a different target, set `JOB_REGION` and `MATCH_THRESHOLD` in `.env`.

The career-page monitor does not execute page JavaScript or bypass access controls. Some career sites render listings only through browser-side JavaScript, and their JSON-LD check may therefore return no jobs; the collector logs this and needs an official feed/API or a site-specific public adapter to collect those listings.

Additional feed and job-site sources can be configured in `.env` as JSON arrays:

```dotenv
RSS_FEEDS=[{"name":"example-careers","url":"https://example.com/jobs/feed.xml","company":"Example Co"}]
JOB_SITE_BOARDS=[{"provider":"greenhouse","board":"exampleco","company":"Example Co"},{"provider":"lever","site":"exampleco","company":"Example Co"}]
```

`RSS_FEEDS` accepts RSS 2.0 and Atom URLs. Each entry requires a `name` and an HTTP(S) `url`; `company` is optional and is used when the feed does not include a company name. `JOB_SITE_BOARDS` supports public Greenhouse `board` identifiers and Lever `site` identifiers; each entry also requires `company`. Listings keep their original posting URL and enter the same PostgreSQL, matching, and approval flow. Feed errors are logged and retried on the next scheduled run. Set `PUBLIC_SOURCES_ENABLED=false` to disable all scheduled public-source collection.

Feed references: [Arbeitnow](https://www.arbeitnow.com/api/job-board-api), [Remote OK](https://remoteok.com/api), and [Jobicy API guide](https://jobicy.com/jobs-rss-feed).

The collector does not scrape Indeed or JobsDB; use an authorized provider feed/API or RSS URL for those services where available. It also supports public Greenhouse and Lever career-board APIs without scraping company pages. Collected jobs pass through the same matching, cover-letter generation, approval, and tracking flow.

## Job intake and approvals

Submit job listings with `POST /api/jobs` (or use the dashboard form):

```json
{
  "source": "authorized-feed",
  "external_id": "listing-123",
  "company": "Example Co",
  "role": "Data Engineer",
  "location": "Hong Kong",
  "description": "Python, SQL, and data pipeline experience",
  "url": "https://example.com/jobs/listing-123"
}
```

New jobs are matched in a background task and retried by the scheduler if processing fails. Jobs above `MATCH_THRESHOLD` receive a tailored, formal cover letter from the local Ollama model and enter the human approval queue. A self-review checks matched skills, job responsibilities, factual support, and ATS keyword coverage; drafts scoring below 90% are regenerated up to five total attempts. Review the generated letter and job details before approving. For AIA Workday jobs, approval creates a final-review record; a separate dashboard confirmation is required before browser submission. Other sources remain manual.

Generated cover letters can be edited and saved from the dashboard before approval or final submission. The API also supports `PATCH /api/jobs/{job_id}/cover-letter` with `{"cover_letter": "Revised letter text"}`. Blank letters and edits after submission are rejected.

Before submitting to AIA Workday, create a local signed-in browser profile:

```bash
python -m agents.aia_workday_application --login
```

Sign in to your AIA Workday account in the opened browser, then close it. The profile is stored locally in `.browser_profiles/` and is excluded from version control; passwords are not stored by the application. After reviewing the job description, resume, and cover letter in the dashboard, select the explicit confirmation to submit. Automation is limited to the AIA Workday portal. It stops for missing required answers, unsupported steps, sign-in, or human verification, and never guesses or bypasses those requirements. If Workday does not display a submission confirmation, the application is marked for manual verification and will not be retried automatically. If the API is interrupted during submission, mark the stuck submission outcome as unknown and verify it directly in Workday before changing its tracking status.

For other job sources, submit the application yourself and update its status and notes in the dashboard. The tracking stages include `awaiting_final_review`, `approved_for_manual_submission`, `applied`, `interview`, `offer`, `rejected`, and `withdrawn`. The REST API exposes status updates through `PATCH /api/applications/{application_id}` with a `status` and optional `notes`; moving a record to `applied` records its application date.

The app also accepts jobs through its REST API. Use a provider-authorized integration for any additional source. The API is intended for local use and binds to `127.0.0.1`.
