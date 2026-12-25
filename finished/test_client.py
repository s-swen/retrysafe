import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from pathlib import Path
from service import IssueService
from models import ServiceError


class Cases(unittest.TestCase):
    """Visible behavior checks for issue-creation-api."""

    def error(self, expected_status, code, fn, *args, **kwargs):
        with self.assertRaises(ServiceError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(
            (ctx.exception.status, ctx.exception.code), (expected_status, code)
        )

    def test_create(self):
        """Saves a new open issue with a trimmed title and returns it on lookup."""
        service = IssueService({"demo": ["alice"]})
        status, row = service.create("alice", "demo", {"title": " Fix login "})
        self.assertEqual(
            (status, row["title"], row["status"]), (201, "Fix login", "open")
        )
        self.assertEqual(service.get("alice", "demo", row["id"]), row)

    def test_retry(self):
        """Returns the existing issue when a creation request repeats its idempotency key."""
        service = IssueService({"demo": ["alice"]})
        _, row = service.create("alice", "demo", {"title": "Bug"}, "retry-1")
        self.assertEqual(
            service.create("alice", "demo", {"title": "Bug"}, "retry-1"), (200, row)
        )

    def test_unauthorized(self):
        """Rejects issue creation without a user identity."""
        self.error(
            401,
            "unauthorized",
            IssueService({"demo": ["alice"]}).create,
            "",
            "demo",
            {"title": "Bug"},
        )


if __name__ == "__main__":
    unittest.main()