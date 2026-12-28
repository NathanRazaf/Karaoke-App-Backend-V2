import sys
import os
# Add the parent directory to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hashlib
import unittest
from unittest.mock import Mock, patch
from flask import Flask
from utilities.db import mongo, init_db
from utilities import security
from routes.karaoke_routes import karaoke_bp
from routes.karaoke_item_routes import karaoke_item_bp
from pymongo.errors import ConnectionFailure


RICK_ROLL = "Rick Astley - Never Gonna Give You Up (Karaoke Version)"


def fake_youtube_without_searches(url, params=None, timeout=None):
    """The search quota is used up, everything else works"""
    if url.endswith("/search"):
        return Mock(status_code=403, json=lambda: {"error": {"errors": [{"reason": "quotaExceeded"}]}})
    return fake_youtube(url, params, timeout)


def fake_youtube(url, params=None, timeout=None):
    """Stands in for the YouTube API, so tests need no key and use no quota"""
    if url.endswith("/videos"):
        items = [{
            "id": video_id,
            "snippet": {"title": RICK_ROLL, "channelTitle": "Sing King"},
            "status": {"privacyStatus": "unlisted" if video_id == "unlisted_id" else "public"},
            "contentDetails": {"duration": "PT3M33S"}
        } for video_id in params["id"].split(",") if video_id != "wrong_url__"]
    elif "dfjsfhsfdfu" in params["q"]:
        items = []
    elif "Never Gonna Give You Up" in params["q"]:
        items = [{"id": {"videoId": "8leAAwMIigI"}, "snippet": {"title": RICK_ROLL}}]
    else:
        video_id = hashlib.sha256(params["q"].casefold().encode()).hexdigest()  # different for every song
        items = [{"id": {"videoId": video_id[n:n + 11]}, "snippet": {
            "title": params["q"] + (f" &amp; version {n + 1}" if n else ""), "channelTitle": f"Channel {n + 1}"
        }} for n in range(params["maxResults"])]
    return Mock(status_code=200, json=lambda: {"items": items})


class BaseKaraokeTestCase(unittest.TestCase):
    """Base test class with common setup and helper methods"""

    @classmethod
    def setUpClass(cls):
        """Set up test app with separate database"""
        # Create a separate Flask app for testing
        cls.test_app = Flask(__name__)
        cls.test_app.config['TESTING'] = True
        cls.test_app.config['MONGO_URI'] = os.getenv('MONGO_TEST_URI', 'mongodb://localhost:27017/karaoke_app_test')
        cls.test_app.secret_key = 'test-secret-key'

        # Register blueprints
        cls.test_app.register_blueprint(karaoke_bp, url_prefix='/api')
        cls.test_app.register_blueprint(karaoke_item_bp, url_prefix='/api')

        # Initialize database for test app
        init_db(cls.test_app)

    def setUp(self):
        security._windows.clear()  # every test starts with fresh rate limits

        patcher = patch("utilities.youtube.requests.get", side_effect=fake_youtube)
        self.youtube = patcher.start()
        self.addCleanup(patcher.stop)
        key_patcher = patch("utilities.youtube.api_key_manager.get_key", return_value="test-key")
        key_patcher.start()
        self.addCleanup(key_patcher.stop)

        # Create the test client
        self.app = self.test_app.test_client()

        # Push the application context
        self.ctx = self.test_app.app_context()
        self.ctx.push()

        # Clear the test database before each test
        try:
            with self.test_app.app_context():
                mongo.cx.admin.command('ping')
                # Clear all collections in the test database
                mongo.db.karaoke.delete_many({})
                mongo.db.youtube_cache.delete_many({})
                mongo.db.songs.delete_many({})
        except ConnectionFailure:
            self.fail("MongoDB connection failed. Make sure MongoDB is running.")

    def tearDown(self):
        # Clear the test database after each test
        try:
            with self.test_app.app_context():
                mongo.db.karaoke.delete_many({})
        except:
            pass  # Ignore cleanup errors

        # Remove the app context
        self.ctx.pop()

    @classmethod
    def tearDownClass(cls):
        """Clean up test database completely"""
        try:
            with cls.test_app.app_context():
                mongo.cx.drop_database('karaoke_app_test')
        except:
            pass

    def test_mongodb_connection(self):
        """Test that MongoDB connection works"""
        try:
            mongo.cx.admin.command('ping')
            self.assertTrue(True)
        except ConnectionFailure:
            self.fail("MongoDB connection failed")

    # Helper methods that can be used by all test classes
    def create_karaoke_session(self, num):
        """Helper method to create a karaoke session"""
        response = self.app.post("/api/sessions", json={
            "title": f"Test Karaoke Session {num}",
            "admin_password": "test_password"
        })
        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data['success'])
        self.assertIn('data', data)
        self.assertIn('id', data['data'])
        self.assertIn('access_code', data['data'])
        # Verify access code is 6 characters
        self.assertEqual(len(data['data']['access_code']), 6)
        return data['data']['id']

    def admin_headers(self, session_id, password="test_password"):
        """Log in as admin and return the headers for admin requests"""
        response = self.app.post(f"/api/sessions/{session_id}/login", json={"password": password})
        return {"Authorization": f"Bearer {self.assert_response_success(response)['data']['token']}"}

    def create_karaoke_item(self, session_id, username="test_user", video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", title="Never Gonna Give You Up", artist="Rick Astley"):
        """Helper method to create a karaoke item"""
        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": username,
            "video_url": video_url,
            "title": title,
            "artist": artist
        })
        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['data']['username'], username)
        return data['data']['id']

    def assert_response_success(self, response, expected_status=200):
        """Helper method to assert successful response"""
        self.assertEqual(response.status_code, expected_status)
        data = response.get_json()
        self.assertTrue(data['success'])
        return data

    def assert_response_error(self, response, expected_status=400):
        """Helper method to assert error response"""
        self.assertEqual(response.status_code, expected_status)
        data = response.get_json()
        self.assertFalse(data['success'])
        self.assertIn('error', data)
        return data