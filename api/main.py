from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI

from config import JOB_PROCESSING_ENABLED, POLL_INTERVAL_MINUTES, PUBLIC_SOURCES_ENABLED
from api.routes import router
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
)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
