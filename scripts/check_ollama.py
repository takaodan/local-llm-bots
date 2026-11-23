import json
import time
import urllib.error
import urllib.request

payload = {
    "model": "gemma3:4b",
    "messages": [
        {"role": "user", "content": "日本語で短く自己紹介してください"}
    ],
    "stream": False,
    "options": {
        "num_ctx": 4096,
        "num_predict": 200,
    },
}

request = urllib.request.Request(
    "http://127.0.0.1:11434/api/chat",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)

started = time.monotonic()

try:
    with urllib.request.urlopen(request, timeout=120) as response:
        result = json.load(response)
except (urllib.error.URLError, TimeoutError) as error:
    raise SystemExit(f"Ollamaへの接続・生成に失敗しました: {error}")

print(result["message"]["content"])
print(f"\nリクエスト全体: {time.monotonic() - started:.2f}秒")

count = result.get("eval_count", 0)
duration = result.get("eval_duration", 0) / 1_000_000_000
if duration > 0:
    print(f"生成速度: {count / duration:.2f} tokens/s")
