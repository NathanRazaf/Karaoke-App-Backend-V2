from concurrent.futures import ThreadPoolExecutor

from bson import ObjectId

from base_tests import BaseKaraokeTestCase, mongo


class RetryTestCase(BaseKaraokeTestCase):
    """Pages repeat a request when its answer got lost. That must never do anything twice."""

    def together(self, path, body, times=8):
        """Send the same request several times at the same moment"""
        with ThreadPoolExecutor(times) as pool:
            responses = list(pool.map(lambda _: self.test_app.test_client().post(path, json=body), range(times)))
        return [self.assert_response_success(response, 201)["data"] for response in responses]

    def test_repeated_session_is_created_once(self):
        for extra in ({}, {"access_code": "482913"}):
            with self.subTest(extra=extra):
                mongo.db.karaoke.delete_many({})
                body = {"id": str(ObjectId()), "title": "Party", "admin_password": "secret", **extra}
                first = self.assert_response_success(self.app.post("/api/sessions", json=body), 201)["data"]
                again = self.assert_response_success(self.app.post("/api/sessions", json=body), 201)["data"]
                self.assertEqual((first["id"], first["access_code"]), (body["id"], again["access_code"]))
                self.assertEqual(mongo.db.karaoke.count_documents({}), 1)

    def test_simultaneous_retries_create_one_session(self):
        mongo.db.karaoke.create_index("access_code", unique=True)
        for extra in ({}, {"access_code": "482913"}):
            with self.subTest(extra=extra):
                mongo.db.karaoke.delete_many({})
                body = {"id": str(ObjectId()), "title": "Party", "admin_password": "secret", **extra}
                self.assertEqual(len({s["access_code"] for s in self.together("/api/sessions", body, 4)}), 1)
                self.assertEqual(mongo.db.karaoke.count_documents({}), 1)

    def test_id_of_an_existing_session_cannot_overwrite_it(self):
        session_id = self.create_karaoke_session(1)
        before = mongo.db.karaoke.find_one()
        response = self.app.post("/api/sessions", json={"id": session_id, "title": "Mine", "admin_password": "other"})
        self.assertNotIn("password", response.get_data(as_text=True))
        self.assertEqual(mongo.db.karaoke.find_one(), before)

    def test_repeated_song_is_added_and_searched_once(self):
        path = f"/api/sessions/{self.create_karaoke_session(1)}/items"
        body = {"id": str(ObjectId()), "username": "Ann", "title": "Africa"}
        for _ in range(3):
            self.assertEqual(self.assert_response_success(self.app.post(path, json=body), 201)["data"]["id"], body["id"])
        self.assertEqual(self.youtube.call_count, 1)
        self.assertEqual(len(self.app.get(path).get_json()["data"]["items"]), 1)

    def test_simultaneous_retries_add_one_song(self):
        path = f"/api/sessions/{self.create_karaoke_session(1)}/items"
        self.together(path, {"id": str(ObjectId()), "username": "Ann", "title": "Africa"})
        self.assertEqual(len(self.app.get(path).get_json()["data"]["items"]), 1)

    def test_same_song_can_still_be_added_twice_on_purpose(self):
        path = f"/api/sessions/{self.create_karaoke_session(1)}/items"
        for _ in range(2):
            self.app.post(path, json={"id": str(ObjectId()), "username": "Ann", "title": "Africa"})
        self.assertEqual(len(self.app.get(path).get_json()["data"]["items"]), 2)

    def test_repeating_complete_does_not_undo_it(self):
        session_id = self.create_karaoke_session(1)
        path = f"/api/sessions/{session_id}/items/{self.create_karaoke_item(session_id)}"
        headers = self.admin_headers(session_id)
        for _ in range(2):
            response = self.app.put(path, json={"is_completed": True}, headers=headers)
            self.assertTrue(self.assert_response_success(response)["data"]["is_completed"])

    def test_bad_ids_are_rejected(self):
        session_id = self.create_karaoke_session(1)
        for bad in ("x", "", 5, {"$ne": None}):
            self.assert_response_error(self.app.post("/api/sessions", json={
                "id": bad, "title": "Party", "admin_password": "secret"}), 400)
            self.assert_response_error(self.app.post(f"/api/sessions/{session_id}/items", json={
                "id": bad, "username": "Ann", "title": "Africa"}), 400)


if __name__ == "__main__":
    import unittest
    unittest.main()
