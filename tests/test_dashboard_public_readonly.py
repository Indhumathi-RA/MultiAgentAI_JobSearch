import json
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest


class PublicDashboardTests(unittest.TestCase):
    def test_public_read_only_mode_shows_only_job_summaries(self):
        requests = []
        job = {
            "id": 1,
            "company": "Example Co",
            "role": "Data Engineer",
            "location": "Hong Kong",
            "source": "manual",
            "match_score": 0.8,
            "status": "matched",
            "url": "https://example.com/jobs/1",
            "description": "Private job description",
            "cover_letter": "Private cover letter",
        }

        def fake_urlopen(request, timeout=120):
            requests.append((request.full_url, request.get_method()))
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = json.dumps([job]).encode()
            return response

        dashboard_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
        environment = {
            "API_BASE_URL": "http://127.0.0.1:8000",
            "JOB_PROCESSING_ENABLED": "true",
            "PUBLIC_READ_ONLY": "true",
        }
        with patch.dict(os.environ, environment), patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            app = AppTest.from_file(str(dashboard_path)).run()

        self.assertEqual(len(app.exception), 0)
        self.assertEqual(
            requests,
            [("http://127.0.0.1:8000/api/jobs?matched_only=true", "GET")],
        )
        self.assertEqual([button.label for button in app.button], ["Refresh dashboard"])
        self.assertEqual(list(app.expander), [])
        self.assertEqual([section.value for section in app.subheader], ["Matched jobs"])
        self.assertEqual(
            list(app.dataframe[0].value.columns),
            ["Company", "Role", "Location", "Source", "Match score", "Status", "URL"],
        )


if __name__ == "__main__":
    unittest.main()
