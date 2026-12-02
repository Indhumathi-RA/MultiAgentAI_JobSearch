import unittest
from unittest.mock import Mock, patch

from fastapi import BackgroundTasks, HTTPException

from api.routes import ingest_job, submit_application
from api.schemas import JobCreate


class DeploymentModeTests(unittest.TestCase):
    def test_ingesting_job_does_not_start_worker_when_processing_is_disabled(self):
        session = Mock()
        session.scalar.return_value = None
        payload = JobCreate(
            source="manual",
            company="Example Co",
            role="Data Engineer",
            location="Hong Kong",
            description="Build data pipelines",
            url="https://example.com/jobs/data-engineer",
        )
        background_tasks = BackgroundTasks()

        with patch("api.routes.JOB_PROCESSING_ENABLED", False):
            ingest_job(payload, background_tasks, session)

        self.assertEqual(background_tasks.tasks, [])

    def test_aia_submission_is_rejected_when_disabled(self):
        session = Mock()
        with patch("api.routes.AIA_SUBMISSION_ENABLED", False):
            with self.assertRaises(HTTPException) as error:
                submit_application(1, session)

        self.assertEqual(error.exception.status_code, 503)
        session.scalar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
