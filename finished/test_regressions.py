import threading
import unittest

from models import ServiceError
from service import IssueService


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.service = IssueService({"demo": ["alice", "bob"]})
        _, self.issue = self.service.create("alice", "demo", {"title": "Bug"})
    def assertServiceError(self, expected_status, code, fn, *args, **kwargs):
        with self.assertRaises(ServiceError) as ctx:
            fn(*args, **kwargs) 
        self.assertEqual(ctx.exception.status, expected_status)
        self.assertEqual(ctx.exception.code, code)
        
    def test_members_can_read_and_update_each_others_issues(self):
        issue_id = self.issue["id"]
        self.assertEqual(self.service.get("bob", "demo", issue_id)["id"], issue_id)
        updated = self.service.transition("bob", "demo", issue_id, "closed", 1)
        self.assertEqual(updated["status"], "closed")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(
            self.service.get("alice", "demo", issue_id)["status"], "closed"
        )

    def test_non_members_cannot_create_read_list_or_update(self):
        issue_id = self.issue["id"]
        self.assertServiceError(
            404, "project_not_found", self.service.create, "carol", "demo", {"title": "X"}
        )
        self.assertServiceError(
            404, "project_not_found", self.service.get, "carol", "demo", issue_id
        )
        self.assertServiceError(
            404, "project_not_found", self.service.list, "carol", "demo"
        )
        self.assertServiceError(
            404,
            "project_not_found",
            self.service.transition,
            "carol",
            "demo",
            issue_id,
            "closed",
            1,
        )

    def test_missing_non_string_or_blank_user_gets_401(self):
        issue_id = self.issue["id"]
        for user in [None, "", "   ", 123]:
            with self.subTest(user=user):
                self.assertServiceError(
                    401, "unauthorized", self.service.create, user, "demo", {"title": "X"}
                )
                self.assertServiceError(
                    401, "unauthorized", self.service.get, user, "demo", issue_id
                )
                self.assertServiceError(
                    401, "unauthorized", self.service.list, user, "demo"
                )
                self.assertServiceError(
                    401,
                    "unauthorized",
                    self.service.transition,
                    user,
                    "demo",
                    issue_id,
                    "closed",
                    1,
                )

    def test_get_returns_detached_copy(self):
        issue_id = self.issue["id"]
        fetched = self.service.get("alice", "demo", issue_id)
        fetched["title"] = "Changed"
        fetched["status"] = "closed"
        again = self.service.get("alice", "demo", issue_id)
        self.assertEqual(again["title"], "Bug")
        self.assertEqual(again["status"], "open")

    def test_transition_returns_detached_snapshot(self):
        issue_id = self.issue["id"]
        snapshot = self.service.transition("alice", "demo", issue_id, "closed", 1)
        snapshot["title"] = "Changed"
        snapshot["status"] = "open"
        snapshot["version"] = 99
        stored = self.service.get("alice", "demo", issue_id)
        self.assertEqual(stored["title"], "Bug")
        self.assertEqual(stored["status"], "closed")
        self.assertEqual(stored["version"], 2)

    def test_same_status_with_wrong_version_is_409(self):
        issue_id = self.issue["id"]
        self.assertServiceError(
            409,
            "version_conflict",
            self.service.transition,
            "alice",
            "demo",
            issue_id,
            "open",
            2,
        )

    def test_invalid_transition_input_is_400(self):
        issue_id = self.issue["id"]
        for status, version in [
            ("open", 0),
            ("open", -1),
            ("open", True),
            ("archived", 1),
        ]:
            with self.subTest(status=status, version=version):
                self.assertServiceError(
                    400,
                    "invalid_input",
                    self.service.transition,
                    "alice",
                    "demo",
                    issue_id,
                    status,
                    version,
                )

    def test_concurrent_identical_transitions_update_status_once(self):
        issue_id = self.issue["id"]
        threads_count = 3
        barrier = threading.Barrier(threads_count)
        results = []
        errors = []

        def worker():
            barrier.wait()
            try:
                results.append(
                    self.service.transition("alice", "demo", issue_id, "closed", 1)
                )
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(threads_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), threads_count - 1)
        for exc in errors:
            self.assertIsInstance(exc, ServiceError)
            self.assertEqual(exc.status, 409)
            self.assertEqual(exc.code, "version_conflict")
        stored = self.service.get("alice", "demo", issue_id)
        self.assertEqual(stored["status"], "closed")
        self.assertEqual(stored["version"], 2)

    def test_invalid_list_input_is_400(self):
        for kwargs in [
            {"status": "archived"},
            {"after_id": True},
            {"after_id": -1},
            {"limit": True},
            {"limit": 0},
            {"limit": 101},
        ]:
            with self.subTest(**kwargs):
                self.assertServiceError(
                    400, "invalid_input", self.service.list, "alice", "demo", **kwargs
                )

    def test_list_returns_project_issues_after_cursor_in_id_order_limited(self):
        service = IssueService({"demo": ["alice"], "other": ["alice"]})
        service.create("alice", "demo", {"title": "A"})
        service.create("alice", "other", {"title": "B"})
        service.create("alice", "demo", {"title": "C"})
        service.create("alice", "demo", {"title": "D"})
        service.create("alice", "demo", {"title": "E"})
        result = service.list("alice", "demo", after_id=1, limit=2)
        self.assertEqual([issue["id"] for issue in result], [3, 4])
        for issue in result:
            self.assertEqual(issue["project"], "demo")

    def test_unknown_project_gets_404(self):
        issue_id = self.issue["id"]
        self.assertServiceError(
            404, "project_not_found", self.service.create, "alice", "nope", {"title": "X"}
        )
        self.assertServiceError(
            404, "project_not_found", self.service.get, "alice", "nope", issue_id
        )
        self.assertServiceError(
            404, "project_not_found", self.service.list, "alice", "nope"
        )
        self.assertServiceError(
            404,
            "project_not_found",
            self.service.transition,
            "alice",
            "nope",
            issue_id,
            "closed",
            1,
        )


