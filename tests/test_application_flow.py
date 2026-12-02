import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from api.routes import (
    approve_job,
    list_applications,
    reject_job,
    submit_application,
    update_cover_letter,
    update_application,
)
from api.routes import ManualActionRequired, SubmissionOutcomeUnknown
from api.schemas import ApplicationRead, ApplicationUpdate, CoverLetterUpdate
from database.models import Application, Base, Job
from jobs.worker import _save_match


class ApplicationFlowTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )
        self.session_patch = patch("jobs.worker.SessionLocal", self.session_factory)
        self.session_patch.start()
        with self.session_factory.begin() as session:
            job = Job(
                source="test",
                external_id="hk-1",
                company="Example Co",
                role="Data Engineer",
                location="Hong Kong",
                description="Build data pipelines",
                url="https://example.com/jobs/hk-1",
                status="processing",
            )
            session.add(job)
            session.flush()
            self.job_id = job.id

    def tearDown(self):
        self.session_patch.stop()
        self.engine.dispose()

    def test_match_approval_and_tracking_flow(self):
        needs_approval, *_ = _save_match(self.job_id, 0.9, "Draft cover letter")
        self.assertTrue(needs_approval)

        with self.session_factory() as session:
            approval = approve_job(self.job_id, session)
            self.assertEqual(approval.status, "approved")

            applications = list_applications(session)
            self.assertEqual(len(applications), 1)
            application = applications[0]
            self.assertEqual(application.job_id, self.job_id)
            self.assertEqual(application.status, "approved_for_manual_submission")
            self.assertEqual(application.job_url, "https://example.com/jobs/hk-1")
            self.assertEqual(
                ApplicationRead.model_validate(application).job_url,
                "https://example.com/jobs/hk-1",
            )

            updated = update_application(
                application.id,
                ApplicationUpdate(status="applied", notes="Submitted on company site"),
                session,
            )
            self.assertEqual(updated.status, "applied")
            self.assertEqual(updated.notes, "Submitted on company site")
            self.assertIsNotNone(updated.applied_at)
            self.assertIsNotNone(updated.updated_at)
            self.assertEqual(
                ApplicationRead.model_validate(updated).job_url,
                "https://example.com/jobs/hk-1",
            )

        with self.session_factory() as session:
            stored = session.scalar(select(Application))
            self.assertEqual(stored.status, "applied")
            self.assertEqual(stored.job_id, self.job_id)
            job = session.get(Job, self.job_id)
            self.assertEqual(job.cover_letter, "Draft cover letter")

    def test_rejection_does_not_create_application(self):
        needs_approval, *_ = _save_match(self.job_id, 0.9, "Draft cover letter")
        self.assertTrue(needs_approval)

        with self.session_factory() as session:
            approval = reject_job(self.job_id, session)
            self.assertEqual(approval.status, "rejected")
            self.assertEqual(list_applications(session), [])

    def test_cover_letter_can_be_edited_before_approval_and_persisted(self):
        _save_match(self.job_id, 0.9, "Draft cover letter")

        with self.session_factory() as session:
            updated = update_cover_letter(
                self.job_id,
                CoverLetterUpdate(cover_letter="  Edited cover letter  "),
                session,
            )

        self.assertEqual(updated.cover_letter, "Edited cover letter")
        with self.session_factory() as session:
            stored = session.get(Job, self.job_id)
            self.assertEqual(stored.cover_letter, "Edited cover letter")

    def test_cover_letter_edit_is_rejected_after_application(self):
        _save_match(self.job_id, 0.9, "Draft cover letter")

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            update_application(
                application.id,
                ApplicationUpdate(status="applied", notes=None),
                session,
            )
            with self.assertRaises(HTTPException) as context:
                update_cover_letter(
                    self.job_id,
                    CoverLetterUpdate(cover_letter="Changed after submission"),
                    session,
                )

        self.assertEqual(context.exception.status_code, 409)

    def test_cover_letter_cannot_be_blank(self):
        with self.assertRaises(ValueError):
            CoverLetterUpdate(cover_letter=" \n ")

    def test_aia_approval_requires_and_records_final_submission(self):
        with self.session_factory.begin() as session:
            session.get(Job, self.job_id).source = "workday:aia-external"
        needs_approval, *_ = _save_match(self.job_id, 0.9, "Draft cover letter")
        self.assertTrue(needs_approval)

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            self.assertEqual(application.status, "awaiting_final_review")
            update_cover_letter(
                self.job_id,
                CoverLetterUpdate(cover_letter="Final reviewed letter"),
                session,
            )

            with patch("api.routes.AiaWorkdayApplicationAgent.submit") as submit:
                updated = submit_application(application.id, session)

        submit.assert_called_once_with(
            job_url="https://example.com/jobs/hk-1",
            cover_letter="Final reviewed letter",
        )
        self.assertEqual(updated.status, "applied")
        self.assertIsNotNone(updated.applied_at)
        self.assertIn("confirmed", updated.submission_message)

    def test_non_aia_jobs_cannot_use_automated_submission(self):
        needs_approval, *_ = _save_match(self.job_id, 0.9, "Draft cover letter")
        self.assertTrue(needs_approval)

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            with self.assertRaises(HTTPException) as context:
                submit_application(application.id, session)

        self.assertEqual(context.exception.status_code, 409)

    def test_aia_missing_answers_return_to_final_review(self):
        with self.session_factory.begin() as session:
            session.get(Job, self.job_id).source = "workday:aia-external"
        _save_match(self.job_id, 0.9, "Draft cover letter")

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            with patch(
                "api.routes.AiaWorkdayApplicationAgent.submit",
                side_effect=ManualActionRequired("Required field: work authorization"),
            ):
                with self.assertRaises(HTTPException) as context:
                    submit_application(application.id, session)

            self.assertEqual(context.exception.status_code, 422)
            self.assertEqual(application.status, "awaiting_final_review")
            self.assertEqual(application.submission_message, "Required field: work authorization")

    def test_unknown_submission_outcome_blocks_retry(self):
        with self.session_factory.begin() as session:
            session.get(Job, self.job_id).source = "workday:aia-external"
        _save_match(self.job_id, 0.9, "Draft cover letter")

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            with patch(
                "api.routes.AiaWorkdayApplicationAgent.submit",
                side_effect=SubmissionOutcomeUnknown("No confirmation appeared."),
            ) as submit:
                with self.assertRaises(HTTPException) as context:
                    submit_application(application.id, session)
                self.assertEqual(context.exception.status_code, 502)
                self.assertEqual(application.status, "submission_status_unknown")

                with self.assertRaises(HTTPException) as retry:
                    submit_application(application.id, session)

        self.assertEqual(retry.exception.status_code, 409)
        submit.assert_called_once()

    def test_aia_cannot_be_marked_applied_without_submit_confirmation(self):
        with self.session_factory.begin() as session:
            session.get(Job, self.job_id).source = "workday:aia-external"
        _save_match(self.job_id, 0.9, "Draft cover letter")

        with self.session_factory() as session:
            approve_job(self.job_id, session)
            application = list_applications(session)[0]
            with self.assertRaises(HTTPException) as context:
                update_application(
                    application.id,
                    ApplicationUpdate(status="applied", notes=None),
                    session,
                )

        self.assertEqual(context.exception.status_code, 409)

    def test_application_update_rejects_unknown_status(self):
        with self.assertRaises(ValueError):
            ApplicationUpdate(status="submitted", notes=None)


if __name__ == "__main__":
    unittest.main()
