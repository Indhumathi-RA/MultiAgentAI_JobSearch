import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.routes import router
from api.security import require_api_token


class ApiSecurityTests(unittest.TestCase):
    @patch("api.security.API_ACCESS_TOKEN", "expected-token")
    def test_valid_bearer_token_is_accepted(self):
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials="expected-token",
        )

        self.assertIsNone(require_api_token(credentials))

    @patch("api.security.API_ACCESS_TOKEN", "expected-token")
    def test_missing_or_invalid_token_is_rejected(self):
        for credentials in (
            None,
            HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong-token"),
        ):
            with self.subTest(credentials=credentials):
                with self.assertRaises(HTTPException) as error:
                    require_api_token(credentials)

                self.assertEqual(error.exception.status_code, 401)

    @patch("api.security.APP_ENV", "production")
    @patch("api.security.API_ACCESS_TOKEN", None)
    def test_production_without_token_configuration_fails_closed(self):
        with self.assertRaises(HTTPException) as error:
            require_api_token(None)

        self.assertEqual(error.exception.status_code, 503)

    @patch("api.security.APP_ENV", "development")
    @patch("api.security.API_ACCESS_TOKEN", None)
    def test_local_development_remains_compatible_without_a_token(self):
        self.assertIsNone(require_api_token(None))

    def test_api_routes_require_a_bearer_token(self):
        app = FastAPI()
        app.include_router(router)
        session = Mock()
        session.scalars.return_value.all.return_value = []
        app.dependency_overrides[get_session] = lambda: session
        client = TestClient(app)

        with patch("api.security.API_ACCESS_TOKEN", "expected-token"):
            self.assertEqual(client.get("/api/jobs").status_code, 401)
            response = client.get(
                "/api/jobs",
                headers={"Authorization": "Bearer expected-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])


if __name__ == "__main__":
    unittest.main()
