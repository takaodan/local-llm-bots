def build_messages(system, messages):
    """サーバーで読み込んだ人格を会話の先頭に固定。"""
    return [{"role": "system", "content": system}, *messages]
