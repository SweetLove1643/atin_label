"""Lightweight CVAT REST API client for direct CLI batch annotation."""

from __future__ import annotations

from typing import Any

import requests


class CvatClient:
    """Thin wrapper over CVAT REST API (/api/...) using requests.Session."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: int = 30,
        verify_ssl: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = int(timeout)
        self.verify_ssl = bool(verify_ssl)
        self.session = requests.Session()
        self.session.verify = self.verify_ssl

        if token:
            self.session.headers["Authorization"] = f"Token {token}"
        elif username and password:
            self.login(username, password)

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        resp = self.session.request(method, self._url(path), **kwargs)
        resp.raise_for_status()
        return resp

    def login(self, username: str, password: str) -> str:
        """Authenticate via /api/auth/login and configure Token header."""
        resp = self._request(
            "POST",
            "/api/auth/login",
            json={"username": username, "password": password},
        )
        data = resp.json()
        key = data.get("key")
        if key:
            self.session.headers["Authorization"] = f"Token {key}"
            return str(key)
        return ""

    def get_task(self, task_id: int) -> dict[str, Any]:
        return self._request("GET", f"/api/tasks/{int(task_id)}").json()

    def get_job(self, job_id: int) -> dict[str, Any]:
        return self._request("GET", f"/api/jobs/{int(job_id)}").json()

    def get_task_meta(self, task_id: int) -> dict[str, Any]:
        return self._request("GET", f"/api/tasks/{int(task_id)}/data/meta").json()

    def get_task_labels(self, task_id: int) -> dict[str, int]:
        """Fetch all labels for a task (paginated) and map label_name -> label_id."""
        labels: dict[str, int] = {}
        next_url: str | None = f"/api/labels?task_id={int(task_id)}&page_size=200"
        while next_url:
            if next_url.startswith("http"):
                resp = self.session.get(next_url, timeout=self.timeout)
                resp.raise_for_status()
            else:
                resp = self._request("GET", next_url)
            payload = resp.json()
            for item in payload.get("results", []):
                labels[str(item["name"])] = int(item["id"])
            next_url = payload.get("next")
        return labels

    def get_frame_bytes(
        self,
        task_id: int,
        frame_idx: int,
        quality: str = "original",
    ) -> bytes:
        resp = self._request(
            "GET",
            f"/api/tasks/{int(task_id)}/data",
            params={
                "type": "frame",
                "quality": quality,
                "number": int(frame_idx),
            },
        )
        return resp.content

    def upload_annotations(
        self,
        *,
        shapes: list[dict[str, Any]],
        task_id: int | None = None,
        job_id: int | None = None,
        action: str = "create",
    ) -> dict[str, Any]:
        """Append shapes to a CVAT Job or Task via PATCH /annotations?action=create."""
        if job_id is not None:
            path = f"/api/jobs/{int(job_id)}/annotations"
        elif task_id is not None:
            path = f"/api/tasks/{int(task_id)}/annotations"
        else:
            raise ValueError("Provide either task_id or job_id")

        payload = {
            "shapes": shapes,
            "tags": [],
            "tracks": [],
        }
        resp = self._request(
            "PATCH",
            path,
            params={"action": action},
            json=payload,
        )
        return resp.json() if resp.content else {}
