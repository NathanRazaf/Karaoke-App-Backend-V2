from base_tests import BaseKaraokeTestCase


class KaraokeItemsTestCase(BaseKaraokeTestCase):
    """Test cases specifically for karaoke items"""

    def test_add_item_to_session_with_title_and_url(self):
        """Test adding an item to a karaoke session"""
        session_id = self.create_karaoke_session(1)

        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "test_user",
            "title": "Never Gonna Give You Up",
            "video_url": "https://www.youtube.com/watch?v=8leAAwMIigI"
        })
        data = self.assert_response_success(response, 201)
        self.assertEqual(data['data']['username'], "test_user")
        self.assertEqual(data['data']['title'], "Rick Astley - Never Gonna Give You Up (Karaoke Version)")
        self.assertEqual(data['data']['video_url'], "https://www.youtube.com/watch?v=8leAAwMIigI")

    def test_add_item_to_session_with_title_and_no_url(self):
        """Test adding an item to a karaoke session without a video URL"""
        session_id = self.create_karaoke_session(1)

        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "test_user",
            "title": "Never Gonna Give You Up",
            "artist": "Rick Astley"
        })
        data = self.assert_response_success(response, 201)
        self.assertEqual(data['data']['username'], "test_user")
        # The YouTube API should override the title with the video title
        self.assertEqual(data['data']['title'], "Rick Astley - Never Gonna Give You Up (Karaoke Version)")
        # The YouTube API should provide the video URL of the song
        self.assertEqual(data['data']['video_url'], "https://www.youtube.com/watch?v=8leAAwMIigI")

    def test_add_item_to_session_with_bad_title_and_no_url(self):
        """Test adding an item to a karaoke session without a video URL but with a nonexistent title"""
        session_id = self.create_karaoke_session(1)

        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "test_user",
            "title": "dfjsfhsfdfufiaid;aifosdadjiasduaoiduaiduasoduasidauidu"
        })
        self.assert_response_error(response, 404)

    def test_add_item_to_session_with_bad_title_and_url(self):
        """Test adding an item to a karaoke session without a video URL
        but with a nonexistent title and a fallback URL"""
        session_id = self.create_karaoke_session(1)

        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "test_user",
            "title": "dfjsfhsfdfufiaid;aifosdadjiasduaoiduaiduasoduasidauidu",
            "video_url": "https://www.youtube.com/watch?v=8leAAwMIigI"
        })
        data = self.assert_response_success(response, 201)
        self.assertEqual(data['data']['username'], "test_user")
        # The given URL should be used and its title overrides the provided title
        self.assertEqual(data['data']['title'], "Rick Astley - Never Gonna Give You Up (Karaoke Version)")

    def test_add_item_to_session_with_bad_title_and_bad_url(self):
        """Test adding an item to a karaoke session without a video URL
        but with a nonexistent title and a fallback URL that doesn't work"""
        session_id = self.create_karaoke_session(1)

        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "test_user",
            "title": "dfjsfhsfdfufiaid;aifosdadjiasduaoiduaiduasoduasidauidu",
            "video_url": "https://www.youtube.com/watch?v=wrong_url__"
        })
        self.assert_response_error(response, 404)

    def test_repeated_search_uses_the_cache(self):
        """The same song, ignoring case and spacing, is only searched on YouTube once"""
        session_id = self.create_karaoke_session(1)
        urls = set()
        for title in ("Africa", " africa ", "AFRICA"):
            response = self.app.post(f"/api/sessions/{session_id}/items", json={
                "username": "test_user", "title": title, "artist": "Toto"})
            urls.add(self.assert_response_success(response, 201)['data']['video_url'])
        self.assertEqual(self.youtube.call_count, 1)
        self.assertEqual(len(urls), 1)

    def test_failed_search_is_not_cached(self):
        """A song that wasn't found is searched again next time"""
        session_id = self.create_karaoke_session(1)
        for _ in range(2):
            self.assert_response_error(self.app.post(f"/api/sessions/{session_id}/items", json={
                "username": "test_user", "title": "dfjsfhsfdfufiaid"}), 404)
        self.assertEqual(self.youtube.call_count, 2)

    def test_get_session_items(self):
        """Test getting all items from a session"""
        session_id = self.create_karaoke_session(1)

        # Add an item using the helper method
        self.create_karaoke_item(session_id)

        response = self.app.get(f"/api/sessions/{session_id}/items")
        data = self.assert_response_success(response)
        self.assertEqual(len(data['data']['items']), 1)
        self.assertEqual(data['data']['session_title'], "Test Karaoke Session 1")

    def test_get_specific_item(self):
        """Test getting a specific item from a session"""
        session_id = self.create_karaoke_session(1)
        item_id = self.create_karaoke_item(session_id)

        response = self.app.get(f"/api/sessions/{session_id}/items/{item_id}")
        data = self.assert_response_success(response)
        self.assertEqual(data['data']['username'], "test_user")

    def test_update_item(self):
        """Test updating a karaoke item"""
        session_id = self.create_karaoke_session(1)
        item_id = self.create_karaoke_item(session_id)

        response = self.app.put(f"/api/sessions/{session_id}/items/{item_id}", json={
            "username": "updated_user",
            "title": "Updated Song Title"
        }, headers=self.admin_headers(session_id))
        data = self.assert_response_success(response)
        self.assertEqual(data['data']['username'], "updated_user")
        self.assertEqual(data['data']['title'], "Updated Song Title")

    def test_delete_item(self):
        """Test deleting a karaoke item"""
        session_id = self.create_karaoke_session(1)
        item_id = self.create_karaoke_item(session_id)

        response = self.app.delete(f"/api/sessions/{session_id}/items/{item_id}", headers=self.admin_headers(session_id))
        self.assert_response_success(response)

        # Confirm item is deleted
        response = self.app.get(f"/api/sessions/{session_id}/items/{item_id}")
        self.assert_response_error(response, 404)

    def test_toggle_item_completion(self):
        """Test toggling item completion status"""
        session_id = self.create_karaoke_session(1)
        item_id = self.create_karaoke_item(session_id)

        # Toggle to completed
        response = self.app.patch(f"/api/sessions/{session_id}/items/{item_id}/toggle", headers=self.admin_headers(session_id))
        data = self.assert_response_success(response)
        self.assertTrue(data['data']['is_completed'])

        # Toggle back to pending
        response = self.app.patch(f"/api/sessions/{session_id}/items/{item_id}/toggle", headers=self.admin_headers(session_id))
        data = self.assert_response_success(response)
        self.assertFalse(data['data']['is_completed'])

    def test_item_validation(self):
        """Test item creation validation"""
        session_id = self.create_karaoke_session(1)

        # Test missing username
        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Test Song"
        })
        self.assert_response_error(response, 400)

        # Test username too long
        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": "x" * 51,
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Test Song"
        })
        self.assert_response_error(response, 400)

    def test_add_item_to_nonexistent_session(self):
        """Test adding item to a session that doesn't exist"""
        response = self.app.post("/api/sessions/507f1f77bcf86cd799439011/items", json={
            "username": "test_user",
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Test Song"
        })
        self.assert_response_error(response, 404)


if __name__ == "__main__":
    import unittest
    unittest.main()