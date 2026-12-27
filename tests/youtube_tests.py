import requests

from base_tests import RICK_ROLL, BaseKaraokeTestCase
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


if __name__ == "__main__":
    import unittest
    unittest.main()
