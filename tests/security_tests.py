import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bson import ObjectId

from base_tests import BaseKaraokeTestCase, mongo

PASSWORD = "test_password"  # used by create_karaoke_session

# Everything that changes data needs an admin token, except these.
GUEST_WRITES = {
    ("POST", "/api/sessions"),
    ("POST", "/api/sessions/<session_id>/login"),
    ("POST", "/api/sessions/<session_id>/items"),
}


class SecurityTestCase(BaseKaraokeTestCase):
    """Unauthorized requests are rejected and passwords never leave the server"""

    def setUp(self):
        super().setUp()
        self.session_id = self.create_karaoke_session(1)
        self.item_id = self.create_karaoke_item(self.session_id)

    def admin_requests(self):
        """Every admin endpoint, read from the app itself so new ones are covered too"""
        found = []
        for rule in self.test_app.url_map.iter_rules():
            for method in rule.methods & {"POST", "PUT", "PATCH", "DELETE"}:
                if (method, rule.rule) not in GUEST_WRITES:
                    path = rule.rule.replace("<session_id>", self.session_id).replace("<item_id>", self.item_id)
                    found.append((method, path))
        self.assertGreaterEqual(len(found), 6)
        return found

    def assert_all_rejected(self, headers):
        before = mongo.db.karaoke.find_one({"_id": ObjectId(self.session_id)})
        for method, path in self.admin_requests():
            with self.subTest(method=method, path=path):
                response = self.app.open(path, method=method, headers=headers,
                                         json={"title": "hacked", "is_completed": True})
                self.assert_response_error(response, 401)
        self.assertEqual(mongo.db.karaoke.find_one({"_id": ObjectId(self.session_id)}), before)

    def test_admin_actions_rejected_without_token(self):
        self.assert_all_rejected({})

    def test_admin_actions_rejected_with_made_up_token(self):
        self.admin_headers(self.session_id)  # a real admin is logged in
        self.assert_all_rejected({"Authorization": "Bearer made-up"})

    def test_admin_actions_rejected_with_password_or_stored_hash_as_token(self):
        self.admin_headers(self.session_id)
        stored = mongo.db.karaoke.find_one({"_id": ObjectId(self.session_id)})
        for value in (PASSWORD, stored["admin_password_hash"], stored["admin_tokens"][0]["hash"]):
            self.assert_all_rejected({"Authorization": f"Bearer {value}"})

    def test_admin_actions_rejected_with_token_of_another_session(self):
        self.assert_all_rejected(self.admin_headers(self.create_karaoke_session(2)))

    def test_admin_actions_rejected_with_expired_token(self):
        headers = self.admin_headers(self.session_id)
        mongo.db.karaoke.update_one({"_id": ObjectId(self.session_id)}, {"$set": {
            "admin_tokens.$[].expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        self.assert_all_rejected(headers)

    def test_admin_actions_accepted_with_valid_token(self):
        """Guards against the tests above passing because everything is rejected"""
        headers = self.admin_headers(self.session_id)
        # Deletions last, so the other requests still have something to act on
        for method, path in sorted(self.admin_requests(), key=lambda r: (r[0] == "DELETE", -len(r[1]))):
            with self.subTest(method=method, path=path):
                response = self.app.open(path, method=method, headers=headers, json={"title": "renamed"})
                self.assert_response_success(response)

    def test_guests_can_read_and_add_songs(self):
        for path in ("", "/items", f"/items/{self.item_id}"):
            self.assert_response_success(self.app.get(f"/api/sessions/{self.session_id}{path}"))
        self.create_karaoke_item(self.session_id, username="another_guest")

    def test_sessions_cannot_be_listed(self):
        self.assertEqual(self.app.get("/api/sessions").status_code, 405)

    def test_password_never_appears_in_any_response(self):
        bodies = []
        self.test_app.after_request_funcs.setdefault(None, []).append(
            lambda response: bodies.append(response.get_data(as_text=True)) or response)
        self.addCleanup(self.test_app.after_request_funcs[None].pop)

        session_id = self.create_karaoke_session(3)
        item_id = self.create_karaoke_item(session_id)
        code = self.app.get(f"/api/sessions/{session_id}").get_json()["data"]["access_code"]
        self.app.get(f"/api/sessions/by-code/{code}")
        self.app.get(f"/api/sessions/{session_id}/items")
        self.app.get(f"/api/sessions/{session_id}/items/{item_id}")
        self.app.post(f"/api/sessions/{session_id}/login", json={"password": "wrong"})
        self.app.post("/api/sessions", json={"title": "Copy", "admin_password": PASSWORD, "access_code": code})
        headers = self.admin_headers(session_id)
        stored = mongo.db.karaoke.find_one({"_id": ObjectId(session_id)})
        self.app.put(f"/api/sessions/{session_id}", json={"title": "New"}, headers=headers)
        self.app.put(f"/api/sessions/{session_id}/items/{item_id}", json={"title": "New"}, headers=headers)
        self.app.patch(f"/api/sessions/{session_id}/items/{item_id}/toggle", headers=headers)
        self.app.post(f"/api/sessions/{session_id}/reorder", headers=headers)
        self.app.get(f"/api/sessions/{session_id}")
        self.app.delete(f"/api/sessions/{session_id}/items/{item_id}", headers=headers)
        self.app.delete(f"/api/sessions/{session_id}", headers=headers)

        self.assertEqual(len(bodies), 16)
        for body in bodies:
            for secret in (PASSWORD, stored["admin_password_hash"], stored["admin_tokens"][0]["hash"],
                           "admin_password", "admin_tokens"):
                self.assertNotIn(secret, body)

    def test_password_and_token_are_only_stored_hashed(self):
        token = self.admin_headers(self.session_id)["Authorization"].removeprefix("Bearer ")
        stored = str(mongo.db.karaoke.find_one({"_id": ObjectId(self.session_id)}))
        self.assertNotIn(PASSWORD, stored)
        self.assertIn("$argon2id$v=19$m=19456,t=2,p=1$", stored)  # OWASP's minimum
        self.assertNotIn(token, stored)

    def test_wrong_password_is_rejected(self):
        for password in ("wrong", "x" * 1000, {"$ne": ""}, None):
            response = self.app.post(f"/api/sessions/{self.session_id}/login", json={"password": password})
            self.assertIn(response.status_code, (400, 401))
            self.assertNotIn("data", response.get_json())

    def test_logins_are_limited_per_ip(self):
        path = f"/api/sessions/{self.session_id}/login"
        for _ in range(5):
            self.assert_response_error(self.app.post(path, json={"password": "wrong"}), 401)
        # Even the right password has to wait
        response = self.app.post(path, json={"password": PASSWORD})
        self.assert_response_error(response, 429)
        self.assertGreater(int(response.headers["Retry-After"]), 0)

    def test_logins_are_limited_per_session_when_ips_change(self):
        for i in range(51):
            # Changing the ID's letter case must not give a fresh allowance
            session_id = self.session_id.upper() if i % 2 else self.session_id
            response = self.app.post(f"/api/sessions/{session_id}/login", json={},
                                     environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
            self.assertEqual(response.status_code, 400 if i < 50 else 429)

    def test_forged_ip_header_is_ignored_outside_render(self):
        for i in range(6):
            response = self.app.post(f"/api/sessions/{self.session_id}/login", json={"password": "wrong"},
                                     headers={"True-Client-IP": f"10.0.0.{i}", "X-Forwarded-For": f"10.0.0.{i}"})
        self.assert_response_error(response, 429)

    def test_on_render_only_true_client_ip_counts(self):
        def log_in(address, i):
            return self.app.post(f"/api/sessions/{self.session_id}/login", json={"password": "wrong"}, headers={
                "True-Client-IP": address, "X-Forwarded-For": f"10.0.0.{i}", "X-Real-IP": f"10.0.0.{i}"})

        with patch.dict(os.environ, {"RENDER": "true"}):
            for i in range(5):
                self.assert_response_error(log_in("203.0.113.1", i), 401)
            self.assert_response_error(log_in("203.0.113.1", 9), 429)
            self.assert_response_error(log_in("203.0.113.2", 9), 401)

    def test_session_creation_is_limited_per_ip(self):
        for i in range(2, 11):  # setUp already created one
            self.create_karaoke_session(i)
        body = {"title": "One too many", "admin_password": PASSWORD}
        self.assert_response_error(self.app.post("/api/sessions", json=body), 429)
        other = self.app.post("/api/sessions", json=body, environ_base={"REMOTE_ADDR": "10.0.0.1"})
        self.assert_response_success(other, 201)

    def test_song_submissions_have_a_loose_limit(self):
        path = f"/api/sessions/{self.session_id}/items"
        for _ in range(119):  # setUp already added one
            self.assert_response_error(self.app.post(path, json={"username": "x"}), 400)
        self.assert_response_error(self.app.post(path, json={"username": "x"}), 429)

    def look_up(self, code, address="127.0.0.1"):
        return self.app.get(f"/api/sessions/by-code/{code}", environ_base={"REMOTE_ADDR": address})

    def session_code(self):
        return self.app.get(f"/api/sessions/{self.session_id}").get_json()["data"]["access_code"]

    def test_guessing_codes_is_stopped(self):
        code = self.session_code()
        wrong = "102938" if code != "102938" else "102939"
        for _ in range(40):
            self.assert_response_error(self.look_up(wrong), 404)
        # From here a guesser can't tell right from wrong
        self.assert_response_error(self.look_up(wrong), 429)
        self.assert_response_error(self.look_up(code), 429)
        # Guests who are already in carry on, and other addresses aren't affected
        self.assert_response_success(self.app.get(f"/api/sessions/{self.session_id}"))
        self.create_karaoke_item(self.session_id)
        self.assert_response_success(self.look_up(code, "10.0.0.1"))

    def test_a_room_with_typos_can_still_join(self):
        code = self.session_code()
        wrong = "102938" if code != "102938" else "102939"
        for _ in range(30):  # every guest mistypes once, then joins and reloads the page twice
            self.assert_response_error(self.look_up(wrong), 404)
            for _ in range(3):
                self.assert_response_success(self.look_up(code))

    def test_ipv6_addresses_of_one_connection_count_as_one(self):
        wrong = "102938" if self.session_code() != "102938" else "102939"
        for i in range(40):
            self.look_up(wrong, f"2001:db8:1:2::{i:x}")
        self.assert_response_error(self.look_up(wrong, "2001:db8:1:2:ffff::1"), 429)
        self.assert_response_error(self.look_up(wrong, "2001:db8:1:3::1"), 404)

    def test_easy_codes_are_refused(self):
        for code in ("000000", "121212", "123123", "123456", "567890", "654321"):
            response = self.app.post("/api/sessions", json={
                "title": "Easy", "admin_password": PASSWORD, "access_code": code})
            self.assertIn("too easy", self.assert_response_error(response, 400)["error"])
        response = self.app.post("/api/sessions", json={
            "title": "Fine", "admin_password": PASSWORD, "access_code": "482913"})
        self.assert_response_success(response, 201)

    def test_generated_codes_are_six_digits(self):
        self.assertRegex(self.session_code(), r"^[0-9]{6}$")


if __name__ == "__main__":
    import unittest
    unittest.main()
