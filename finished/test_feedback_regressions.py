import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from typing import cast

from server import create_server
from service import IssueService


class FeedbackRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service: IssueService = IssueService({"demo": ["alice", "bob"]})

    def test_transition_returns_404_before_validating_status_or_version(self) -> None:
        with self.assertRaises(Exception) as missing_issue:
            self.service.transition("alice", "demo", 999, "archived", True)

        self.assertEqual(getattr(missing_issue.exception, "status", None), 404)
        self.assertEqual(getattr(missing_issue.exception, "code", None), "issue_not_found")

        _, issue = self.service.create("alice", "demo", {"title": "Existing"})
        issue_id: int = cast(int, issue["id"])
        with self.assertRaises(Exception) as invalid_status:
            self.service.transition("alice", "demo", issue_id, "archived", 1)

        self.assertEqual(getattr(invalid_status.exception, "status", None), 400)
        self.assertEqual(getattr(invalid_status.exception, "code", None), "invalid_input")

    def test_create_authorization_precedes_invalid_payload_validation(self) -> None:
        with self.assertRaises(Exception) as error:
            self.service.create("carol", "demo", {}, "bad key")

        self.assertEqual(getattr(error.exception, "status", None), 404)
        self.assertEqual(getattr(error.exception, "code", None), "project_not_found")

    def test_idempotent_replay_returns_current_issue_state_after_transition(self) -> None:
        create_payload: dict[str, str] = {"title": "Retry me"}
        first_status, first_issue = self.service.create("alice", "demo", create_payload, "retry-1")
        issue_id: int = cast(int, first_issue["id"])
        self.service.transition("alice", "demo", issue_id, "closed", 1)

        replay_status, replayed_issue = self.service.create("alice", "demo", create_payload, "retry-1")

        self.assertEqual(first_status, 201)
        self.assertEqual(replay_status, 200)
        self.assertEqual(replayed_issue["id"], issue_id)
        self.assertEqual(replayed_issue["status"], "closed")
        self.assertEqual(replayed_issue["version"], 2)


class HttpTransportRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service: IssueService = IssueService({"demo": ["alice", "bob"]})
        self.server: ThreadingHTTPServer = create_server(self.service, host="127.0.0.1", port=0)
        self.server_thread: threading.Thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        host, port = cast(tuple[str, int], self.server.server_address[:2])
        self.host: str = host
        self.port: int = port

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)

    def request(
        self,
        method: str,
        target: str,
        body: object | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, object]:
        connection: HTTPConnection = HTTPConnection(self.host, self.port, timeout=2)
        headers: dict[str, str] = {"X-User-ID": "alice"}
        encoded_body: bytes | None = raw_body
        if body is not None:
            encoded_body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if encoded_body is not None:
            headers["Content-Length"] = str(len(encoded_body))

        connection.request(method, target, body=encoded_body, headers=headers)
        response = connection.getresponse()
        status: int = response.status
        response_body: bytes = response.read()
        connection.close()
        payload: object = json.loads(response_body) if response_body else {}
        return status, payload

    def test_http_create_get_and_repeated_list_queries(self) -> None:
        create_status, created_payload = self.request(
            "POST", "/projects/demo/issues", {"title": "HTTP issue"}
        )
        created: dict[str, object] = cast(dict[str, object], created_payload)
        issue_id: int = cast(int, created["id"])
        self.assertEqual(create_status, 201)

        get_status, fetched_payload = self.request(
            "GET", f"/projects/demo/issues/{issue_id}"
        )
        fetched: dict[str, object] = cast(dict[str, object], fetched_payload)
        self.assertEqual(get_status, 200)
        self.assertEqual(fetched["id"], issue_id)

        first_list_status, first_list = self.request("GET", "/projects/demo/issues?limit=10")
        second_list_status, second_list = self.request("GET", "/projects/demo/issues?limit=10")
        self.assertEqual(first_list_status, 200)
        self.assertEqual(second_list_status, 200)
        self.assertEqual(first_list, second_list)

    def test_http_rejects_malformed_json_and_unsupported_methods(self) -> None:
        malformed_status, malformed_payload = self.request(
            "POST", "/projects/demo/issues", raw_body=b'{"title":'
        )
        self.assertEqual(malformed_status, 400)
        self.assertEqual(malformed_payload, {"error": "invalid_json"})

        method_status, method_payload = self.request("DELETE", "/projects/demo/issues")
        self.assertEqual(method_status, 405)
        self.assertEqual(method_payload, {"error": "method_not_allowed"})


if __name__ == "__main__":
    unittest.main()
