from unittest.mock import patch

import requests
from bson import ObjectId

from base_tests import RICK_ROLL, BaseKaraokeTestCase, fake_youtube, fake_youtube_without_searches, mongo
from utilities.youtube import _seconds

ANN, BOB = "a" * 32, "b" * 32


class PageTestCase(BaseKaraokeTestCase):
    """What the redesigned pages need: hosting at once, guest IDs, a list of results and error codes"""

    def setUp(self):
        super().setUp()
        self.session_id = self.create_karaoke_session(1)
        self.path = f"/api/sessions/{self.session_id}"

    def create(self, **body):
        return self.app.post("/api/sessions", json={"title": "Party", "admin_password": "secret", **body})

    def called(self):
        return [call.args[0].rsplit("/", 1)[1] for call in self.youtube.call_args_list]

    def error(self, response, status):
        return self.assert_response_error(response, status)["code"]

    # Hosting at once

    def test_the_creator_is_the_host_at_once(self):
        data = self.assert_response_success(self.create(), 201)["data"]
        headers = {"Authorization": f"Bearer {data['admin_token']}"}
        renamed = self.app.put(f"/api/sessions/{data['id']}", json={"title": "New"}, headers=headers)
        self.assertEqual(self.assert_response_success(renamed)["data"]["title"], "New")
        self.assertIsNotNone(data["admin_token_expires_at"])

    def test_a_repeated_creation_also_makes_a_host(self):
        body = {"id": str(ObjectId())}
        first, again = (self.create(**body).get_json()["data"] for _ in range(2))
        self.assertEqual(first["access_code"], again["access_code"])
        for data in (first, again):
            headers = {"Authorization": f"Bearer {data['admin_token']}"}
            self.assert_response_success(self.app.put(f"/api/sessions/{data['id']}", json={"title": "N"},
                                                      headers=headers))

    def test_a_guest_cannot_become_host_by_repeating_the_creation(self):
        """Guests know the session's ID"""
        for password in ("wrong", "x" * 50):
            data = self.create(id=self.session_id, admin_password=password).get_json()["data"]
            self.assertNotIn("admin_token", data)

    def test_guessing_the_password_that_way_shares_the_login_limit(self):
        for n in range(50):
            self.app.post("/api/sessions", json={"id": self.session_id, "title": "x", "admin_password": "wrong"},
                          environ_base={"REMOTE_ADDR": f"10.0.0.{n}"})
        data = self.create(id=self.session_id, admin_password="test_password").get_json()["data"]
        self.assertNotIn("admin_token", data)

    # Guest IDs

    def test_songs_are_marked_as_mine_only_for_the_browser_that_added_them(self):
        def ids(guest, path=""):
            answer = self.app.get(self.path + path, headers={"X-Guest-Id": guest} if guest else {})
            return [i["username"] for i in answer.get_json()["data"]["items"] if i.get("mine")]

        for guest, name in ((ANN, "Sam"), (BOB, "Sam"), (ANN, "Sam 2")):  # names aren't unique
            added = self.app.post(self.path + "/items", json={"username": name, "title": name},
                                  headers={"X-Guest-Id": guest})
            self.assertTrue(self.assert_response_success(added, 201)["data"]["mine"])
        for path in ("", "/items"):
            self.assertEqual(sorted(ids(ANN, path)), ["Sam", "Sam 2"])
            self.assertEqual(ids(BOB, path), ["Sam"])
            for other in (None, "c" * 32, "", "x", ANN[:-1], '{"$ne": 1}'):
                self.assertEqual(ids(other, path), [])

    def test_guest_ids_never_leave_the_server_and_give_no_rights(self):
        bodies = []
        self.test_app.after_request_funcs.setdefault(None, []).append(
            lambda response: bodies.append(response.get_data(as_text=True)) or response)
        self.addCleanup(self.test_app.after_request_funcs[None].pop)

        guest, host = {"X-Guest-Id": ANN}, {**self.admin_headers(self.session_id), "X-Guest-Id": BOB}
        song = {"id": str(ObjectId()), "username": "Ann", "title": "Africa"}
        for headers in (guest, {"X-Guest-Id": BOB}):  # the second one repeats someone else's request
            self.app.post(self.path + "/items", json=song, headers=headers)
        self.assertEqual(mongo.db.karaoke.find_one()["items"][0]["guest_id"], ANN)
        item = f"{self.path}/items/{song['id']}"
        code = self.app.get(self.path, headers=guest).get_json()["data"]["access_code"]
        for path in (self.path, f"/api/sessions/by-code/{code}", self.path + "/items", item):
            for headers in ({}, guest, host):
                self.assert_response_success(self.app.get(path, headers=headers))
        for method, path in (("PUT", item + "/now-singing"), ("DELETE", item + "/now-singing"),
                             ("PATCH", item + "/toggle"), ("PUT", item), ("POST", self.path + "/reorder"),
                             ("PUT", self.path), ("DELETE", item), ("POST", item + "/undo-remove")):
            body = {"title": "Africa"}
            self.assertEqual(self.error(self.app.open(path, method=method, headers=guest, json=body), 401),
                             "login_required")
            self.assert_response_success(self.app.open(path, method=method, headers=host, json=body))
        # Undo keeps the song Ann's
        self.assertTrue(self.app.get(item, headers=guest).get_json()["data"]["mine"])

        self.assertGreater(len(bodies), 25)
        for body in bodies:
            for secret in (ANN, BOB, "guest_id", "removed"):
                self.assertNotIn(secret, body)

    # Searching

    def search(self, text):
        return self.app.get(self.path + "/search", query_string={"q": text})

    def test_five_results_cost_one_search_and_adding_one_costs_nothing(self):
        results = self.assert_response_success(self.search("Africa"))["data"]
        self.assertEqual(self.called(), ["search", "videos"])
        self.assertEqual(len({r["video_url"] for r in results}), 5)
        self.assertEqual(results[1], {"title": "Africa karaoke & version 2", "channel": "Channel 2", "duration": 213,
                                      "video_url": results[1]["video_url"]})

        self.assertEqual(self.assert_response_success(self.search(" AFRICA "))["data"], results)  # cached
        added = self.app.post(self.path + "/items", json={
            "username": "Ann", "video_url": results[3]["video_url"], "title": "A made-up title"})
        self.assertEqual(self.assert_response_success(added, 201)["data"]["title"], results[3]["title"])
        self.assertEqual(self.called(), ["search", "videos"])

        # Only the song that was added is suggested, with its duration
        suggestions = self.app.get("/api/songs/suggestions?q=africa").get_json()["data"]
        self.assertEqual(suggestions, [{k: results[3][k] for k in ("title", "video_url", "duration")}])

    def test_both_ways_to_search_share_the_cache(self):
        """The website from before the list of results adds the first one, by title"""
        old = self.app.post(self.path + "/items", json={"username": "Ann", "title": "Africa"}).get_json()["data"]
        self.assertEqual(self.called(), ["search"])
        results = self.search("africa").get_json()["data"]
        self.assertEqual(self.called(), ["search", "videos"])
        self.assertEqual((results[0]["video_url"], results[0]["duration"]), (old["video_url"], 213))

    def test_results_without_durations_are_better_than_none(self):
        def no_videos(url, params=None, timeout=None):
            if url.endswith("/videos"):
                raise requests.ConnectionError()
            return fake_youtube(url, params, timeout)

        self.youtube.side_effect = no_videos
        with self.assertLogs("utilities.youtube", "WARNING"):
            self.assertIsNone(self.search("Africa").get_json()["data"][0]["duration"])
        self.youtube.side_effect = fake_youtube
        self.assertEqual(self.search("Africa").get_json()["data"][0]["duration"], 213)
        self.assertEqual(self.called().count("search"), 1)

    def test_searching_and_links_need_a_session(self):
        for path in ("/search?q=Africa", "/video?url=https://youtu.be/dQw4w9WgXcQ"):
            response = self.app.get(f"/api/sessions/{ObjectId()}{path}")
            self.assertEqual(self.error(response, 404), "session_not_found")
        self.youtube.assert_not_called()

    def test_looking_at_a_link_and_adding_it_costs_one_call(self):
        look = lambda link: self.app.get(self.path + "/video", query_string={"url": link})
        link = "https://youtu.be/dQw4w9WgXcQ?si=x"
        self.assertEqual(self.assert_response_success(look(link))["data"], {
            "title": RICK_ROLL, "channel": "Sing King", "duration": 213,
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
        self.assertEqual(mongo.db.songs.count_documents({}), 0)  # only looked at, so not suggested
        self.app.post(self.path + "/items", json={"username": "Ann", "video_url": link})
        self.assertEqual((self.called(), mongo.db.songs.count_documents({})), (["videos"], 1))

        self.assert_response_success(look("https://youtu.be/unlisted_id"))
        self.app.post(self.path + "/items", json={"username": "Ann", "video_url": "https://youtu.be/unlisted_id"})
        self.assertEqual(mongo.db.songs.count_documents({}), 1)

        self.assertEqual(self.error(look("https://www.deezer.com/track/1"), 400), "link_invalid")
        self.assertEqual(self.error(look("https://youtu.be/wrong_url__"), 404), "video_not_found")

    def test_nothing_from_youtube_is_kept_longer_than_30_days(self):
        self.app.post(self.path + "/items", json={
            "username": "Ann", "video_url": self.search("Africa").get_json()["data"][0]["video_url"]})
        cached, song = mongo.db.youtube_cache.find_one(), mongo.db.songs.find_one()
        self.assertEqual((song["expires_at"] - cached["expires_at"]).days, 30 - 7)

    def test_durations(self):
        for text, seconds in {"PT2M28S": 148, "PT1H": 3600, "PT45S": 45, "P1DT1S": 86401, "P0D": None, "": None,
                              None: None, "?": None}.items():
            self.assertEqual(_seconds(text), seconds, text)

    # Error codes

    def test_error_codes(self):
        login = lambda password: self.app.post(self.path + "/login", json={"password": password})
        add = lambda **song: self.app.post(self.path + "/items", json=song)
        for expected, response in {
            ("title_required", 400): self.create(title=" "),
            ("password_required", 400): self.create(admin_password=""),
            ("code_too_easy", 400): self.create(access_code="123456"),
            ("code_invalid", 400): self.create(access_code="12"),
            ("session_not_found", 404): self.app.get(f"/api/sessions/by-code/102938"),
            ("invalid_id", 400): self.app.get("/api/sessions/nope"),
            ("wrong_password", 401): login("nope"),
            ("login_required", 401): self.app.delete(self.path),
            ("name_required", 400): add(title="Africa"),
            ("song_required", 400): add(username="Ann"),
            ("title_too_long", 400): self.search("x" * 201),
            ("video_not_found", 404): add(username="Ann", title="dfjsfhsfdfu"),
        }.items():
            with self.subTest(expected=expected):
                self.assertEqual(self.error(response, expected[1]), expected[0])
        self.assertEqual(self.search("dfjsfhsfdfu").get_json()["data"], [])
        code = self.app.get(self.path).get_json()["data"]["access_code"]
        self.assertEqual(self.error(self.create(access_code=code), 400), "code_taken")

    def test_broken_requests_are_the_senders_fault(self):
        for body in (b"{", b"[]", b'{"title": 5, "admin_password": ["x"]}', b""):
            response = self.app.post("/api/sessions", data=body, content_type="application/json")
            self.assert_response_error(response, 400)

    def test_limits_say_how_long_to_wait(self):
        for _ in range(40):
            self.app.get("/api/sessions/by-code/102938")
        error = self.assert_response_error(self.app.get("/api/sessions/by-code/102938"), 429)
        self.assertEqual(error["code"], "too_many_wrong_codes")
        self.assertTrue(590 < error["retry_after"] <= 600)

        for _ in range(5):
            self.app.post(self.path + "/login", json={"password": "wrong"})
        error = self.assert_response_error(self.app.post(self.path + "/login", json={"password": "wrong"}), 429)
        self.assertEqual(error["code"], "too_many_logins")

        for n in range(40):
            self.search(f"Song {n}")
        error = self.assert_response_error(self.search("One more"), 429)
        self.assertEqual(error["code"], "too_many_searches")

    def test_youtube_limits_have_their_own_codes(self):
        self.youtube.side_effect = fake_youtube_without_searches
        with self.assertLogs("utilities.youtube", "WARNING"):
            self.assertEqual(self.error(self.search("Africa"), 503), "search_quota")
        self.youtube.side_effect = lambda *a, **k: fake_youtube_without_searches("/search")
        with self.assertLogs("utilities.youtube", "WARNING"):
            response = self.app.get(self.path + "/video?url=https://youtu.be/dQw4w9WgXcQ")
            self.assertEqual(self.error(response, 503), "link_quota")

    def test_technical_details_are_logged_but_not_sent(self):
        from pymongo.errors import ServerSelectionTimeoutError
        with patch("utilities.stage.get_mongo", side_effect=ServerSelectionTimeoutError("secret-host:27017")), \
                self.assertLogs("utilities.answers", "ERROR"):
            response = self.app.get(self.path)
        self.assertEqual(self.error(response, 500), "server_error")
        self.assertNotIn("secret-host", response.get_data(as_text=True))


if __name__ == "__main__":
    import unittest
    unittest.main()
