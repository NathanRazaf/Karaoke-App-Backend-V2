from concurrent.futures import ThreadPoolExecutor

from base_tests import BaseKaraokeTestCase
from utilities import security

GUESTS = 30


class PartyTestCase(BaseKaraokeTestCase):
    """A room full of guests behind one Wi-Fi address (all test requests come from 127.0.0.1)"""

    def setUp(self):
        super().setUp()
        self.session_id = self.create_karaoke_session(1)
        self.path = f"/api/sessions/{self.session_id}/items"

    def everyone(self, action):
        """Run action(guest number, their own client) for all guests at the same time"""
        with ThreadPoolExecutor(GUESTS) as pool:
            return list(pool.map(lambda n: action(n, self.test_app.test_client()), range(GUESTS)))

    def queue(self):
        return self.app.get(f"/api/sessions/{self.session_id}").get_json()["data"]["items"]

    def test_30_guests_each_add_a_new_song_at_once(self):
        """The hardest case: nothing is cached, so every guest needs a real YouTube search"""
        def add_song(n, client):
            for typed in ("so", "song", "song nu", "song number", f"song number {n}"):
                self.assertEqual(client.get("/api/songs/suggestions", query_string={"q": typed}).status_code, 200)
            return client.post(self.path, json={"username": f"guest{n}", "title": f"Song number {n}"}).status_code

        self.assertEqual(self.everyone(add_song), [201] * GUESTS)
        self.assertEqual(self.youtube.call_count, GUESTS)
        # Nobody's song was lost while the queue was being reordered
        self.assertEqual({item["username"] for item in self.queue()}, {f"guest{n}" for n in range(GUESTS)})

    def test_30_guests_can_still_add_songs_after_the_search_limit(self):
        """Cached songs, suggestions and links aren't held back by the strict limit"""
        add = lambda client, name, **song: client.post(self.path, json={"username": name, **song})
        for n in range(40):
            self.assert_response_success(add(self.app, "host", title=f"Hit {n}"), 201)
        response = add(self.app, "host", title="One search too many")
        self.assertIn("link still works", self.assert_response_error(response, 429)["error"])
        self.assertEqual(self.youtube.call_count, 40)

        suggestion = self.app.get("/api/songs/suggestions?q=hit").get_json()["data"][0]
        songs = [{"title": "HIT 3"}, suggestion, {"video_url": "https://youtu.be/dQw4w9WgXcQ"}]
        codes = self.everyone(lambda n, client: add(client, f"guest{n}", **songs[n % 3]).status_code)
        self.assertEqual(codes, [201] * GUESTS)
        self.assertEqual(len(self.queue()), 40 + GUESTS)

    def test_searches_are_also_limited_per_hour(self):
        for n in range(60):
            security._windows.pop(("search-burst", "127.0.0.1"), None)  # as if two minutes passed
            self.app.post(self.path, json={"username": "host", "title": f"Hit {n}"})
        security._windows.pop(("search-burst", "127.0.0.1"), None)
        response = self.app.post(self.path, json={"username": "host", "title": "Hit 60"})
        self.assert_response_error(response, 429)
        self.assertEqual(self.youtube.call_count, 60)


if __name__ == "__main__":
    import unittest
    unittest.main()
