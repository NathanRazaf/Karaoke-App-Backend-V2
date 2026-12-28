from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from base_tests import BaseKaraokeTestCase, mongo


class StageTestCase(BaseKaraokeTestCase):
    """Play, the countdown, Now singing, Done, Remove and Undo"""

    def setUp(self):
        super().setUp()
        self.session_id = self.create_karaoke_session(1)
        self.headers = self.admin_headers(self.session_id)

    def add(self, name, title):
        response = self.app.post(f"/api/sessions/{self.session_id}/items", json={"username": name, "title": title})
        return self.assert_response_success(response, 201)["data"]["id"]

    def session(self):
        return self.assert_response_success(self.app.get(f"/api/sessions/{self.session_id}"))["data"]

    def host(self, method, item_id, action="", **options):
        return self.app.open(f"/api/sessions/{self.session_id}/items/{item_id}{action}", method=method,
                             headers=self.headers, **options)

    def play(self, item_id):
        return self.host("PUT", item_id, "/now-singing")

    def cancel(self, item_id):
        return self.host("DELETE", item_id, "/now-singing")

    def done(self, item_id):
        return self.host("PUT", item_id, json={"is_completed": True})

    def five_seconds_later(self):
        mongo.db.karaoke.update_one({"_id": ObjectId(self.session_id)}, {"$set": {
            "starting.at": datetime.now(timezone.utc) - timedelta(milliseconds=1)}})

    def sing(self, item_id):
        self.assert_response_success(self.play(item_id))
        self.five_seconds_later()

    def stored(self):
        return mongo.db.karaoke.find_one({"_id": ObjectId(self.session_id)})

    def waiting(self, session=None):
        """Titles of the queue: neither sung nor being sung"""
        session = session or self.session()
        return [i["title"].removesuffix(" karaoke") for i in session["items"]
                if not i["is_completed"] and i["id"] != session["now_singing"]]

    def sung(self):
        return [i["id"] for i in self.session()["items"] if i["is_completed"]]

    def test_play_counts_down_from_5_and_then_the_song_is_now_singing(self):
        song = self.add("Ann", "A")
        session = self.assert_response_success(self.play(song))["session"]
        self.assertEqual((session["now_singing"], session["starting"]["id"]), (None, song))
        self.assertTrue(4 < session["starting"]["seconds"] <= 5)
        self.assertEqual(self.waiting(session), ["A"])
        starts_at = self.stored()["starting"]["at"]
        self.assertLess(abs(starts_at - datetime.now(timezone.utc) - timedelta(seconds=5)), timedelta(seconds=2))

        self.five_seconds_later()
        session = self.session()
        self.assertEqual((session["now_singing"], session["starting"]), (song, None))
        self.assertEqual(self.waiting(session), [])

    def test_play_finishes_with_the_hosts_page_closed(self):
        """After Play the host sends nothing more. Every way for a guest to read shows the new singer."""
        first, second = self.add("Ann", "A"), self.add("Bob", "B")
        self.sing(first)
        code = self.session()["access_code"]
        for path in (self.session_id, f"by-code/{code}", f"{self.session_id}/items"):
            with self.subTest(path=path):
                mongo.db.karaoke.update_one({"_id": ObjectId(self.session_id)}, {"$set": {
                    "now_singing": first, "items.$[].is_completed": False,
                    "starting": {"id": second, "at": datetime.now(timezone.utc) - timedelta(minutes=9)}}})
                items = self.app.get(f"/api/sessions/{path}").get_json()["data"]["items"]
                self.assertEqual({i["id"]: i["is_completed"] for i in items}, {first: True, second: False})
                self.assertEqual(self.stored()["now_singing"], second)

    def test_the_next_song_makes_the_previous_one_sung(self):
        first, second = self.add("Ann", "A"), self.add("Bob", "B")
        self.sing(first)
        self.assertEqual(self.sung(), [])
        self.assert_response_success(self.play(second))
        self.assertEqual((self.session()["now_singing"], self.sung()), (first, []))  # still singing
        self.five_seconds_later()
        self.assertEqual((self.session()["now_singing"], self.sung()), (second, [first]))

    def test_done_leaves_nobody_singing(self):
        first = self.add("Ann", "A")
        self.add("Bob", "B")
        self.sing(first)
        for _ in range(2):  # repeating it changes nothing
            session = self.assert_response_success(self.done(first))["session"]
            self.assertEqual((session["now_singing"], self.sung(), self.waiting()), (None, [first], ["B"]))

    def test_cancel_puts_everything_back(self):
        songs = [self.add(name, title) for name, title in (("Ann", "A"), ("Ann", "A2"), ("Bob", "B"), ("Cat", "C"))]
        self.sing(songs[0])
        before = self.session()
        # Also when the song isn't the first one, because the queue moved just before the click
        for item in before["items"][1:]:
            with self.subTest(song=item["title"]):
                self.assertEqual(self.waiting(self.play(item["id"]).get_json()["session"])[0] + " karaoke",
                                 item["title"])
                self.assert_response_success(self.cancel(item["id"]))
                self.assertEqual(self.session(), before)
        self.five_seconds_later_changes_nothing(before)

    def five_seconds_later_changes_nothing(self, before):
        self.assertIsNone(self.stored()["starting"])
        self.assertEqual(self.session(), before)

    def test_cancel_after_the_countdown_is_too_late(self):
        song = self.add("Ann", "A")
        self.sing(song)
        self.assertEqual(self.assert_response_success(self.cancel(song))["session"]["now_singing"], song)

    def test_double_play_starts_one_song_and_does_not_restart_the_countdown(self):
        first, second = self.add("Ann", "A"), self.add("Bob", "B")
        self.play(first)
        starts_at = self.stored()["starting"]["at"]
        self.assert_response_success(self.play(first))
        self.assertEqual(self.stored()["starting"]["at"], starts_at)
        self.five_seconds_later()
        # A second click that arrives late must not start the next one either
        session = self.assert_response_success(self.play(first))["session"]
        self.assertEqual((session["now_singing"], session["starting"]), (first, None))
        self.assertEqual(self.waiting(session), ["B"])
        self.sing(second)
        self.assertEqual(self.assert_response_error(self.play(first), 409)["code"], "already_sung")

    def test_two_hosts_at_the_same_moment_start_one_song(self):
        hosts = [self.headers, self.admin_headers(self.session_id)]
        for round_number in range(5):
            songs = [self.add(f"Ann{round_number}", "A"), self.add(f"Bob{round_number}", "B")]

            def press(n):
                return self.test_app.test_client().put(
                    f"/api/sessions/{self.session_id}/items/{songs[n % 2]}/now-singing", headers=hosts[n % 2])

            with ThreadPoolExecutor(6) as pool:
                responses = list(pool.map(press, range(6)))
            winner = self.stored()["starting"]["id"]
            for n, response in enumerate(responses):
                if songs[n % 2] == winner:
                    self.assert_response_success(response)
                else:
                    self.assertEqual(self.assert_response_error(response, 409)["code"], "already_starting")
            self.five_seconds_later()
            self.assertEqual(self.session()["now_singing"], winner)
            self.done(winner)
            for song in songs:
                self.done(song)

    def test_the_song_is_locked_during_the_countdown(self):
        ann = self.add("Ann", "A")
        self.sing(ann)
        self.done(ann)
        ann2 = self.add("Ann", "A2")
        self.play(ann2)
        self.add("Bob", "B")  # Bob hasn't sung yet, so without the lock he'd be next
        self.assertEqual(self.waiting(), ["A2", "B"])
        self.five_seconds_later()
        self.assertEqual((self.session()["now_singing"], self.waiting()), (ann2, ["B"]))

    def test_cancel_gives_the_place_back_to_who_is_first_by_now(self):
        ann = self.add("Ann", "A")
        self.sing(ann)
        self.done(ann)
        ann2 = self.add("Ann", "A2")
        self.play(ann2)
        self.add("Bob", "B")
        self.cancel(ann2)
        self.assertEqual(self.waiting(), ["B", "A2"])

    def test_the_song_being_sung_counts_as_a_turn(self):
        ann = self.add("Ann", "A")
        self.sing(ann)
        self.add("Ann", "A2")
        self.add("Bob", "B")
        self.assertEqual(self.waiting(), ["B", "A2"])
        self.add("Cat", "C")
        self.add("Bob", "B2")
        self.assertEqual(self.waiting(), ["B", "C", "B2", "A2"])
        self.done(ann)
        self.assertEqual(self.waiting(), ["B", "C", "B2", "A2"])  # the order doesn't jump when the song ends

    def test_songs_added_together_while_the_countdown_ends_are_all_kept(self):
        self.play(self.add("Ann", "A"))
        self.five_seconds_later()

        def add(n):
            return self.test_app.test_client().post(f"/api/sessions/{self.session_id}/items", json={
                "username": f"guest{n}", "title": f"Song {n}"}).status_code

        with ThreadPoolExecutor(12) as pool:
            self.assertEqual(list(pool.map(add, range(12))), [201] * 12)
        self.assertEqual(len(self.waiting()), 12)

    def test_removing_the_song_ends_its_countdown_or_its_turn(self):
        first, second = self.add("Ann", "A"), self.add("Bob", "B")
        self.sing(first)
        self.play(second)
        self.host("DELETE", second)
        self.assertEqual((self.session()["now_singing"], self.session()["starting"]), (first, None))
        self.host("DELETE", first)
        self.assertIsNone(self.session()["now_singing"])

    def test_undo_brings_back_the_same_song_singer_and_place(self):
        songs = [self.add(name, name) for name in ("Ann", "Bob", "Cat")]
        before = self.session()
        self.assertEqual(self.waiting(self.assert_response_success(self.host("DELETE", songs[1]))["session"]),
                         ["Ann", "Cat"])
        self.assertEqual(self.assert_response_error(self.host("DELETE", songs[1]), 404)["code"], "item_not_found")
        for _ in range(2):  # a repeated Undo brings it back once
            self.assert_response_success(self.host("POST", songs[1], "/undo-remove"))
            self.assertEqual(self.session(), before)
        self.assert_response_error(self.host("POST", str(ObjectId()), "/undo-remove"), 404)

    def test_restore_puts_a_sung_song_back_in_the_queue(self):
        song = self.add("Ann", "A")
        self.sing(song)
        self.done(song)
        self.assert_response_success(self.host("PUT", song, json={"is_completed": False}))
        self.assertEqual((self.session()["now_singing"], self.waiting()), (None, ["A"]))

    def test_sessions_from_before_this_version_still_work(self):
        song = self.add("Ann", "A")
        mongo.db.karaoke.update_one({"_id": ObjectId(self.session_id)}, {
            "$unset": {"now_singing": "", "starting": "", "removed": ""}})
        self.assertEqual((self.session()["now_singing"], self.session()["starting"]), (None, None))
        self.sing(song)
        self.assertEqual(self.session()["now_singing"], song)


if __name__ == "__main__":
    import unittest
    unittest.main()