class CreateValidationTests(unittest.TestCase):
    def setUp(self):
        self.service = IssueService({"demo": ["alice"]})

    def assertInvalid(self, payload, key=None):
        with self.assertRaises(ServiceError) as ctx:
            self.service.create("alice", "demo", payload, key)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.code, "invalid_input")

    def test_payload_must_be_dict(self):
        for payload in ["Bug", None, ["Bug"]]:
            with self.subTest(payload=payload):
                self.assertInvalid(payload)

    def test_empty_title_is_invalid(self):
        self.assertInvalid({"title": ""})
        self.assertInvalid({"title": "   "})

    def test_extra_fields_are_invalid(self):
        self.assertInvalid({"title": "Bug", "extra": 2})

    def test_title_must_be_string(self):
        self.assertInvalid({"title": 1})

    def test_title_length_bounds(self):
        self.assertInvalid({"title": "x" * 121})
        _, issue = self.service.create("alice", "demo", {"title": "x" * 120})
        self.assertEqual(issue["title"], "x" * 120)

    def test_title_is_stored_stripped(self):
        _, issue = self.service.create("alice", "demo", {"title": "  Fix login  "})
        self.assertEqual(issue["title"], "Fix login")

    def test_description_over_2000_is_invalid(self):
        self.assertInvalid({"title": "Bug", "description": "d" * 2001})

    def test_description_defaults_to_empty_string(self):
        _, issue = self.service.create("alice", "demo", {"title": "Bug"})
        self.assertEqual(issue["description"], "")

    def test_description_is_preserved_exactly(self):
        text = "  keep  spacing \n"
        _, issue = self.service.create(
            "alice", "demo", {"title": "Bug", "description": text}
        )
        self.assertEqual(issue["description"], text)

    def test_ids_start_at_1_and_increment_globally(self):
        service = IssueService({"demo": ["alice"], "other": ["alice"]})
        _, first = service.create("alice", "demo", {"title": "A"})
        _, second = service.create("alice", "other", {"title": "B"})
        _, third = service.create("alice", "demo", {"title": "C"})
        self.assertEqual(first["id"], 1)
        self.assertEqual(second["id"], 2)
        self.assertEqual(third["id"], 3)

    def test_create_returns_201_with_expected_shape(self):
        status, issue = self.service.create("alice", "demo", {"title": "Bug"})
        self.assertEqual(status, 201)
        self.assertEqual(
            set(issue.keys()),
            {"id", "project", "creator", "title", "description", "status", "version"},
        )
        self.assertEqual(issue["project"], "demo")
        self.assertEqual(issue["creator"], "alice")
        self.assertEqual(issue["title"], "Bug")
        self.assertEqual(issue["description"], "")
        self.assertEqual(issue["status"], "open")
        self.assertEqual(issue["version"], 1)

    def test_failed_create_does_not_consume_an_id(self):
        for payload in [{"title": ""}, {"title": 1}, "Bug"]:
            with self.subTest(payload=payload):
                with self.assertRaises(ServiceError):
                    self.service.create("alice", "demo", payload)
        _, issue = self.service.create("alice", "demo", {"title": "Bug"})
        self.assertEqual(issue["id"], 1)

    def test_key_none_creates_a_new_issue_each_time(self):
        _, first = self.service.create("alice", "demo", {"title": "Bug"}, None)
        _, second = self.service.create("alice", "demo", {"title": "Bug"}, None)
        self.assertNotEqual(first["id"], second["id"])

    def test_replay_with_same_key_returns_original_issue(self):
        status, original = self.service.create(
            "alice", "demo", {"title": "Bug", "description": "d"}, "k1"
        )
        replay_status, replay = self.service.create(
            "alice", "demo", {"title": "Bug", "description": "d"}, "k1"
        )
        self.assertEqual(status, 201)
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay, original)

    def test_reusing_key_with_different_payload_is_409(self):
        self.service.create("alice", "demo", {"title": "Bug"}, "k1")
        with self.assertRaises(ServiceError) as ctx:
            self.service.create("alice", "demo", {"title": "Other"}, "k1")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "idempotency_conflict")

    def test_same_key_is_scoped_to_user_and_project(self):
        service = IssueService({"demo": ["alice", "bob"], "other": ["alice"]})
        _, first = service.create("alice", "demo", {"title": "Bug"}, "k1")
        bob_status, bob = service.create("bob", "demo", {"title": "Bug"}, "k1")
        other_status, other = service.create("alice", "other", {"title": "Bug"}, "k1")
        self.assertEqual(bob_status, 201)
        self.assertEqual(other_status, 201)
        self.assertNotEqual(first["id"], bob["id"])
        self.assertNotEqual(first["id"], other["id"])

    def test_concurrent_identical_creates_yield_one_201_and_two_200s(self):
        threads_count = 3
        barrier = threading.Barrier(threads_count)
        results = []
        errors = []

        def worker():
            barrier.wait()
            try:
                results.append(
                    self.service.create("alice", "demo", {"title": "Bug"}, "k1")
                )
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(threads_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, [200, 200, 201])
        stored = self.service.list("alice", "demo")
        self.assertEqual(len(stored), 1)
        ids = {issue["id"] for _, issue in results}
        self.assertEqual(ids, {stored[0]["id"]})

    def test_key_must_be_string_of_1_to_64(self):
        self.assertInvalid({"title": "Bug"}, key="")
        self.assertInvalid({"title": "Bug"}, key="k" * 65)
        self.assertInvalid({"title": "Bug"}, key=123)


if __name__ == "__main__":
    unittest.main()
