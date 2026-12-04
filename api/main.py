from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from html import escape
import logging
from typing import Iterable, Mapping
from urllib.parse import urlsplit

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from config import JOB_PROCESSING_ENABLED, POLL_INTERVAL_MINUTES, PUBLIC_SOURCES_ENABLED
from api.routes import router
from database.connection import SessionLocal
from database.models import Job
from init_db import initialize_database
from jobs.public_sources import (
    collect_configured_public_jobs,
    collect_frequent_public_jobs,
    collect_hourly_public_jobs,
)
from jobs.worker import process_pending_jobs

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if POLL_INTERVAL_MINUTES < 1:
        raise ValueError("POLL_INTERVAL_MINUTES must be at least 1.")

    initialize_database()
    scheduler = BackgroundScheduler(timezone="UTC")
    if JOB_PROCESSING_ENABLED:
        scheduler.add_job(
            process_pending_jobs,
            trigger="interval",
            minutes=POLL_INTERVAL_MINUTES,
            id="process_pending_jobs",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=5),
        )
    else:
        logger.info("Job matching and cover-letter generation are disabled.")
    if PUBLIC_SOURCES_ENABLED:
        first_collection = datetime.now(timezone.utc) + timedelta(seconds=5)
        frequent_source_interval = max(POLL_INTERVAL_MINUTES, 30)
        hourly_source_interval = max(POLL_INTERVAL_MINUTES, 60)
        scheduler.add_job(
            collect_frequent_public_jobs,
            trigger="interval",
            minutes=frequent_source_interval,
            id="collect_frequent_public_jobs",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=first_collection,
        )
        scheduler.add_job(
            collect_hourly_public_jobs,
            trigger="interval",
            minutes=hourly_source_interval,
            id="collect_hourly_public_jobs",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=first_collection + timedelta(minutes=hourly_source_interval),
        )
        scheduler.add_job(
            collect_configured_public_jobs,
            trigger="interval",
            minutes=hourly_source_interval,
            id="collect_configured_public_jobs",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=first_collection,
        )
        logger.info(
            "Enabled public job feeds; polling Arbeitnow and Remote OK every %s minutes "
            "and Jobicy, configured RSS feeds, and career boards every %s minutes.",
            frequent_source_interval,
            hourly_source_interval,
        )
    app.state.scheduler = scheduler
    if JOB_PROCESSING_ENABLED or PUBLIC_SOURCES_ENABLED:
        scheduler.start()
        logger.info("Started job scheduler; polling every %s minutes.", POLL_INTERVAL_MINUTES)
    else:
        logger.info("Background scheduler is disabled.")
    try:
        yield
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(
    title="AI Job Agent API",
    description="Hong Kong job matching, cover-letter review, approvals, and application tracking.",
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)
app.include_router(router)


def _render_public_jobs_html(jobs: Iterable[Mapping[str, object]]) -> str:
    rows = []
    for job in jobs:
        score = job["match_score"]
        score_text = f"{float(score):.0%}" if score is not None else "Pending"
        url = str(job["url"])
        try:
            parsed_url = urlsplit(url)
        except ValueError:
            listing_link = "Link unavailable"
        else:
            if (
                parsed_url.scheme in {"http", "https"}
                and parsed_url.netloc
                and parsed_url.username is None
                and parsed_url.password is None
            ):
                listing_link = (
                    f'<a href="{escape(url, quote=True)}" target="_blank" '
                    'rel="noopener noreferrer">Open listing</a>'
                )
            else:
                listing_link = "Link unavailable"

        rows.append(
            "<tr>"
            f"<td>{escape(str(job['company']))}</td>"
            f"<td>{escape(str(job['role']))}</td>"
            f"<td>{escape(str(job['location'] or 'Not specified'))}</td>"
            f"<td>{escape(str(job['source']))}</td>"
            f"<td>{escape(score_text)}</td>"
            f"<td>{escape(str(job['status']))}</td>"
            f"<td>{listing_link}</td>"
            "</tr>"
        )

    if not rows:
        table_content = '<p class="empty">No job listings yet.</p>'
    else:
        table_content = (
            "<table><thead><tr>"
            "<th>Company</th><th>Role</th><th>Location</th><th>Source</th>"
            "<th>Match</th><th>Status</th><th>Posting</th>"
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table>"
        )

    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>AI Job Agent</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:1100px;"
        "padding:0 1rem;color:#172033}h1{font-size:1.6rem}"
        "table{border-collapse:collapse;width:100%;font-size:.95rem}"
        "th,td{border-bottom:1px solid #d8dee9;padding:.7rem;text-align:left}"
        "th{background:#f4f6f8}a{color:#1457a6}.empty{padding:1rem 0}"
        "</style>"
        '<script defer src="/_vercel/insights/script.js"></script>'
        "</head><body><h1>AI Job Agent — Job Listings</h1>"
        "<p>Public, read-only job listing summaries.</p>"
        f"{table_content}</body></html>"
    )


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def public_job_listings() -> HTMLResponse:
    statement = select(
        Job.company,
        Job.role,
        Job.location,
        Job.source,
        Job.match_score,
        Job.status,
        Job.url,
    ).order_by(Job.created_at.desc())
    with SessionLocal() as session:
        jobs = session.execute(statement).mappings().all()
    return HTMLResponse(_render_public_jobs_html(jobs))


@app.get("/docs", include_in_schema=False)
def custom_swagger_ui_html() -> HTMLResponse:
    swagger_html = get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - Swagger UI",
    )
    # Inject Vercel Analytics script before closing head tag
    swagger_html_with_analytics = swagger_html.body.decode().replace(
        "</head>",
        '<script defer src="/_vercel/insights/script.js"></script></head>',
    )
    return HTMLResponse(content=swagger_html_with_analytics)


@app.get("/redoc", include_in_schema=False)
def custom_redoc_html() -> HTMLResponse:
    redoc_html = get_redoc_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - ReDoc",
    )
    # Inject Vercel Analytics script before closing head tag
    redoc_html_with_analytics = redoc_html.body.decode().replace(
        "</head>",
        '<script defer src="/_vercel/insights/script.js"></script></head>',
    )
    return HTMLResponse(content=redoc_html_with_analytics)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
