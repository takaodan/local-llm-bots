from ..model.ollama import configured_num_ctx


def validate(payload, settings):
    if not isinstance(payload, dict) or payload.keys() != {"messages"}:
        raise ValueError("messages のみ指定可能です")
    messages = payload["messages"]
    if not isinstance(messages, list) or len(messages) % 2 != 1 or len(messages) > settings.history + 1:
        raise ValueError("履歴件数が不正です")

    # UTF-8のバイト数とテンプレート用の余白で保守的に見積もり
    budget = configured_num_ctx() - settings.predict - len(settings.system.encode()) - 256
    for index, message in enumerate(messages):
        role = "assistant" if index % 2 else "user"
        if not isinstance(message, dict) or message.keys() != {"role", "content"}:
            raise ValueError("メッセージ形式が不正です")
        text = message["content"]
        if message["role"] != role or not isinstance(text, str) or not text.strip():
            raise ValueError("発言者または本文が不正です")
        if len(text) > (settings.assistant_chars if role == "assistant" else settings.chars):
            raise ValueError("本文が長すぎます")
        budget -= len(text.encode()) + 32
    if budget < 0:
        raise ValueError("入力上限を超えます")
    return messages
