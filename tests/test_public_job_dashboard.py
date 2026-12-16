import unittest
from unittest.mock import patch

from api.main import _render_public_jobs_html, public_job_listings


class PublicJobDashboardTests(unittest.TestCase):
    def test_public_page_contains_only_escaped_job_summaries(self):
        html = _render_public_jobs_html(
            [
                {
                    "company": "<script>alert(1)</script>",
                    "role": "Data Engineer",
                    "location": "Hong Kong",
                    "source": "manual",
                    "match_score": 0.8,
                    "status": "queued",
                    "url": "https://example.com/jobs/1",
                    "description": "Private description",
                    "cover_letter": "Private cover letter",
                }
            ]
        )

        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn('href="https://example.com/jobs/1"', html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("Private description", html)
        self.assertNotIn("Private cover letter", html)
        self.assertNotIn("80%", html)
        self.assertNotIn("Source", html)
        self.assertNotIn("Match", html)
        self.assertNotIn("Status", html)

    def test_public_page_rejects_non_http_job_links(self):
        html = _render_public_jobs_html(
            [
                {
                    "company": "Example Co",
                    "role": "Analyst",
                    "location": None,
                    "source": "manual",
                    "match_score": None,
                    "status": "queued",
                    "url": "javascript:alert(1)",
                }
            ]
        )

        self.assertIn("Link unavailable", html)
        self.assertNotIn('href="javascript:', html)
        self.assertIn("Not specified", html)

    @patch("api.main.SessionLocal")
    def test_public_route_queries_only_listing_summary_columns(self, session_factory):
        session = session_factory.return_value.__enter__.return_value
        session.execute.return_value.mappings.return_value.all.return_value = []

        response = public_job_listings()

        self.assertEqual(response.status_code, 200)
        statement = session.execute.call_args.args[0]
        self.assertEqual(
            [column.name for column in statement.selected_columns],
            [
                "company",
                "role",
                "location",
                "url",
            ],
        )


if __name__ == "__main__":
    unittest.main()
