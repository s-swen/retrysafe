from copy import deepcopy
import hashlib
import json
import threading
from collections.abc import Iterable

from models import ServiceError


class IssueService:
    def __init__(self, members: dict[str, Iterable[str]]):
        self.members = {project: set(users) for project, users in members.items()}
        self.users = set().union(*self.members.values())
        self._lock = threading.RLock()
        self.idempotency: dict[tuple[str, str, str], tuple[str, int]] = {}
        self.project_issues: dict[str, dict[int, dict]] = {
            project: {} for project in self.members
        }
        self._next_id = 1

    def _validate_member(self, user: str, project: str) -> None:
        if not isinstance(user, str) or not user.strip():
            raise ServiceError(401, "unauthorized")
        members = self.members.get(project)
        if members is None or user not in members:
            raise ServiceError(404, "project_not_found")

    def _validate_create(
        self, payload: dict, key: str | None
    ) -> tuple[str, str, str | None]:
        if not isinstance(payload, dict):
            raise ServiceError(400, "invalid_input")
        if "title" not in payload:
            raise ServiceError(400, "invalid_input")
        if not set(payload) <= {"title", "description"}:
            raise ServiceError(400, "invalid_input")

        title = payload["title"]
        if not isinstance(title, str):
            raise ServiceError(400, "invalid_input")
        title = title.strip()
        if not 1 <= len(title) <= 120:
            raise ServiceError(400, "invalid_input")

        description = payload.get("description", "")
        if not isinstance(description, str) or len(description) > 2000:
            raise ServiceError(400, "invalid_input")

        if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 64):
            raise ServiceError(400, "invalid_input")

        return title, description, key

    def _hash_payload(self, title: str, description: str) -> str:
        canonical = json.dumps({"title": title, "description": description}, sort_keys=True)
        return hashlib.md5(canonical.encode("utf-8")).hexdigest()

    def create(
        self, user: str, project: str, payload: dict, key: str | None = None
    ) -> tuple[int, dict]:
        self._validate_member(user, project)
        title, description, key = self._validate_create(payload, key)

        with self._lock:
            if key is not None:
                scope = (user, project, key)
                payload_hash = self._hash_payload(title, description)
                if scope in self.idempotency:
                    stored_hash, issue_id = self.idempotency[scope]
                    if stored_hash != payload_hash:
                        raise ServiceError(409, "idempotency_conflict")
                    return 200, deepcopy(self.project_issues[project][issue_id])

            issue_id = self._next_id
            self._next_id += 1
            issue = {
                "id": issue_id,
                "project": project,
                "creator": user,
                "title": title,
                "description": description,
                "status": "open",
                "version": 1,
            }
            self.project_issues[project][issue_id] = issue
            if key is not None:
                self.idempotency[scope] = (payload_hash, issue_id)
            return 201, deepcopy(issue)

    def get(self, user: str, project: str, issue_id: int) -> dict:
        self._validate_member(user, project)
        with self._lock:
            issue = self.project_issues[project].get(issue_id)
            if issue is None:
                raise ServiceError(404, "issue_not_found")
            return deepcopy(issue)

    def transition(
        self, user: str, project: str, issue_id: int, status: str, version: int
    ) -> dict:
        self._validate_member(user, project)
        with self._lock:
            issue = self.project_issues[project].get(issue_id)
            if issue is None:
                raise ServiceError(404, "issue_not_found")
            if status not in ("open", "closed"):
                raise ServiceError(400, "invalid_input")
            if type(version) is not int or version <= 0:
                raise ServiceError(400, "invalid_input")
            if issue["version"] != version:
                raise ServiceError(409, "version_conflict")
            if issue["status"] == status:
                return deepcopy(issue)
            issue["status"] = status
            issue["version"] += 1
            return deepcopy(issue)

    def list(
        self,
        user: str,
        project: str,
        status: str | None = None,
        after_id: int = 0,
        limit: int = 20,
    ) -> list[dict]:
        self._validate_member(user, project)
        if status not in (None, "open", "closed"):
            raise ServiceError(400, "invalid_input")
        if type(after_id) is not int or after_id < 0:
            raise ServiceError(400, "invalid_input")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ServiceError(400, "invalid_input")
        with self._lock:
            result = []
            for issue_id, issue in self.project_issues[project].items():
                if issue_id <= after_id:
                    continue
                if status is not None and issue["status"] != status:
                    continue
                result.append(deepcopy(issue))
                if len(result) == limit:
                    break
            return result
