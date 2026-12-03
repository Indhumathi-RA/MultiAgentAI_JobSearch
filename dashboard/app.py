import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pandas as pd

import streamlit as st

PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import (
    AIA_SUBMISSION_ENABLED as DEFAULT_AIA_SUBMISSION_ENABLED,
    API_BASE_URL as DEFAULT_API_BASE_URL,
    JOB_PROCESSING_ENABLED as DEFAULT_JOB_PROCESSING_ENABLED,
    JOB_REGION,
    PUBLIC_SOURCES_ENABLED as DEFAULT_PUBLIC_SOURCES_ENABLED,
    RESUME_PATH,
)
from api.schemas import APPLICATION_STATUSES


def _setting(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is not None:
        return value
    try:
        return str(st.secrets.get(name, default))
    except FileNotFoundError:
        return default


def _boolean_setting(name: str, default: bool) -> bool:
    value = _setting(name, str(default)).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be set to a boolean value.")


API_BASE_URL = _setting("API_BASE_URL", DEFAULT_API_BASE_URL).rstrip("/")
API_ACCESS_TOKEN = _setting("API_ACCESS_TOKEN", "")
JOB_PROCESSING_ENABLED = _boolean_setting(
    "JOB_PROCESSING_ENABLED",
    DEFAULT_JOB_PROCESSING_ENABLED,
)
PUBLIC_SOURCES_ENABLED = _boolean_setting(
    "PUBLIC_SOURCES_ENABLED",
    DEFAULT_PUBLIC_SOURCES_ENABLED,
)
AIA_SUBMISSION_ENABLED = _boolean_setting(
    "AIA_SUBMISSION_ENABLED",
    DEFAULT_AIA_SUBMISSION_ENABLED,
)
PUBLIC_READ_ONLY = _boolean_setting("PUBLIC_READ_ONLY", False)
_api_url = urlsplit(API_BASE_URL)
_api_is_local = _api_url.scheme == "http" and _api_url.hostname in {
    "127.0.0.1",
    "localhost",
    "::1",
}

if not _api_is_local and _api_url.scheme != "https":
    st.error("A remote API_BASE_URL must use HTTPS.")
    st.stop()
if not _api_is_local and not API_ACCESS_TOKEN:
    st.error("Set API_ACCESS_TOKEN in Streamlit secrets for the remote API.")
    st.stop()


def request_api(
    path: str,
    method: str = "GET",
    payload: dict | None = None,
    timeout: int = 120,
):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(
        f"{API_BASE_URL}{path}",
        data=data,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(
                {"Authorization": f"Bearer {API_ACCESS_TOKEN}"}
                if API_ACCESS_TOKEN
                else {}
            ),
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()
    except HTTPError as error:
        details = error.read(1024).decode("utf-8", "replace")
        raise RuntimeError(f"API returned HTTP {error.code}: {details}") from error
    except URLError as error:
        raise RuntimeError(f"Cannot reach the API at {API_BASE_URL}: {error.reason}") from error
    return json.loads(body) if body else None


def render_cover_letter_editor(
    job_id: int,
    cover_letter: str,
    section: str,
    height: int,
) -> None:
    content_key = hashlib.sha256(cover_letter.encode()).hexdigest()[:12]
    editor_key = f"cover-letter-editor-{section}-{job_id}-{content_key}"
    with st.form(f"cover-letter-form-{section}-{job_id}"):
        edited_cover_letter = st.text_area(
            "Edit cover letter",
            value=cover_letter,
            height=height,
            key=editor_key,
        )
        save_cover_letter = st.form_submit_button("Save cover letter")
    if save_cover_letter:
        if not edited_cover_letter.strip():
            st.error("Cover letter must not be blank.")
        else:
            try:
                request_api(
                    f"/api/jobs/{job_id}/cover-letter",
                    "PATCH",
                    {"cover_letter": edited_cover_letter},
                )
            except RuntimeError as error:
                st.error(str(error))
            else:
                st.success("Cover letter updated.")
                st.rerun()

    st.download_button(
        "Download cover letter",
        data=cover_letter,
        file_name=f"cover-letter-{job_id}.txt",
        mime="text/plain",
        key=f"download-cover-letter-{section}-{job_id}",
    )


st.title("AI Job Agent Dashboard")
if PUBLIC_READ_ONLY:
    st.caption("Public read-only view: only job listing summaries are shown.")
elif JOB_PROCESSING_ENABLED:
    st.caption(
        f"Showing profile matches located in {JOB_REGION}. "
        f"Public feeds are {'enabled' if PUBLIC_SOURCES_ENABLED else 'disabled'}. "
        "Applications require a separate final confirmation."
    )
else:
    st.info(
        "Cloud job matching and cover-letter generation are disabled. "
        "Ollama remains local and is not connected to this deployment."
    )

if not PUBLIC_READ_ONLY:
    with st.expander("Ingest a job from an authorized source"):
        with st.form("job-ingest"):
            source = st.text_input("Source", value="rest")
            external_id = st.text_input("External job ID (optional)")
            company = st.text_input("Company")
            role = st.text_input("Role")
            location = st.text_input("Location", value=JOB_REGION)
            job_url = st.text_input("Job URL")
            description = st.text_area("Job description")
            submitted = st.form_submit_button("Add job")

        if submitted:
            try:
                request_api(
                    "/api/jobs",
                    "POST",
                    {
                        "source": source,
                        "external_id": external_id or None,
                        "company": company,
                        "role": role,
                        "location": location,
                        "url": job_url,
                        "description": description,
                    },
                )
            except RuntimeError as error:
                st.error(str(error))
            else:
                if JOB_PROCESSING_ENABLED:
                    st.success("Job accepted for profile matching.")
                else:
                    st.success(
                        "Job stored. Matching and cover-letter generation are disabled "
                        "in this deployment."
                    )
                st.rerun()

if st.button("Refresh dashboard"):
    st.rerun()

try:
    jobs = request_api(
        f"/api/jobs?matched_only={str(JOB_PROCESSING_ENABLED).lower()}"
    )
    if PUBLIC_READ_ONLY:
        jobs = [
            {
                key: job[key]
                for key in (
                    "company",
                    "role",
                    "location",
                    "source",
                    "match_score",
                    "status",
                    "url",
                )
            }
            for job in jobs
        ]
        approvals = []
        applications = []
    else:
        approvals = request_api("/api/approvals?status=pending")
        applications = request_api("/api/applications")
except RuntimeError as error:
    st.error(str(error))
    st.info("Start the API with `python main.py`, then refresh this page.")
    st.stop()

st.subheader("Matched jobs" if JOB_PROCESSING_ENABLED else "Jobs")
if jobs:
    jobs_df = pd.DataFrame(
        [
            {
                "Company": job["company"],
                "Role": job["role"],
                "Location": job["location"],
                "Source": {
                    "arbeitnow": "Arbeitnow",
                    "jobicy": "Jobicy",
                    "remoteok": "Remote OK",
                }.get(job["source"], job["source"]),
                "Match score": (
                    f'{job["match_score"]:.1%}' if job["match_score"] is not None else "Pending"
                ),
                "Status": job["status"],
                "URL": job["url"],
            }
            for job in jobs
        ]
    )
    st.dataframe(
        jobs_df,
        column_config={
            "URL": st.column_config.LinkColumn(
                "Job posting",
                display_text="Open listing",
            )
        },
        hide_index=True,
        use_container_width=True,
    )
    if not PUBLIC_READ_ONLY:
        for job in jobs:
            cover_letter = job["cover_letter"]
            if not cover_letter:
                continue
            title = f'{job["company"]} — {job["role"]}'
            with st.expander(f"Generated cover letter: {title}"):
                render_cover_letter_editor(job["id"], cover_letter, "matched", 350)
else:
    st.info("No jobs have been ingested yet. Add one above or POST it to `/api/jobs`.")

if PUBLIC_READ_ONLY:
    st.stop()

st.subheader("Approval queue")
if approvals:
    for approval in approvals:
        job = approval["job"]
        score = job["match_score"]
        first_column, approve_column, reject_column = st.columns([6, 1, 1])
        first_column.write(
            f'**{job["company"]} — {job["role"]}** · Match: {score:.1%} · {job["url"]}'
        )
        if job["cover_letter"]:
            with first_column.expander("Review generated cover letter"):
                render_cover_letter_editor(
                    job["id"],
                    job["cover_letter"],
                    "approval",
                    300,
                )
        if approve_column.button("Approve", key=f'approve-{job["id"]}'):
            try:
                request_api(f'/api/approvals/{job["id"]}/approve', "POST", {})
            except RuntimeError as error:
                st.error(str(error))
            else:
                st.success("Approved. A final application review is ready below.")
                st.rerun()
        if reject_column.button("Reject", key=f'reject-{job["id"]}'):
            try:
                request_api(f'/api/approvals/{job["id"]}/reject', "POST", {})
            except RuntimeError as error:
                st.error(str(error))
            else:
                st.success("Job rejected.")
                st.rerun()
else:
    st.info("No jobs are waiting for approval.")

st.subheader("Application tracking")
if applications:
    tracking_rows = [
        {
            "Company": application["company"],
            "Role": application["role"],
            "Match score": (
                f'{application["score"]:.1%}' if application["score"] is not None else "N/A"
            ),
            "Status": application["status"],
            "Applied at": application["applied_at"],
            "Job posting": application["job_url"],
        }
        for application in applications
    ]
    st.dataframe(
        pd.DataFrame(tracking_rows),
        column_config={
            "Job posting": st.column_config.LinkColumn(
                "Job posting",
                display_text="Open listing",
            )
        },
        hide_index=True,
        use_container_width=True,
    )
    for application in applications:
        title = f'{application["company"]} — {application["role"]}'
        with st.expander(f'{title} · {application["status"]}'):
            if application["job_url"]:
                st.link_button("Open job posting", application["job_url"])
            job = application["job"]
            if application["status"] == "awaiting_final_review" and job:
                st.markdown("#### Final review")
                st.write(f'**Company:** {job["company"]}')
                st.write(f'**Role:** {job["role"]}')
                st.write(f'**Location:** {job["location"] or "Not specified"}')
                match_score = (
                    f'{job["match_score"]:.1%}' if job["match_score"] is not None else "N/A"
                )
                st.write(f"**Match score:** {match_score}")
                with st.expander("Review job description"):
                    st.write(job["description"])
                if job["cover_letter"]:
                    render_cover_letter_editor(
                        job["id"],
                        job["cover_letter"],
                        f'final-{application["id"]}',
                        300,
                    )
                else:
                    st.error("No cover letter is available; submission is blocked.")

                if RESUME_PATH.is_file():
                    try:
                        resume_bytes = RESUME_PATH.read_bytes()
                    except OSError as error:
                        st.error(f"Could not read the configured resume: {error}")
                    else:
                        st.download_button(
                            "Download the resume that will be attached",
                            data=resume_bytes,
                            file_name=RESUME_PATH.name,
                            mime="application/pdf",
                            key=f'final-resume-{application["id"]}',
                        )
                else:
                    st.error(f"Configured resume not found: {RESUME_PATH}")

                if job["source"] == "workday:aia-external":
                    if not AIA_SUBMISSION_ENABLED:
                        st.info(
                            "AIA Workday automation is disabled in this deployment. "
                            "Submit the application manually."
                        )
                    else:
                        st.info(
                            "AIA Workday only: after you confirm, the local browser will "
                            "submit the resume and cover letter. Required unanswered fields "
                            "or human verification stop the process."
                        )
                        st.code(
                            "python -m agents.aia_workday_application --login",
                            language="bash",
                        )
                        reviewed = st.checkbox(
                            "I reviewed the job, resume, and cover letter and authorize "
                            "submission to AIA Workday.",
                            key=f'final-review-confirm-{application["id"]}',
                        )
                        if st.button(
                            "Confirm and submit to AIA Workday",
                            disabled=(
                                not reviewed
                                or not job["cover_letter"]
                                or not RESUME_PATH.is_file()
                            ),
                            key=f'final-submit-{application["id"]}',
                        ):
                            try:
                                request_api(
                                    f'/api/applications/{application["id"]}/submit',
                                    "POST",
                                    {},
                                    timeout=240,
                                )
                            except RuntimeError as error:
                                st.error(str(error))
                            else:
                                st.success(
                                    "AIA Workday confirmed the application submission."
                                )
                                st.rerun()
                else:
                    st.info(
                        "Automated submission is not configured for this job source. "
                        "Submit it on the employer site, then update its tracking status."
                    )

            if application["submission_message"]:
                st.warning(application["submission_message"])

            if application["status"] == "submission_status_unknown":
                st.error(
                    "Verify the application directly on AIA Workday before making "
                    "another status change. Do not retry until you confirm it was not submitted."
                )
            if application["status"] == "submitting":
                st.info("Submission is in progress. Refresh the dashboard to check its result.")
                if st.button(
                    "Mark outcome unknown for manual verification",
                    key=f'unknown-submit-{application["id"]}',
                ):
                    try:
                        request_api(
                            f'/api/applications/{application["id"]}',
                            "PATCH",
                            {
                                "status": "submission_status_unknown",
                                "notes": application["notes"],
                            },
                        )
                    except RuntimeError as error:
                        st.error(str(error))
                    else:
                        st.warning(
                            "Check AIA Workday before making any further submission attempt."
                        )
                        st.rerun()
                continue

            status_value = application["status"]
            status_index = (
                APPLICATION_STATUSES.index(status_value)
                if status_value in APPLICATION_STATUSES
                else 0
            )
            with st.form(f'application-tracking-{application["id"]}'):
                new_status = st.selectbox(
                    "Application stage",
                    APPLICATION_STATUSES,
                    index=status_index,
                    key=f'application-status-{application["id"]}',
                )
                notes = st.text_area(
                    "Notes",
                    value=application["notes"] or "",
                    key=f'application-notes-{application["id"]}',
                )
                save_tracking = st.form_submit_button("Save tracking update")
            if save_tracking:
                try:
                    request_api(
                        f'/api/applications/{application["id"]}',
                        "PATCH",
                        {"status": new_status, "notes": notes or None},
                    )
                except RuntimeError as error:
                    st.error(str(error))
                else:
                    st.success("Application tracking updated.")
                    st.rerun()
else:
    st.info("Approve a matched job to add it to application tracking.")