"""共通の推論設定で Ollama の応答と速度を確認。"""

from pathlib import Path
import sys
import time
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_llm_bots.model.ollama import configured_model, configured_url, generate, is_thinking_model


def main():
    model = configured_model()
    started = time.monotonic()
    try:
        result = generate(
            [{"role": "user", "content": "日本語で短く自己紹介してください"}],
            model=model,
            base_url=configured_url(),
            think=False if is_thinking_model(model) else None,
        )
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise SystemExit(f"Ollamaへの接続・生成に失敗しました: {error}") from error

    print(result["message"]["content"])
    print(f"モデル: {model}")
    print(f"リクエスト全体: {time.monotonic() - started:.2f}秒")
    if "load_duration" in result:
        print(f"ロード時間: {result['load_duration'] / 1_000_000:.1f} ms")
    duration = result.get("eval_duration", 0) / 1_000_000_000
    if duration > 0:
        print(f"生成速度: {result.get('eval_count', 0) / duration:.2f} tokens/s")


if __name__ == "__main__":
    main()
