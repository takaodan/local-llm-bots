"""ジョブAPIへの通信と応答検証。"""

from datetime import datetime
import json
import urllib.error
import urllib.parse
import urllib.request

MAX_HISTORY_MESSAGES = 12


class ApiError(Exception):
    """ワーカー向けAPIの通信・応答エラー。"""


def _required_string(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} が不正です")
    return value


def validate_job(value):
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
    _required_string(target.get("body"), "対象投稿本文")
    parent = value.get("parentPost")
    if parent is not None:
        if not isinstance(parent, dict) or type(parent.get("id")) is not int or parent["id"] <= 0:
            raise ValueError("親投稿が不正です")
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
    return value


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
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise ApiError("API通信またはJSON応答に失敗しました") from error

    def claim(self):
        value = self._post("/api/bot-worker/jobs/claim", {
            "schemaVersion": 2,
            "maxHistoryMessages": MAX_HISTORY_MESSAGES,
        })
        return None if value is None else validate_job(value)

    def submit(self, job, result):
        job_id = urllib.parse.quote(job["jobId"], safe="")
        self._post(f"/api/bot-worker/jobs/{job_id}/result", {
            "leaseToken": job["leaseToken"], **result,
        })
