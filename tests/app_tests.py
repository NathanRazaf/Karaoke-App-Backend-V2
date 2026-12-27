import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from pymongo import MongoClient

import base_tests  # noqa: F401  (makes the app importable)

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_URI = os.getenv("MONGO_TEST_URI", "mongodb://localhost:27017/karaoke_app_test")
SETTINGS = {
    "MONGO_URI": TEST_URI,
    "API_KEY_1": "test-key",
    "ALLOWED_ORIGINS": "http://localhost:5173, https://party.netlify.app/",
}


class AppTestCase(unittest.TestCase):
    """The real app.py: startup checks, allowed sites and health check"""

    def start(self, **settings):
        """Import app.py in a fresh process. Empty values count as missing."""
        return subprocess.run([sys.executable, "-c", "import app"], cwd=BACKEND, capture_output=True,
                              text=True, env={**os.environ, **SETTINGS, **settings})

    def test_init_db_creates_the_indexes(self):
        def init(**settings):
            return subprocess.run([sys.executable, "init_db.py"], cwd=BACKEND, capture_output=True, text=True,
                                  env={**os.environ, **SETTINGS, **settings})

        for _ in range(2):  # safe to repeat
            self.assertEqual(init().returncode, 0)
        with MongoClient(TEST_URI) as client:
            indexes = client.get_default_database().karaoke.index_information()
        self.assertTrue(indexes["access_code_1"]["unique"])
        self.assertEqual(indexes["expires_at_1"]["expireAfterSeconds"], 0)

        self.assertIn("ERROR: MONGO_URI is not set", init(MONGO_URI="").stderr)
        result = init(MONGO_URI="mongodb://user:hunter22@127.0.0.1:1/karaoke_app?serverSelectionTimeoutMS=300")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: Can't set up MongoDB", result.stderr)
        self.assertNotIn("hunter22", result.stderr)

    def client(self):
        with patch.dict(os.environ, SETTINGS):
            from app import app
        return app.test_client()

    def test_starts_with_all_settings(self):
        result = self.start()
        self.assertEqual((result.returncode, "is not set" in result.stderr), (0, False), result.stderr)

    def test_missing_mongo_uri_stops_the_app_with_a_clear_error(self):
        result = self.start(MONGO_URI="")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: MONGO_URI is not set", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_mongo_uri_without_database_name_stops_the_app(self):
        result = self.start(MONGO_URI="mongodb://user:hunter22@localhost:27017/?appName=Cluster0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no database name", result.stderr)
        self.assertNotIn("hunter22", result.stderr)

    def test_missing_api_key_is_logged_but_the_app_runs(self):
        result = self.start(API_KEY_1="")
        self.assertEqual(result.returncode, 0)
        self.assertIn("API_KEY_1 is not set", result.stderr)

    def test_only_allowed_sites_can_call_the_api(self):
        client = self.client()
        for origin, allowed in {
            "http://localhost:5173": True,
            "https://party.netlify.app": True,
            "https://evil.example": False,
            "https://party.netlify.app.evil.example": False,
            "http://party.netlify.app": False,
        }.items():
            with self.subTest(origin=origin):
                response = client.options("/api/sessions/1/items/1", headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "DELETE",
                    "Access-Control-Request-Headers": "authorization,content-type",
                })
                self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), origin if allowed else None)
                if allowed:
                    self.assertIn("DELETE", response.headers["Access-Control-Allow-Methods"])
                    self.assertIn("authorization", response.headers["Access-Control-Allow-Headers"])

    def test_health_check(self):
        response = self.client().get("/health")
        self.assertEqual((response.status_code, response.get_json()), (200, {"status": "ok"}))


if __name__ == "__main__":
    unittest.main()
