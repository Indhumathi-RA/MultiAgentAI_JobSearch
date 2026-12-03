import unittest

from sqlalchemy import create_engine, text

from scripts.copy_jobs_to_neon import INSERT_JOB, listing_records


class CopyJobsToNeonTests(unittest.TestCase):
    def test_listing_copy_excludes_personal_processing_fields(self):
        record = listing_records(
            [
                {
                    "source": "manual",
                    "external_id": None,
                    "company": "Example Co",
                    "role": "Data Engineer",
                    "location": "Hong Kong",
                    "description": "Build data pipelines",
                    "url": "https://example.com/jobs/1",
                    "created_at": None,
                    "updated_at": None,
                    "match_score": 0.9,
                    "resume_draft": "private resume",
                    "cover_letter": "private letter",
                    "last_error": "private error",
                }
            ]
        )[0]

        self.assertEqual(record["status"], "queued")
        self.assertIsNone(record["match_score"])
        self.assertEqual(record["attempt_count"], 0)
        self.assertNotIn("resume_draft", record)
        self.assertNotIn("cover_letter", record)
        self.assertNotIn("last_error", record)

    def test_copy_is_idempotent_when_listing_already_exists(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE jobs ("
                        "source TEXT NOT NULL, external_id TEXT, company TEXT NOT NULL, "
                        "role TEXT NOT NULL, location TEXT, description TEXT NOT NULL, "
                        "url TEXT NOT NULL, status TEXT NOT NULL, match_score FLOAT, "
                        "attempt_count INTEGER NOT NULL, "
                        "created_at TIMESTAMP, updated_at TIMESTAMP, "
                        "UNIQUE(source, external_id), UNIQUE(source, url))"
                    )
                )
                rows = listing_records(
                    [
                        {
                            "source": "manual",
                            "external_id": "job-1",
                            "company": "Example Co",
                            "role": "Data Engineer",
                            "location": "Hong Kong",
                            "description": "Build data pipelines",
                            "url": "https://example.com/jobs/1",
                            "created_at": None,
                            "updated_at": None,
                        }
                    ]
                )
                first = connection.execute(INSERT_JOB, rows)
                second = connection.execute(INSERT_JOB, rows)
                count = connection.execute(
                    text("SELECT COUNT(*) FROM jobs")
                ).scalar_one()
        finally:
            engine.dispose()

        self.assertEqual(first.rowcount, 1)
        self.assertEqual(second.rowcount, 0)
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
