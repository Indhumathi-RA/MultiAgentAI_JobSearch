import logging
from functools import lru_cache

from sqlalchemy import select

from agents.coverletter_agent import CoverLetterAgent
from agents.parser_agent import ResumeParser
from agents.search_agent import SearchAgent
from config import MATCH_THRESHOLD, RESUME_PATH
from database.connection import SessionLocal
from database.models import Approval, Job
from jobs.locations import region_filter
from jobs.notifications import (
    NotificationConfigurationError,
    TelegramNotificationError,
    send_telegram_notification,
)

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


@lru_cache(maxsize=1)
def get_matcher():
    from agents.matching_agent import MatchingAgent

    return MatchingAgent()


def _read_profile() -> str:
    if not RESUME_PATH.is_file():
        raise FileNotFoundError(f"Resume file not found: {RESUME_PATH}")
    profile_text = ResumeParser().parse(str(RESUME_PATH))
    if not profile_text.strip():
        raise ValueError(f"No text could be extracted from {RESUME_PATH}")
    return profile_text


def _claim_queued_jobs(limit: int) -> list[tuple[int, str, str, str, str]]:
    with SessionLocal.begin() as session:
        jobs = session.scalars(
            select(Job)
            .where(Job.status == "queued", region_filter(Job.location))
            .order_by(Job.created_at, Job.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        claimed = []
        for job in jobs:
            job.status = "processing"
            job.attempt_count += 1
            claimed.append((job.id, job.company, job.role, job.description, job.url))
    return claimed


def _claim_prequalified_jobs(
    limit: int,
) -> list[tuple[int, str, str, str, str, float]]:
    with SessionLocal.begin() as session:
        jobs = session.scalars(
            select(Job)
            .where(
                Job.status == "below_threshold",
                Job.match_score >= MATCH_THRESHOLD,
                region_filter(Job.location),
                ~Job.approval.has(),
            )
            .order_by(Job.created_at, Job.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        claimed = []
        for job in jobs:
            if job.match_score is None:
                continue
            job.status = "processing"
            job.attempt_count += 1
            claimed.append(
                (job.id, job.company, job.role, job.description, job.url, float(job.match_score))
            )
    return claimed


def _record_failure(job_id: int, error: Exception) -> None:
    with SessionLocal.begin() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        job.status = "queued" if job.attempt_count < MAX_ATTEMPTS else "failed"
        job.last_error = str(error)[:2000]


def _save_match(
    job_id: int,
    score: float,
    cover_letter: str | None,
) -> tuple[bool, str, str, str]:
    with SessionLocal.begin() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise RuntimeError(f"Claimed job {job_id} no longer exists.")

        job.match_score = score
        job.last_error = None
        if score < MATCH_THRESHOLD:
            job.status = "below_threshold"
            return False, job.company, job.role, job.url

        job.status = "pending_approval"
        job.cover_letter = cover_letter
        session.add(Approval(job_id=job.id, status="pending"))
        return True, job.company, job.role, job.url


def process_pending_jobs(limit: int = 100) -> int:
    profile_text = _read_profile()
    prequalified_jobs = _claim_prequalified_jobs(limit)
    queued_jobs = _claim_queued_jobs(max(0, limit - len(prequalified_jobs)))
    claimed_jobs = [
        (*job[:5], job[5]) for job in prequalified_jobs
    ] + [
        (*job, None) for job in queued_jobs
    ]
    if not claimed_jobs:
        return 0

    matcher = get_matcher() if queued_jobs else None
    match_scores = None
    if queued_jobs:
        try:
            match_scores = matcher.match_many(
                profile_text,
                [description for _, _, _, description, _ in queued_jobs],
            )
        except (OSError, RuntimeError, ValueError):
            logger.exception("Could not batch-match queued jobs; retrying them individually.")
    search_agent = SearchAgent() if queued_jobs and match_scores is None else None

    queued_index = 0
    for job_id, company, role, description, url, previous_score in claimed_jobs:
        try:
            if previous_score is not None:
                score = previous_score
            elif match_scores is None:
                if matcher is None or search_agent is None:
                    raise RuntimeError("The job matcher is unavailable.")
                matched_job = search_agent.match_job(
                    profile_text,
                    {"description": description},
                    matcher,
                )
                score = matched_job["score"]
            else:
                score = match_scores[queued_index]
            if previous_score is None:
                queued_index += 1
            cover_letter = None
            if score >= MATCH_THRESHOLD:
                cover_letter = CoverLetterAgent().create(
                    profile_text,
                    company,
                    role,
                    description,
                )
            notify, company, role, url = _save_match(
                job_id,
                score,
                cover_letter,
            )
        except (OSError, RuntimeError, ValueError) as error:
            _record_failure(job_id, error)
            logger.exception("Could not process job id=%s", job_id)
            continue

        if notify:
            message = (
                f"Job needs your review\n"
                f"{company} — {role}\n"
                f"Match score: {score:.1%}\n"
                f"{url}\n"
                f"A tailored cover letter is ready in the AI Job Agent dashboard."
            )
            try:
                send_telegram_notification(message)
            except (NotificationConfigurationError, TelegramNotificationError) as error:
                logger.warning("Job id=%s queued for approval; %s", job_id, error)

    return len(claimed_jobs)
