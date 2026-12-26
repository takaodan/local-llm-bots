"""解説の出力枠と画像を含む会話履歴の調整。"""

import re

from ..model.prompt_templates import HISTORY_NOTICE


# 実測(512x384で+90, 1280x720で+407)に対し安全側の見積もりを確保
IMAGE_TOKEN_BUDGET = 768


def output_limit(mode, body, think):
    if think:
        return 2048
    if mode == "followup":
        return 1024
    if mode not in ("explain", "general_topic"):
        return 550
    # 長文と分岐の多いコードでは、例外条件まで説明できる枠を確保
    if len(body) >= 1000 or len(re.findall(r"\b(?:if|elif|case|return)\b", body)) >= 4:
        return 1536
    return 1024


def estimate_message_tokens(message):
    # 日本語は1文字、その他はUTF-8バイト数にメッセージごとの余白を加算
    compact = re.sub(r"[ぁ-ゖァ-ヺ一-龯。、]", "x", message["content"])
    return len(compact.encode("utf-8")) + 16


def estimate_input_tokens(messages, image_count=0):
    return sum(map(estimate_message_tokens, messages)) + image_count * IMAGE_TOKEN_BUDGET


def add_user_instruction(messages, text):
    # 元投稿を含む単独のuserには末尾追記。独立した最新質問は末尾に保持
    content = messages[-1]["content"]
    if len(messages) == 2:
        content = content + "\n" + text
    else:
        content = text + "\n" + content
    last = dict(messages[-1], content=content)
    return [*messages[:-1], last]


def fit_context(messages, context, output, image_count=0, *, notice_included=False):
    remaining = context - output - 128 - estimate_input_tokens(messages, image_count)
    if remaining >= 0:
        return messages

    # 省略が必要な場合のみ、通知を含めた残予算で古い会話の組を削減
    annotated = messages
    if not notice_included:
        annotated = add_user_instruction(messages, HISTORY_NOTICE)
        remaining -= estimate_message_tokens(annotated[-1]) - estimate_message_tokens(messages[-1])
    history = messages[2:-1]
    while remaining < 0 and history:
        remaining += estimate_message_tokens(history.pop(0))
        if history and history[0]["role"] == "assistant":
            remaining += estimate_message_tokens(history.pop(0))
    if remaining < 0:
        raise ValueError("入力と出力の合計がコンテキスト上限を超えます")
    return [*messages[:2], *history, annotated[-1]]
