"""Chabot のジョブ取得、画像取得、結果送信。"""

from http.client import IncompleteRead
import json
from typing import Optional
import urllib.error
import urllib.parse
import urllib.request

from ...model.explanation import WorkerJob
from .validation import MAX_HISTORY_MESSAGES, MAX_IMAGE_BYTES, require_string, validate_job


class ApiError(Exception):
    """ワーカー向けAPIの通信・応答エラー。"""


class WorkerApi:
    def __init__(self, base_url, token, timeout=10):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("CHABOT_API_URL が不正です")
        self.base_url = base_url.rstrip("/")
        self.token = require_string(token, "WORKER_TOKEN")
        self.timeout = timeout

    def _post(self, path, payload):
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "X-Chabot-Request": "1",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                if response.status == 204:
                    return None
                if response.status not in (200, 201):
                    raise ApiError(f"API HTTP {response.status}")
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise ApiError(f"API HTTP {error.code}") from error
        except (OSError, IncompleteRead, json.JSONDecodeError) as error:
            raise ApiError("API通信またはJSON応答に失敗しました") from error

    def claim(self) -> Optional[WorkerJob]:
        value = self._post("/api/bot-worker/jobs/claim", {
            "schemaVersion": 2,
            "maxHistoryMessages": MAX_HISTORY_MESSAGES,
            "supportsImages": True,
        })
        return None if value is None else validate_job(value)

    def fetch_image(self, job_id, image_id, *, timeout=None):
        if timeout is None:
            timeout = self.timeout
        timeout = min(self.timeout, timeout)
        encoded_job_id = urllib.parse.quote(str(job_id), safe="")
        encoded_image_id = urllib.parse.quote(str(image_id), safe="")
        request = urllib.request.Request(
            f"{self.base_url}/api/bot-worker/jobs/{encoded_job_id}/images/{encoded_image_id}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-Chabot-Request": "1",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise ApiError(f"API HTTP {response.status}")
                data = response.read(MAX_IMAGE_BYTES + 1)
                if not data or len(data) > MAX_IMAGE_BYTES:
                    raise ApiError("画像サイズが不正です")
                return data
        except urllib.error.HTTPError as error:
            raise ApiError(f"API HTTP {error.code}") from error
        except (OSError, IncompleteRead) as error:
            raise ApiError("画像取得に失敗しました") from error

    def submit(self, job: WorkerJob, result):
        job_id = urllib.parse.quote(job["jobId"], safe="")
        self._post(f"/api/bot-worker/jobs/{job_id}/result", {
            "leaseToken": job["leaseToken"], **result,
        })
