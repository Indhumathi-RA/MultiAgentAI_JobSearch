import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from api.routes import list_jobs
from database.models import Base, Job
from jobs.locations import location_matches_region
from jobs.worker import _claim_prequalified_jobs, _claim_queued_jobs


class HongKongLocationFilterTests(unittest.TestCase):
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
            session.add_all(
                [
                    Job(
                        source="test",
                        company="HK Co",
                        role="Engineer",
                        location="Hong Kong",
                        description="Python",
                        url="https://example.com/hk",
                        status="queued",
                        match_score=0.9,
                    ),
                    Job(
                        source="test",
                        company="US Co",
                        role="Engineer",
                        location="US Only",
                        description="Python",
                        url="https://example.com/us",
                        status="queued",
                        match_score=0.95,
                    ),
                    Job(
                        source="test",
                        company="AIA Co",
                        role="Engineer",
                        location="HK-AIA Building (AIA HK)",
                        description="Python",
                        url="https://example.com/hk-alias",
                        status="queued",
                        match_score=0.85,
                    ),
                    Job(
                        source="test",
                        company="HKJC Co",
                        role="Engineer",
                        location="Sha Tin, New Territories, HK",
                        description="Python",
                        url="https://example.com/hk-trailing-alias",
                        status="queued",
                        match_score=0.82,
                    ),
                    Job(
                        source="test",
                        company="HK Co",
                        role="Designer",
                        location="Hong Kong",
                        description="Design",
                        url="https://example.com/below-threshold",
                        status="below_threshold",
                        match_score=0.3,
                    ),
                ]
            )

    def tearDown(self):
        self.session_patch.stop()
        self.engine.dispose()

    def test_region_match_requires_explicit_hong_kong_location(self):
        self.assertTrue(location_matches_region("Hong Kong SAR"))
        self.assertTrue(location_matches_region("Remote - Hong Kong"))
        self.assertTrue(location_matches_region("HK-AIA Hong Kong & Macau"))
        self.assertTrue(location_matches_region("HK-ONE ES 45/F"))
        self.assertFalse(location_matches_region("Remote"))
        self.assertFalse(location_matches_region("Latin America"))
        self.assertFalse(location_matches_region(None))

    def test_worker_claims_only_hong_kong_jobs(self):
        claimed = _claim_queued_jobs(limit=10)

        self.assertEqual(
            {job[1] for job in claimed},
            {"HK Co", "AIA Co", "HKJC Co"},
        )
        with self.session_factory() as session:
            us_job = session.scalar(select(Job).where(Job.company == "US Co"))
        self.assertEqual(us_job.status, "queued")

    def test_dashboard_job_query_returns_only_scored_hong_kong_matches(self):
        with self.session_factory() as session:
            jobs = list_jobs(
                status_filter=None,
                limit=200,
                matched_only=True,
                session=session,
            )

        self.assertEqual(
            {job.company for job in jobs},
            {"HK Co", "AIA Co", "HKJC Co"},
        )

    def test_previously_scored_jobs_above_threshold_enter_review_processing(self):
        with self.session_factory.begin() as session:
            job = Job(
                source="test",
                company="Previously scored Co",
                role="AI Engineer",
                location="HK-AIA Hong Kong & Macau",
                description="Machine learning",
                url="https://example.com/previously-scored",
                status="below_threshold",
                match_score=0.5,
            )
            session.add(job)
            session.flush()
            job_id = job.id

        claimed = _claim_prequalified_jobs(limit=10)

        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0][0], job_id)
        with self.session_factory() as session:
            job = session.get(Job, job_id)
        self.assertEqual(job.status, "processing")


if __name__ == "__main__":
    unittest.main()
