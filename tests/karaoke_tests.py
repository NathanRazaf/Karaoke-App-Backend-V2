from base_tests import BaseKaraokeTestCase


class KaraokeSessionTestCase(BaseKaraokeTestCase):
    """Test cases specifically for karaoke sessions"""

    def test_create_single_session(self):
        """Test creating a single karaoke session"""
        response = self.app.post("/api/sessions", json={
            "title": "Test Karaoke Session",
            "admin_password": "test_password"
        })
        data = self.assert_response_success(response, 201)
        self.assertIn('data', data)
        self.assertIn('id', data['data'])

    def test_create_multiple_sessions(self):
        """Test creating multiple sessions and listing them"""
        self.create_karaoke_session(1)
        self.create_karaoke_session(2)

        response = self.app.get("/api/sessions")
        data = self.assert_response_success(response)
        self.assertEqual(len(data['data']), 2)

    def test_get_karaoke_session(self):
        """Test retrieving a specific karaoke session"""
        session_id = self.create_karaoke_session(1)

        response = self.app.get(f"/api/sessions/{session_id}")
        data = self.assert_response_success(response)
        self.assertEqual(data['data']['title'], "Test Karaoke Session 1")

    def test_update_karaoke_session(self):
        """Test updating a karaoke session"""
        session_id = self.create_karaoke_session(1)

        response = self.app.put(f"/api/sessions/{session_id}", json={
            "title": "Updated Karaoke Session 1"
        })
        data = self.assert_response_success(response)
        self.assertEqual(data['data']['title'], "Updated Karaoke Session 1")

    def test_delete_karaoke_session(self):
        """Test deleting a karaoke session"""
        session_id = self.create_karaoke_session(1)

        response = self.app.delete(f"/api/sessions/{session_id}")
        self.assert_response_success(response)

        # Confirm session is deleted
        response = self.app.get(f"/api/sessions/{session_id}")
        self.assert_response_error(response, 404)

    def test_session_validation(self):
        """Test session creation validation"""
        # Test empty title
        response = self.app.post("/api/sessions", json={
            "title": ""
        })
        self.assert_response_error(response, 400)

        # Test title too long
        response = self.app.post("/api/sessions", json={
            "title": "x" * 101
        })
        self.assert_response_error(response, 400)

    def test_get_nonexistent_session(self):
        """Test getting a session that doesn't exist"""
        response = self.app.get("/api/sessions/507f1f77bcf86cd799439011")  # Valid ObjectId that doesn't exist
        self.assert_response_error(response, 404)

    def test_invalid_session_id_format(self):
        """Test using invalid session ID format"""
        response = self.app.get("/api/sessions/invalid_id")
        self.assert_response_error(response, 400)


if __name__ == "__main__":
    import unittest
    unittest.main()