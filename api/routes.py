from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from agents.tracker_agent import TrackerAgent
from agents.aia_workday_application import (
    AiaWorkdayApplicationAgent,
    ManualActionRequired,
    SubmissionOutcomeUnknown,
)
from api.dependencies import get_session
from api.schemas import (
    ApplicationRead,
    ApplicationUpdate,
    ApprovalRead,
    CoverLetterUpdate,
    JobCreate,
    JobRead,
)
from config import AIA_SUBMISSION_ENABLED, JOB_PROCESSING_ENABLED, JOB_REGION, MATCH_THRESHOLD
from database.models import Application, Approval, Job
from jobs.locations import extract_location, location_matches_region, region_filter
from jobs.worker import process_pending_jobs
from api.security import require_api_token

router = APIRouter(prefix="/api", dependencies=[Depends(require_api_token)])


@router.post("/jobs", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def ingest_job(
    payload: JobCreate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> Job:
    source = payload.source.strip().lower()
    external_id = payload.external_id.strip() if payload.external_id else None
    location = payload.location or extract_location(payload.description)
    if not location_matches_region(location):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Only jobs located in {JOB_REGION} are accepted.",
        )
    identity_field = Job.external_id if external_id else Job.url
    identity_value = external_id or str(payload.url)
    existing = session.scalar(
        select(Job).where(
            Job.source == source,
            identity_field == identity_value,
        )
    )
    if existing is not None:
        return existing

    job = Job(
        source=source,
        external_id=external_id,
        company=payload.company.strip(),
        role=payload.role.strip(),
        location=location,
        description=payload.description.strip(),
        url=str(payload.url),
    )
    session.add(job)
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This job has already been ingested.",
        ) from error
    session.refresh(job)
    if JOB_PROCESSING_ENABLED:
        background_tasks.add_task(process_pending_jobs)
    return job


@router.get("/jobs", response_model=list[JobRead])
def list_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=500),
    matched_only: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> list[Job]:
    statement = select(Job).order_by(Job.created_at.desc(), Job.id.desc()).limit(limit)
    if status_filter:
        statement = statement.where(Job.status == status_filter)
    if matched_only:
        statement = statement.where(
            Job.match_score >= MATCH_THRESHOLD,
            region_filter(Job.location),
        )
    return list(session.scalars(statement).all())


@router.patch("/jobs/{job_id}/cover-letter", response_model=JobRead)
def update_cover_letter(
    job_id: int,
    payload: CoverLetterUpdate,
    session: Session = Depends(get_session),
) -> Job:
    job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    if job.status not in {"pending_approval", "approved"} or job.cover_letter is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This cover letter is not editable in the job's current state.",
        )

    application = session.scalar(
        select(Application).where(Application.job_id == job_id).with_for_update()
    )
    if application is not None and application.status not in {
        "awaiting_final_review",
        "approved_for_manual_submission",
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This cover letter can no longer be edited.",
        )

    job.cover_letter = payload.cover_letter
    job.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.commit()
    session.refresh(job)
    return job


@router.get("/approvals", response_model=list[ApprovalRead])
def list_approvals(
    status_filter: str | None = Query(default="pending", alias="status"),
    session: Session = Depends(get_session),
) -> list[Approval]:
    statement = (
        select(Approval)
        .options(joinedload(Approval.job))
        .order_by(Approval.created_at.desc())
        .where(
            Approval.job.has(
                Job.match_score >= MATCH_THRESHOLD,
            ),
            Approval.job.has(region_filter(Job.location)),
        )
    )
    if status_filter:
        statement = statement.where(Approval.status == status_filter)
    return list(session.scalars(statement).all())


def _decide_approval(job_id: int, decision: str, session: Session) -> Approval:
    approval = session.scalar(
        select(Approval)
        .where(Approval.job_id == job_id)
        .with_for_update()
    )
    if approval is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found.")
    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Approval is already {approval.status}.",
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    approval.status = decision
    approval.reviewed_at = now
    approval.job.status = decision

    if decision == "approved":
        TrackerAgent().create_from_approval(approval, session)

    session.commit()
    session.refresh(approval)
    return approval


@router.post("/approvals/{job_id}/approve", response_model=ApprovalRead)
def approve_job(
    job_id: int,
    session: Session = Depends(get_session),
) -> Approval:
    return _decide_approval(job_id, "approved", session)


@router.post("/approvals/{job_id}/reject", response_model=ApprovalRead)
def reject_job(
    job_id: int,
    session: Session = Depends(get_session),
) -> Approval:
    return _decide_approval(job_id, "rejected", session)


@router.get("/applications", response_model=list[ApplicationRead])
def list_applications(
    session: Session = Depends(get_session),
) -> list[Application]:
    statement = (
        select(Application)
        .options(joinedload(Application.job))
        .order_by(Application.id.desc())
        .limit(500)
    )
    return list(session.scalars(statement).all())


@router.patch(
    "/applications/{application_id}",
    response_model=ApplicationRead,
)
def update_application(
    application_id: int,
    payload: ApplicationUpdate,
    session: Session = Depends(get_session),
) -> Application:
    application = session.scalar(
        select(Application)
        .options(joinedload(Application.job))
        .where(Application.id == application_id)
        .with_for_update()
    )
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found.",
        )
    if (
        application.job is not None
        and application.job.source == "workday:aia-external"
        and application.status in {"awaiting_final_review", "submitting"}
        and payload.status == "applied"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Use the explicit AIA Workday submission confirmation before marking applied.",
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    application.status = payload.status
    application.notes = payload.notes
    application.updated_at = now
    if payload.status == "applied" and application.applied_at is None:
        application.applied_at = now

    session.commit()
    session.refresh(application)
    return application


@router.post(
    "/applications/{application_id}/submit",
    response_model=ApplicationRead,
)
def submit_application(
    application_id: int,
    session: Session = Depends(get_session),
) -> Application:
    if not AIA_SUBMISSION_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AIA Workday submission is disabled in this deployment.",
        )

    application = session.scalar(
        select(Application)
        .options(joinedload(Application.job))
        .where(Application.id == application_id)
        .with_for_update()
    )
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found.",
        )
    if application.status != "awaiting_final_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Application is {application.status}, not awaiting final review.",
        )
    if (
        application.job is None
        or application.job.source != "workday:aia-external"
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Automated submission is currently supported only for AIA Workday jobs.",
        )

    application.status = "submitting"
    application.submission_message = None
    application.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.commit()

    try:
        AiaWorkdayApplicationAgent().submit(
            job_url=application.job.url,
            cover_letter=application.job.cover_letter or "",
        )
    except ManualActionRequired as error:
        application.status = "awaiting_final_review"
        application.submission_message = str(error)
        application.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    except SubmissionOutcomeUnknown as error:
        application.status = "submission_status_unknown"
        application.submission_message = str(error)
        application.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"{error} Verify the application on AIA Workday before retrying; "
                "the system will not resubmit automatically."
            ),
        ) from error
    except RuntimeError as error:
        application.status = "awaiting_final_review"
        application.submission_message = str(error)
        application.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(error),
        ) from error

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    application.status = "applied"
    application.applied_at = now
    application.updated_at = now
    application.submission_message = "AIA Workday confirmed the application submission."
    session.commit()
    session.refresh(application)
    return application
