"""Chabot の旧形式と v2 ジョブの検証。追加項目を含めた元の辞書を保持。"""

from datetime import datetime
from typing import cast

from ...model.explanation import WorkerJob

MAX_HISTORY_MESSAGES = 12
MAX_IMAGES_PER_POST = 2
MAX_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_MIME_TYPES = ("image/webp", "image/png", "image/jpeg")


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


def require_string(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} が不正です")
    return value


def _validate_post_content(post, name):
    images = _validate_images(post.get("images"), name + "画像")
    if images:
        _optional_string(post.get("body"), name + "本文")
    else:
        require_string(post.get("body"), name + "本文")


def _validate_v2_context(value):
    if value.get("kind") not in ("explanation", "followup"):
        raise ValueError("ジョブ種別が必要です")
    if value["kind"] == "followup":
        require_string(value.get("question"), "今回の質問")
    elif value.get("question") is not None:
        raise ValueError("解説ジョブには質問を指定できません")
    history = value.get("history")
    if not isinstance(history, list) or len(history) > MAX_HISTORY_MESSAGES:
        raise ValueError("履歴が不正です")
    for message in history:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            raise ValueError("履歴の役割が不正です")
        require_string(message.get("content"), "履歴本文")
    if not isinstance(value.get("truncation"), dict):
        raise ValueError("省略情報が不正です")


def parse_lease_expiry(timestamp: str) -> datetime:
    try:
        expires = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("リース期限が不正です") from error
    if expires.tzinfo is None:
        raise ValueError("リース期限にタイムゾーンがありません")
    return expires


def validate_job(value) -> WorkerJob:
    if not isinstance(value, dict):
        raise ValueError("ジョブの形式が不正です")
    for key in ("jobId", "leaseToken", "leaseExpiresAt"):
        require_string(value.get(key), key)
    for key in ("roomId", "postId"):
        if type(value.get(key)) is not int or value[key] <= 0:
            raise ValueError(f"{key} が不正です")
    target = value.get("targetPost")
    if not isinstance(target, dict) or target.get("id") != value["postId"]:
        raise ValueError("対象投稿が不正です")
    _validate_post_content(target, "対象投稿")
    parent = value.get("parentPost")
    if parent is not None:
        if not isinstance(parent, dict) or type(parent.get("id")) is not int or parent["id"] <= 0:
            raise ValueError("親投稿が不正です")
        _validate_post_content(parent, "親投稿")
    if "kind" in value and value["kind"] not in ("explanation", "followup"):
        raise ValueError("ジョブ種別が不正です")
    if "schemaVersion" in value and (type(value["schemaVersion"]) is not int or value["schemaVersion"] != 2):
        raise ValueError("未対応のジョブ形式です")
    if value.get("schemaVersion") == 2:
        _validate_v2_context(value)
    parse_lease_expiry(value["leaseExpiresAt"])
    return cast(WorkerJob, value)
