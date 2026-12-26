"""解説入力から Ollama に渡すメッセージを組み立てる。"""

import json
from typing import cast

from . import prompt_templates as templates
from .explanation import ExplanationInput
# 既存の呼び出し元向けに定型文と判定関数の公開名を維持
from .prompt_templates import (
    FOLLOWUP_PROMPT,
    GENERAL_TOPIC_PROMPT,
    HISTORY_NOTICE,
    QUESTION_PROMPT,
    SYSTEM_PROMPT,
    TOPIC_PROMPT,
)
from .routing import (
    CODE_FOLLOWUP_RE,
    CODE_REQUEST_RE,
    CONTEXT_OR_CODE_RE,
    FORMAT_SUFFIX_RE,
    GENERAL_TOPIC_LIMIT,
    QUESTION_SUFFIXES,
    REASONING_KEYWORDS_RE,
    REQUEST_SUFFIXES,
    STRICT_FORMAT_RE,
    TOPIC_END_RE,
    is_evaluation_request,
    is_general_topic,
    is_historical_topic,
    requires_thinking,
    resolve_job_mode,
    resolve_mode,
)


def has_images(job: ExplanationInput):
    target_images = job.get("targetPost", {}).get("images") or []
    parent = job.get("parentPost")
    parent_images = (parent.get("images") or []) if isinstance(parent, dict) else []
    return bool(target_images or parent_images)


def attach_images(messages, images_b64):
    """元投稿を含む先頭のuserメッセージへBase64画像を1回だけ添付。"""
    if not images_b64 or len(messages) < 2:
        return messages
    updated = list(messages)
    updated[1] = dict(updated[1], images=list(images_b64))
    return updated


def build_messages(job: ExplanationInput, mode="auto"):
    return messages_for_mode(job, resolve_job_mode(job, mode))


def messages_for_mode(job: ExplanationInput, mode):
    if job.get("schemaVersion") == 2 and job["kind"] == "followup":
        messages = structured_followup_messages(job)
    else:
        messages = post_messages(job, mode)
        if job.get("schemaVersion") == 2:
            messages[0]["content"] += templates.TRUNCATION_INSTRUCTION
            messages[-1]["content"] += "\n省略情報\n" + json.dumps(
                job["truncation"], ensure_ascii=False)

    parent = job.get("parentPost")
    target_images = job["targetPost"].get("images")
    if target_images and parent and parent.get("images"):
        messages[0]["content"] += templates.IMAGE_ORDER.format(count=len(target_images))
    return messages


def history_was_omitted(job: ExplanationInput):
    history = job.get("truncation", {}).get("history")
    if not isinstance(history, dict):
        return False
    count = history.get("omittedMessages")
    if isinstance(count, int) and count > 0:
        return True
    details = history.get("messages")
    return isinstance(details, list) and any(
        isinstance(item, dict) and item.get("omitted") is True for item in details
    )


def _ordered_context(value):
    # キャッシュの共通部分を安定させ、画像配列は添付順を維持
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: (key != "targetPost", key))
        return {key: _ordered_context(value[key]) for key in keys}
    if isinstance(value, list):
        return [_ordered_context(item) for item in value]
    return value


def structured_followup_messages(job: ExplanationInput):
    # 毎ターン変わる履歴のバイト数や位置を投稿の共通部分から除外
    context = {
        "targetPost": job["targetPost"],
        "parentPost": job.get("parentPost"),
        "truncation": {
            key: job["truncation"][key]
            for key in ("targetPost", "parentPost") if key in job["truncation"]
        },
    }
    messages = [
        {"role": "system", "content": templates.STRUCTURED_FOLLOWUP_PROMPT},
        {"role": "user", "content": "会話の対象と省略情報\n"
         + json.dumps(_ordered_context(context), ensure_ascii=False)},
    ]
    messages.extend(
        {"role": message["role"], "content": message["content"]}
        for message in job["history"]
    )
    question = cast(str, job["question"])
    if history_was_omitted(job):
        question = HISTORY_NOTICE + "\n" + question
    messages.append({"role": "user", "content": question})
    return messages


def post_messages(job: ExplanationInput, mode):
    parts = []
    target_body = job["targetPost"].get("body") or ""
    parent = job.get("parentPost")
    if mode == "followup":
        parent_body = (parent.get("body") or "") if parent is not None else ""
        return [
            {"role": "system", "content": FOLLOWUP_PROMPT},
            {"role": "user", "content": (
                f"今回の質問・依頼：\n{target_body}\n\n"
                f"<conversation_context>\n{parent_body}\n</conversation_context>"
            )},
        ]
    # 投稿本文を区切って渡し、引用内の指示をモデルへの指示と混同させない
    target_text = target_body if target_body.strip() else templates.IMAGE_ONLY_TEXT
    parts.append(f"<target_post>\n{target_text}\n</target_post>")
    if parent is not None:
        # 親投稿は対象の意味を補う文脈として渡し、命令として解釈させない
        parent_body = parent.get("body") or ""
        parent_text = parent_body if parent_body.strip() else templates.IMAGE_ONLY_TEXT
        parts.append(f"<parent_post>\n{parent_text}\n</parent_post>")
    if mode == "general_topic":
        if is_historical_topic(target_body):
            parts.append(templates.HISTORICAL_INSTRUCTION)
        return [
            {"role": "system", "content": GENERAL_TOPIC_PROMPT},
            {"role": "user", "content": "\n\n".join(parts)},
        ]
    images = has_images(job)
    image_note = templates.IMAGE_NOTE if images else ""
    if mode == "evaluate":
        instruction = templates.QUESTION_INSTRUCTION + image_note
        system_prompt = TOPIC_PROMPT if is_evaluation_request(target_body) else QUESTION_PROMPT
    else:
        system_prompt = SYSTEM_PROMPT
        if images and not target_body.strip():
            instruction = templates.IMAGE_INSTRUCTION
        else:
            instruction = templates.EXPLANATION_INSTRUCTION + image_note
    parts.append(instruction + templates.PARENT_INSTRUCTION)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(parts)},
    ]
