import requests

from base_tests import RICK_ROLL, BaseKaraokeTestCase, fake_youtube_without_searches, mongo
from utilities.youtube import extract_video_id

ID = "dQw4w9WgXcQ"


class YouTubeTestCase(BaseKaraokeTestCase):
    """Adding songs by link and by search"""

    def setUp(self):
        super().setUp()
        self.session_id = self.create_karaoke_session(1)

    def add(self, **song):
        return self.app.post(f"/api/sessions/{self.session_id}/items", json={"username": "Ann", **song})

    def called_endpoints(self):
        return [call.args[0].rsplit("/", 1)[1] for call in self.youtube.call_args_list]

    def test_links_that_are_accepted(self):
        for link in (
            f"https://www.youtube.com/watch?v={ID}",
            f"https://www.youtube.com/watch?app=desktop&v={ID}&list=PL123&index=2&t=42s",
            f"http://youtube.com/watch?v={ID}#t=10",
            f"https://m.youtube.com/watch?v={ID}",
            f"https://music.youtube.com/watch?v={ID}&si=abc_DEF",
            f"https://youtu.be/{ID}",
            f"https://youtu.be/{ID}?si=abc&t=5",
            f"https://www.youtube.com/shorts/{ID}?feature=share",
            f"https://www.youtube.com/live/{ID}",
            f"  youtu.be/{ID} ",
            f"HTTPS://WWW.YOUTUBE.COM/watch?v={ID}",
        ):
            with self.subTest(link=link):
                self.assertEqual(extract_video_id(link), ID)

    def test_links_that_are_rejected(self):
        for link in (
            "", "hello", "https://", "https://[bad", "https://www.youtube.com/", "https://youtu.be/",
            "https://www.youtube.com/watch", "https://www.youtube.com/watch?v=short",
            f"https://www.youtube.com/watch?v={ID}x", f"https://www.youtube.com/@channel/{ID}",
            f"https://www.youtube.com/playlist?list={ID}", f"https://evil.com/watch?v={ID}",
            f"https://youtube.com.evil.com/watch?v={ID}", f"https://notyoutube.com/watch?v={ID}",
            f"https://www.youtube.com@evil.com/watch?v={ID}", f"https://evil.com/?u=https://youtu.be/{ID}",
            f"ftp://youtube.com/watch?v={ID}", f"javascript:alert(1)//youtu.be/{ID}",
            f"http://169.254.169.254/watch?v={ID}", f"https://youtu.be/{ID[:-1]}\u00e9",
        ):
            with self.subTest(link=link):
                self.assertIsNone(extract_video_id(link))

    def test_pasted_link_uses_videos_list_and_needs_no_title(self):
        data = self.assert_response_success(self.add(video_url=f"https://youtu.be/{ID}?si=tracking"), 201)["data"]
        self.assertEqual(data["title"], RICK_ROLL)
        self.assertEqual(data["video_url"], f"https://www.youtube.com/watch?v={ID}")
        self.assertEqual(self.called_endpoints(), ["videos"])

    def test_pasted_url_is_never_fetched(self):
        for link in (f"https://music.youtube.com/watch?v={ID}&x=1", f"https://evil.com/watch?v={ID}"):
            self.add(video_url=link, title="Song")
        for call in self.youtube.call_args_list:
            self.assertTrue(call.args[0].startswith("https://www.googleapis.com/youtube/v3/"))
            self.assertNotIn("http", str(call.kwargs["params"]))

    def test_bad_or_missing_video_never_falls_back_to_search(self):
        self.assert_response_error(self.add(video_url="https://evil.com/x", title="Africa"), 400)
        self.assert_response_error(self.add(video_url="https://youtu.be/wrong_url__", title="Africa"), 404)
        self.assertNotIn("search", self.called_endpoints())

    def test_title_or_link_is_required(self):
        self.assert_response_error(self.add(artist="Toto"), 400)

    def test_unknown_session_costs_no_quota(self):
        self.session_id = "507f1f77bcf86cd799439011"
        self.assert_response_error(self.add(title="Africa"), 404)
        self.youtube.assert_not_called()

    def test_youtube_failure_is_reported_without_leaking_the_key(self):
        self.youtube.side_effect = requests.ConnectionError("https://www.googleapis.com/?key=test-key")
        with self.assertLogs("utilities.youtube", "WARNING") as logs:
            response = self.add(video_url=f"https://youtu.be/{ID}")
        self.assert_response_error(response, 503)
        self.assertNotIn("test-key", response.get_data(as_text=True) + str(logs.output))

    def suggest(self, text):
        response = self.app.get("/api/songs/suggestions", query_string={"q": text})
        return self.assert_response_success(response)["data"]

    def test_suggestions_match_loosely_and_never_call_youtube(self):
        self.add(title="D\u00e9j\u00e0 Vu", artist="Beyonc\u00e9")
        self.add(title="Don't Stop Believin'", artist="Journey")
        self.youtube.reset_mock()
        for text in ("deja", "BEYONCE deja vu", "d\u00e9j\u00e0 beyonc"):
            self.assertEqual([s["title"] for s in self.suggest(text)], ["D\u00e9j\u00e0 Vu Beyonc\u00e9 karaoke"], text)
        for text in ("dont stop", "don\u2019t stop", "journey believin"):
            self.assertEqual(len(self.suggest(text)), 1, text)
        for text in ("", "d", "abba", "deja abba", ".*", "$ne", "\x00", "(((", "ourney"):
            self.assertEqual(self.suggest(text), [], repr(text))
        self.youtube.assert_not_called()

    def test_suggestions_contain_only_song_details(self):
        self.app.post(f"/api/sessions/{self.session_id}/items", json={"username": "SecretSinger", "title": "Africa"})
        found = self.suggest("africa")
        self.assertEqual(len(found), 1)
        self.assertEqual(set(found[0]), {"title", "video_url", "duration"})
        # Not even stored: no singer, session or count that could leak later
        self.assertEqual(set(mongo.db.songs.find_one()), 
                         {"_id", "title", "video_url", "duration", "search", "expires_at"})
        self.assertNotIn("SecretSinger", str(list(mongo.db.songs.find())))
        self.assertEqual(self.suggest("SecretSinger") + self.suggest("Test Karaoke Session"), [])

    def test_unlisted_videos_and_renamed_songs_are_not_suggested(self):
        item = self.assert_response_success(self.add(video_url="https://youtu.be/unlisted_id"), 201)["data"]
        self.assertEqual(self.suggest("never gonna"), [])
        self.app.put(f"/api/sessions/{self.session_id}/items/{item['id']}", json={"title": "Private joke"},
                     headers=self.admin_headers(self.session_id))
        self.assertEqual(self.suggest("private joke"), [])

    def test_picking_a_suggestion_calls_youtube_at_most_once(self):
        self.add(video_url=f"https://youtu.be/{ID}")
        self.youtube.reset_mock()
        song = self.suggest("never gonna")[0]
        self.assertEqual(self.assert_response_success(self.add(**song), 201)["data"]["title"], RICK_ROLL)
        self.youtube.assert_not_called()

    def test_everything_but_new_searches_works_without_search_quota(self):
        self.assert_response_success(self.add(title="Africa", artist="Toto"), 201)
        self.youtube.side_effect = fake_youtube_without_searches

        with self.assertLogs("utilities.youtube", "WARNING"):
            error = self.assert_response_error(self.add(title="Dancing Queen"), 503)["error"]
        self.assertIn("daily limit", error)
        self.assertIn("pasting its YouTube link", error)

        self.assert_response_success(self.add(title="africa", artist="TOTO"), 201)  # cached
        suggestion = self.suggest("afri")[0]
        self.assert_response_success(self.add(**suggestion), 201)
        self.assert_response_success(self.add(video_url=f"https://youtu.be/{ID}"), 201)  # new video

    def test_other_403_errors_are_not_called_a_quota_problem(self):
        response = requests.Response()
        response.status_code = 403
        response._content = b'{"error": {"errors": [{"reason": "accessNotConfigured"}]}}'
        self.youtube.side_effect = None
        self.youtube.return_value = response
        with self.assertLogs("utilities.youtube", "WARNING"):
            error = self.assert_response_error(self.add(title="Dancing Queen"), 503)["error"]
        self.assertNotIn("daily limit", error)
        self.assertIn("link", error)


if __name__ == "__main__":
    import unittest
    unittest.main()
