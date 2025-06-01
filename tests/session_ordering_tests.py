import random
import string
import sys
import os
# Add the parent directory to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from base_tests import BaseKaraokeTestCase


class SessionOrderingTestCase(BaseKaraokeTestCase):
    """Test cases specifically for karaoke items"""
    YOUTUBE_CHARSET = string.ascii_letters + string.digits + '-_'
    VIDEO_ID_LENGTH = 11

    def add_item_to_session(self, session_id, user_id, title):
        """Add an item to a karaoke session"""
        response = self.app.post(f"/api/sessions/{session_id}/items", json={
            "username": f"user{user_id}",
            "title": title,
        })
        self.assert_response_success(response, 201)
        self.assert_correct_order(session_id)

    def assert_correct_order(self, session_id):
        """Assert that items are in the correct order based on criteria"""
        # Get the items in the session
        response = self.app.get(f"/api/sessions/{session_id}/items")
        data = self.assert_response_success(response)
        items = data['data']['items']

        # Rule 1: No songs with the same title should be going twice in a row
        last_title = None
        for item in items:
            if last_title is not None:
                self.assertNotEqual(last_title, item['title'],
                                    "Two consecutive items have the same title")
            last_title = item['title']

        # Rule 2: Fairness constraint - A user should not sing if there are upcoming songs
        # from users who have sung strictly less than them

        # First, let's simulate the session progression
        user_sing_counts = {}

        # Initialize all users with 0 counts
        for item in items:
            username = item['username']
            if username not in user_sing_counts:
                user_sing_counts[username] = 0

        # Now simulate the session song by song
        for current_index, current_item in enumerate(items):
            current_user = current_item['username']

            # Before this user sings, check if it's fair
            current_user_count = user_sing_counts[current_user]

            # Look at remaining songs (after current position) to see who still wants to sing
            remaining_songs = items[current_index + 1:]
            remaining_users = set(item['username'] for item in remaining_songs)

            # Check fairness: current user should not sing if there are users in the remaining
            # songs who have sung strictly less than the current user
            for remaining_user in remaining_users:
                remaining_user_count = user_sing_counts[remaining_user]
                if remaining_user_count < current_user_count:
                    self.fail(
                        f"Fairness violation at position {current_index + 1}: "
                        f"{current_user} (sung {current_user_count} times) is singing while "
                        f"{remaining_user} (sung {remaining_user_count} times) still has "
                        f"upcoming songs and has sung less"
                    )

            # Now this user sings (increment their count)
            user_sing_counts[current_user] += 1

    def test_simulate_session_success(self):
        """Simulate a karaoke session with multiple items"""
        session_id = self.create_karaoke_session(1)
        self.add_item_to_session(session_id, 1, "Study Me")
        self.add_item_to_session(session_id, 2, "Stairway to Heaven")
        self.add_item_to_session(session_id, 3, "Master of Puppets")
        self.add_item_to_session(session_id, 4, "Bohemian Rhapsody")

    def test_simulate_session_two_songs_in_a_row(self):
        """Simulate a karaoke session with multiple items"""
        session_id = self.create_karaoke_session(1)
        self.add_item_to_session(session_id, 1, "Study Me")
        self.add_item_to_session(session_id, 2, "Never Gonna Give You Up")
        self.add_item_to_session(session_id, 3, "Never Gonna Give You Up")
        self.add_item_to_session(session_id, 4, "Bohemian Rhapsody")

    def test_simulate_session_bad_order(self):
        """Simulate a karaoke session with multiple items"""
        session_id = self.create_karaoke_session(1)
        self.add_item_to_session(session_id, 1, "Study Me")
        self.add_item_to_session(session_id, 2, "Never Gonna Give You Up")
        self.add_item_to_session(session_id, 4, "Bohemian Rhapsody")
        self.add_item_to_session(session_id, 1, "Sultans of Swing")
        self.add_item_to_session(session_id, 3, "Master of Puppets")

if __name__ == "__main__":
    import unittest
    unittest.main()