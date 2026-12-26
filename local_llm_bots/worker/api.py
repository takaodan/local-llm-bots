"""ジョブAPIへの通信と応答検証。"""

from datetime import datetime
from http.client import IncompleteRead
import json
from typing import Optional, cast
import urllib.error
import urllib.parse
import urllib.request

from ..model.explanation import WorkerJob

MAX_HISTORY_MESSAGES = 12
MAX_IMAGES_PER_POST = 2
MAX_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_MIME_TYPES = ("image/webp", "image/png", "image/jpeg")


class ApiError(Exception):
    """ワーカー向けAPIの通信・応答エラー。"""


def _optional_string(value, name):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} が不正です")
    return value


def _validate_images(images, name):
    if images is None:
        return []
    if not isinstance(images, list) or len(images) > MAX_IMAGES_PER_POST:
        raise ValueError(f"{name} が不正です")
    for image in images:
        if not isinstance(image, dict):
            raise ValueError(f"{name} が不正です")
        image_id = image.get("id")
        valid_int = type(image_id) is int and image_id > 0
        valid_str = isinstance(image_id, str) and bool(image_id.strip())
        if not (valid_int or valid_str):
            raise ValueError(f"{name} が不正です")
        mime_type = image.get("mimeType")
        if mime_type is not None and mime_type not in ALLOWED_IMAGE_MIME_TYPES:
            raise ValueError(f"{name} の形式が不正です")
        for field in ("width", "height", "sizeBytes"):
            if image.get(field) is not None and (type(image[field]) is not int or image[field] <= 0):
                raise ValueError(f"{name} が不正です")
        if image.get("sizeBytes") is not None and image["sizeBytes"] > MAX_IMAGE_BYTES:
            raise ValueError(f"{name} が大きすぎます")
    return images


def _required_string(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} が不正です")
    return value


def validate_job(value) -> WorkerJob:
    if not isinstance(value, dict):
        raise ValueError("ジョブの形式が不正です")
    for key in ("jobId", "leaseToken", "leaseExpiresAt"):
        _required_string(value.get(key), key)
    for key in ("roomId", "postId"):
        if type(value.get(key)) is not int or value[key] <= 0:
            raise ValueError(f"{key} が不正です")
    target = value.get("targetPost")
    if not isinstance(target, dict) or target.get("id") != value["postId"]:
        raise ValueError("対象投稿が不正です")
    target_images = _validate_images(target.get("images"), "対象投稿画像")
    if target_images:
        _optional_string(target.get("body"), "対象投稿本文")
    else:
        _required_string(target.get("body"), "対象投稿本文")
    parent = value.get("parentPost")
    if parent is not None:
        if not isinstance(parent, dict) or type(parent.get("id")) is not int or parent["id"] <= 0:
            raise ValueError("親投稿が不正です")
        parent_images = _validate_images(parent.get("images"), "親投稿画像")
        if parent_images:
            _optional_string(parent.get("body"), "親投稿本文")
        else:
            _required_string(parent.get("body"), "親投稿本文")
    if "kind" in value and value["kind"] not in ("explanation", "followup"):
        raise ValueError("ジョブ種別が不正です")
    if "schemaVersion" in value and (type(value["schemaVersion"]) is not int or value["schemaVersion"] != 2):
        raise ValueError("未対応のジョブ形式です")
    if value.get("schemaVersion") == 2:
        if value.get("kind") not in ("explanation", "followup"):
            raise ValueError("ジョブ種別が必要です")
        if value["kind"] == "followup":
            _required_string(value.get("question"), "今回の質問")
        elif value.get("question") is not None:
            raise ValueError("解説ジョブには質問を指定できません")
        history = value.get("history")
        if not isinstance(history, list) or len(history) > MAX_HISTORY_MESSAGES:
            raise ValueError("履歴が不正です")
        for message in history:
            if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
                raise ValueError("履歴の役割が不正です")
            _required_string(message.get("content"), "履歴本文")
        if not isinstance(value.get("truncation"), dict):
            raise ValueError("省略情報が不正です")
    try:
        expires = datetime.fromisoformat(value["leaseExpiresAt"].replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("リース期限が不正です") from error
    if expires.tzinfo is None:
        raise ValueError("リース期限にタイムゾーンがありません")
    return cast(WorkerJob, value)


class WorkerApi:
    def __init__(self, base_url, token, timeout=10):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("CHABOT_API_URL が不正です")
        self.base_url = base_url.rstrip("/")
        self.token = _required_string(token, "WORKER_TOKEN")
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
