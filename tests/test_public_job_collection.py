import unittest
from unittest.mock import patch

from scripts.run_public_job_collection import (
    run_public_job_collection,
    validate_collection_settings,
)


class PublicJobCollectionTests(unittest.TestCase):
    def test_collection_requires_a_tls_enabled_neon_url(self):
        with self.assertRaisesRegex(RuntimeError, "valid PostgreSQL URL"):
            validate_collection_settings("not a database url", False)

        with self.assertRaisesRegex(RuntimeError, "TLS-enabled Neon"):
            validate_collection_settings(
                "postgresql://user:password@localhost/jobs?sslmode=require",
                False,
            )

        with self.assertRaisesRegex(RuntimeError, "TLS-enabled Neon"):
            validate_collection_settings(
                "postgresql://user:password@ep-example.neon.tech/jobs",
                False,
            )

    def test_collection_refuses_to_process_jobs(self):
        with self.assertRaisesRegex(RuntimeError, "JOB_PROCESSING_ENABLED=false"):
            validate_collection_settings(
                "postgresql://user:password@ep-example.neon.tech/jobs"
                "?sslmode=require",
                True,
            )

    def test_collection_runs_each_feed_group_and_returns_counts(self):
        database_url = (
            "postgresql://user:password@ep-example.neon.tech/jobs?sslmode=require"
        )
        with (
            patch(
                "jobs.public_sources.collect_frequent_public_jobs",
                return_value=2,
            ) as frequent,
            patch(
                "jobs.public_sources.collect_hourly_public_jobs",
                return_value=3,
            ) as hourly,
            patch(
                "jobs.public_sources.collect_configured_public_jobs",
                return_value=4,
            ) as configured,
        ):
            result = run_public_job_collection(database_url, False)

        self.assertEqual(result, {"frequent": 2, "hourly": 3, "configured": 4})
        frequent.assert_called_once_with()
        hourly.assert_called_once_with()
        configured.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
